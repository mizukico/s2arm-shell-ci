#!/usr/bin/env bash
# 用途：在 macOS（GHA runner）上用 xcodebuild 从 Unity 导出的 Xcode 工程产出「无签名」iOS .ipa + sha256 + build-info.txt。
#
# 用法：build_unsigned_ipa.sh <xcode_dir> <out_dir> <app_version> <build_number> <source_commit> [ios_deployment_target]
#   xcode_dir  含 Unity-iPhone.xcodeproj（或任意 *.xcodeproj）的目录
#   out_dir    输出目录（.ipa / .ipa.sha256 / build-info.txt / 日志）
#
# 约束：
#   - 无签名：CODE_SIGNING_ALLOWED=NO、CODE_SIGNING_REQUIRED=NO、不注入 mobileprovision；产出后断言 app 未签名。
#   - 仅 arm64（目标设备 iPhone 17 / iOS 27.2.1）。
#   - 不启动 App、不连接真机、不签名、不做公证。
#
# 退出码：0 成功；非 0 失败（日志保留在 out_dir）。
set -euo pipefail

usage() {
  echo "usage: $0 <xcode_dir> <out_dir> <app_version> <build_number> <source_commit> [ios_deployment_target]" >&2
  exit 64
}

[ "$#" -ge 5 ] || usage

XCODE_DIR="$(cd "$1" && pwd)"
mkdir -p "$2"
OUT_DIR="$(cd "$2" && pwd)"
APP_VERSION="$3"
BUILD_NUMBER="$4"
SRC_COMMIT="$5"
DEPLOY_TARGET="${6:-17.0}"

# ---- 基本输入校验 -------------------------------------------------------------
case "$BUILD_NUMBER" in
  ''|*[!0-9A-Za-z.]*) echo "ERROR: build_number must be [0-9A-Za-z.]: '$BUILD_NUMBER'" >&2; exit 1 ;;
esac
case "$APP_VERSION" in
  ''|*[!0-9A-Za-z.]*) echo "ERROR: app_version must be [0-9A-Za-z.]: '$APP_VERSION'" >&2; exit 1 ;;
esac

command -v xcodebuild >/dev/null || { echo "ERROR: xcodebuild not found" >&2; exit 1; }
command -v xcrun >/dev/null || { echo "ERROR: xcrun not found" >&2; exit 1; }
command -v zip >/dev/null || { echo "ERROR: zip not found" >&2; exit 1; }

cd "$XCODE_DIR"

PROJECT="$(find . -maxdepth 3 -name 'Unity-iPhone.xcodeproj' -type d -print -quit)"
if [ -z "$PROJECT" ]; then
  PROJECT="$(find . -maxdepth 3 -name '*.xcodeproj' -type d -print -quit)"
fi
[ -n "$PROJECT" ] || { echo "ERROR: no .xcodeproj under $XCODE_DIR" >&2; exit 1; }
SCHEME="$(basename "$PROJECT" .xcodeproj)"

XCODE_VER="$(xcodebuild -version | paste -sd ' ' -)"
SDK_VER="$(xcrun --sdk iphoneos --show-sdk-version)"
echo "XCODE_DIR=$XCODE_DIR"
echo "PROJECT=$PROJECT"
echo "SCHEME=$SCHEME"
echo "XCODE=$XCODE_VER (xcode-select=$(xcode-select -p))"
echo "iPhoneOS SDK=$SDK_VER"
echo "app_version=$APP_VERSION build_number=$BUILD_NUMBER commit=$SRC_COMMIT deploy_target=$DEPLOY_TARGET"

# ---- 版本号写入 Info.plist（Unity 生成的工程里 CFBundleVersion 由 PlayerSettings 决定） ----
PLIST_COUNT=0
while IFS= read -r plist; do
  if /usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$plist" >/dev/null 2>&1; then
    if ! /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $APP_VERSION" "$plist" 2>/dev/null; then
      /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $APP_VERSION" "$plist"
    fi
    if ! /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $BUILD_NUMBER" "$plist" 2>/dev/null; then
      /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $BUILD_NUMBER" "$plist"
    fi
    echo "patched version=$APP_VERSION build=$BUILD_NUMBER : $plist"
    PLIST_COUNT=$((PLIST_COUNT + 1))
  fi
done < <(find "$XCODE_DIR" -maxdepth 3 -name Info.plist -type f -not -path '*/Libraries/*' | sort)
echo "patched_info_plists=$PLIST_COUNT"
[ "$PLIST_COUNT" -ge 1 ] || { echo "ERROR: no Info.plist with CFBundleIdentifier patched" >&2; exit 1; }

# ---- xcodebuild：先 archive（标准路径），失败则回退 build（仍然无签名） ------------
WORK="$OUT_DIR/work"
rm -rf "$WORK"
mkdir -p "$WORK"

ARCHIVE_PATH="$WORK/MonsterTrain2.xcarchive"
DERIVED="$WORK/DerivedData"
ARCHIVE_LOG="$OUT_DIR/xcodebuild-archive.log"

COMMON=(
  -project "$PROJECT"
  -scheme "$SCHEME"
  -configuration Release
  -sdk iphoneos
  -destination 'generic/platform=iOS'
  -derivedDataPath "$DERIVED"
  CODE_SIGNING_ALLOWED=NO
  CODE_SIGNING_REQUIRED=NO
  CODE_SIGN_IDENTITY=
  DEVELOPMENT_TEAM=
  ENABLE_BITCODE=NO
  IPHONEOS_DEPLOYMENT_TARGET="$DEPLOY_TARGET"
  ARCHS=arm64
  ONLY_ACTIVE_ARCH=NO
)

echo "== xcodebuild archive =="
set +e
xcodebuild "${COMMON[@]}" -archivePath "$ARCHIVE_PATH" clean archive 2>&1 | tee "$ARCHIVE_LOG"
ARCHIVE_RC=${PIPESTATUS[0]}
set -e
echo "archive exit=$ARCHIVE_RC"

APP=""
if [ "$ARCHIVE_RC" -eq 0 ] && [ -d "$ARCHIVE_PATH/Products/Applications" ]; then
  APP="$(find "$ARCHIVE_PATH/Products/Applications" -maxdepth 1 -name '*.app' -type d -print -quit)"
fi

if [ -z "$APP" ]; then
  echo "WARN: archive did not produce an .app (rc=$ARCHIVE_RC); fallback to xcodebuild build"
  BUILD_LOG="$OUT_DIR/xcodebuild-build.log"
  BUILT="$WORK/BuiltProducts"
  mkdir -p "$BUILT"
  set +e
  xcodebuild "${COMMON[@]}" CONFIGURATION_BUILD_DIR="$BUILT" clean build 2>&1 | tee "$BUILD_LOG"
  BUILD_RC=${PIPESTATUS[0]}
  set -e
  echo "build exit=$BUILD_RC"
  if [ "$BUILD_RC" -ne 0 ]; then
    echo "ERROR: xcodebuild build failed (rc=$BUILD_RC)" >&2
    exit 1
  fi
  APP="$(find "$BUILT" -maxdepth 1 -name '*.app' -type d -print -quit)"
fi
[ -n "$APP" ] && [ -d "$APP" ] || { echo "ERROR: no .app produced" >&2; exit 1; }
echo "APP=$APP"

# ---- 产物校验（无签名 / arm64 / 版本号） ----------------------------------------
APP_NAME="$(basename "$APP")"
INFO="$APP/Info.plist"
BIN_NAME="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$INFO")"
BUNDLE_ID="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$INFO")"
SHORT_VER="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$INFO")"
BUNDLE_VER="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleVersion' "$INFO")"
MIN_OS="$(/usr/libexec/PlistBuddy -c 'Print :MinimumOSVersion' "$INFO" 2>/dev/null || true)"
[ -x "$APP/$BIN_NAME" ] || { echo "ERROR: executable missing: $APP/$BIN_NAME" >&2; exit 1; }

ARCHS_OUT="$(lipo -archs "$APP/$BIN_NAME")"
echo "binary archs: $ARCHS_OUT"
case " $ARCHS_OUT " in
  *" arm64 "*) ;;
  *) echo "ERROR: arm64 missing from binary archs: $ARCHS_OUT" >&2; exit 1 ;;
esac
case " $ARCHS_OUT " in
  *" x86_64 "*|*" arm64e "*) echo "ERROR: unexpected architectures: $ARCHS_OUT" >&2; exit 1 ;;
esac

[ ! -d "$APP/_CodeSignature" ] || { echo "ERROR: _CodeSignature present in $APP" >&2; exit 1; }
[ ! -f "$APP/embedded.mobileprovision" ] || { echo "ERROR: embedded.mobileprovision present in $APP" >&2; exit 1; }
CS_OUT="$(codesign -dv --verbose=2 "$APP" 2>&1 || true)"
if grep -q 'not signed' <<< "$CS_OUT"; then
  SIGN_STATE="unsigned"
else
  echo "ERROR: codesign says app is signed / unknown state:" >&2
  echo "$CS_OUT" >&2
  exit 1
fi
echo "CFBundleIdentifier=$BUNDLE_ID version=$SHORT_VER build=$BUNDLE_VER min_os=${MIN_OS:-unset} signing=$SIGN_STATE"
[ "$SHORT_VER" = "$APP_VERSION" ] || { echo "ERROR: CFBundleShortVersionString mismatch ($SHORT_VER != $APP_VERSION)" >&2; exit 1; }
[ "$BUNDLE_VER" = "$BUILD_NUMBER" ] || { echo "ERROR: CFBundleVersion mismatch ($BUNDLE_VER != $BUILD_NUMBER)" >&2; exit 1; }

# ---- 打成无签名 IPA：Payload/<App>.app -----------------------------------------
STAGE="$WORK/stage"
rm -rf "$STAGE"
mkdir -p "$STAGE/Payload"
ditto --norsrc "$APP" "$STAGE/Payload/$APP_NAME"

BASE="${IPA_SLUG:-MonsterTrain2-IOS}-${APP_VERSION}-b${BUILD_NUMBER}-unsigned"
IPA="$OUT_DIR/$BASE.ipa"
rm -f "$IPA"
( cd "$STAGE" && zip -qry -y "$IPA" Payload )
[ -f "$IPA" ] || { echo "ERROR: ipa not written" >&2; exit 1; }

unzip -tq "$IPA" >/dev/null
IPA_LIST="$(unzip -l "$IPA")"
grep -qF "Payload/$APP_NAME/$BIN_NAME" <<< "$IPA_LIST" || { echo "ERROR: ipa missing Payload/$APP_NAME/$BIN_NAME" >&2; exit 1; }

UNITY_EDITOR_VER=""
if [ -f "$APP/Data/globalgamemanagers" ]; then
  UNITY_EDITOR_VER="$(LC_ALL=C grep -a -o -E '20[0-9]{2}\.[0-9]+\.[0-9]+f[0-9a-z]+' "$APP/Data/globalgamemanagers" | head -1 || true)"
fi
echo "unity_editor_from_globalgamemanagers=${UNITY_EDITOR_VER:-unknown}"

APP_BYTES="$(du -sk "$APP" | awk '{print $1 * 1024}')"
IPA_BYTES="$(stat -f%z "$IPA")"
IPA_SHA="$(shasum -a 256 "$IPA" | awk '{print $1}')"
printf '%s  %s\n' "$IPA_SHA" "$(basename "$IPA")" > "$OUT_DIR/$BASE.ipa.sha256"

cat > "$OUT_DIR/build-info.txt" <<EOF
app: ${BUILD_INFO_APP:-MonsterTrain2}
platform: iOS (arm64)
signing: unsigned (CODE_SIGNING_ALLOWED=NO, no profile, no _CodeSignature)
bundle_id: $BUNDLE_ID
version: $SHORT_VER
build_number: $BUNDLE_VER
minimum_os: ${MIN_OS:-unset}
source_commit: $SRC_COMMIT
project_xcodeproj: $PROJECT
scheme: $SCHEME
xcode: $XCODE_VER
iphoneos_sdk: $SDK_VER
deployment_target_override: $DEPLOY_TARGET
unsigned_check: $SIGN_STATE
archs: $ARCHS_OUT
app_bytes: $APP_BYTES
ipa: $BASE.ipa
ipa_bytes: $IPA_BYTES
ipa_sha256: $IPA_SHA
sha256_file: $BASE.ipa.sha256
built_at_utc: $(date -u +%Y-%m-%dT%H:%M:%SZ)
runner: ${RUNNER_NAME:-unknown}
run_id: ${GITHUB_RUN_ID:-local}
run_number: ${GITHUB_RUN_NUMBER:-local}
source_repo: ${GITHUB_REPOSITORY:-unknown}
source_sha: ${GITHUB_SHA:-unknown}
unity_editor_from_project: ${UNITY_EDITOR_VER:-unknown} (extracted from Data/globalgamemanagers; this job only runs xcodebuild)
device_target: iPhone 17 / iOS 27.2.1 (real-device test is done by the user, not by CI)
EOF

cat "$OUT_DIR/build-info.txt"
echo "UNSIGNED-IPA: PASS ipa=$IPA sha256=$IPA_SHA bytes=$IPA_BYTES"
