# MT2 iOS 无签名构建（仓库内 `ios/` 说明草稿）

用户已拍板：**Xcode 工程与 IPA 可放公开仓/公开 Release**。`s2arm-shell-ci` 只放最终产物源码（含导出 Xcode 工程）与 CI 必需文件；过程文档/证据仍留本地 `D:\MT2-WORK`。

## 文件

| 仓库路径 | 本地草稿 | 状态 |
|---|---|---|
| `.github/workflows/ios-probe.yml` | `D:\MT2-WORK\build\gha\workflows\ios-probe.yml` | 已推送（`mt2-ios` 与 `main`，commit `c6b53a1`） |
| `.github/workflows/mt2-ios-xcodebuild.yml` | `D:\MT2-WORK\build\gha\workflows\mt2-ios-xcodebuild.yml` | 定稿（B 线，零额外 secret） |
| `ios/scripts/build_unsigned_ipa.sh` | `D:\MT2-WORK\build\gha\scripts\build_unsigned_ipa.sh` | 定稿 |
| `ios/README.md` | `D:\MT2-WORK\build\gha\README-ios-draft.md` | 本文件 |

## B 线（当前采用）：GHA 只跑 xcodebuild，不需要任何额外 secret

1. 在 Windows 已授权 Unity 2022.3.62f2 + iOS Build Support 上导出 Xcode 工程（`Unity-iPhone.xcodeproj` 所在目录，含 `Data/`、`Libraries/` 等）。
2. 把 Xcode 工程放进公开仓，二选一：
   - **Release 资产（推荐，绕开单文件 100 MB / 仓库体积限制）**：把导出目录打成 `MT2Xcode-<ver>.zip`（大于 2 GiB 就分卷 `MT2Xcode-<ver>.zip.part001`、`.part002`…），在 `s2arm-shell-ci` 建一个公开 Release（如 tag `mt2-xcode-<date>`），把 zip/分卷作为资产上传。 workflow 按 `xcode_release_tag` + `xcode_asset_pattern`（默认 `MT2Xcode-*.zip*`）下载；分卷自动 `cat` 重组；可选 `xcode_zip_sha256` 校验。
   - **同仓/公开仓分支**：若单文件都 <100 MB 且仓库体积可接受，可提交到 `mt2-ios` 分支（或指定的公开仓），用 `xcode_source=repo`、`xcode_ref`、`xcode_project_subdir`。
3. Actions → **mt2-ios-xcodebuild** → Run workflow：
   - `xcode_source=release-asset`、`xcode_release_tag=<tag>`（或 `repo` + `xcode_ref`）
   - `runner` 默认 `macos-15`（实测 Xcode 16.4 / SDK 18.5）；`xcode-27` 备选（macOS 27.0.1，默认 Xcode 27.1 / SDK 27.1）
   - `app_version`、`build_number`（留空 = `github.run_number`）、`ios_deployment_target`（默认 `17.0`）
   - `publish_release` 默认 `true`
4. 产物（每个成功 run）：
   - artifact `mt2-ios-unsigned-b<build>-a<attempt>`：`MonsterTrain2-IOS-<app_version>-b<build_number>-unsigned.ipa`、同名 `.ipa.sha256`、`build-info.txt`
   - 本仓公开 Release：tag `mt2-ios-b<build>-a<attempt>`，标题 `MonsterTrain2 iOS unsigned <tag>`，附件同上三个文件；release notes = `build-info.txt`
   - 失败时 artifact `mt2-ios-failure-logs-b<build>-a<attempt>`（`out/*.log`，含 `xcodebuild-archive.log`/`xcodebuild-build.log`）
5. 无需配置 secrets：checkout、公开资产下载、Release 写入都用默认 `github.token`（workflow 里 `permissions: contents: write`）。

## 产物与无签名口径

`build_unsigned_ipa.sh <xcode_dir> <out_dir> <app_version> <build_number> <source_commit> [ios_deployment_target]`：
- 写 `CFBundleShortVersionString` / `CFBundleVersion` 到 `Info.plist`；
- `xcodebuild archive`（无签名、arm64、`IPHONEOS_DEPLOYMENT_TARGET` 可覆盖），失败回退 `xcodebuild build`；
- 断言：`_CodeSignature` 不存在、`embedded.mobileprovision` 不存在、`codesign -dv` 报 `not signed`、`lipo -archs` 含 `arm64` 且不含 `x86_64`/`arm64e`、版本号与输入一致；
- `ditto` → `Payload/<App>.app` → `zip`；`unzip -tq` 与 `Payload/<App>.app/<exec>` 存在断言；sha256；`build-info.txt`（commit/source ref、版本、构建号、bundle id、Xcode/SDK、IPA 大小与 sha256、runner/run 信息）；
- 不启动 App、不连真机、不签名、不公证。

## 不做 GHA 上 Unity 构建

B 线已锁定：GHA 只跑 `xcodebuild`，不登录 Unity 账号、不需要任何 Unity 许可证 secret 或 PAT；Unity 2FA/许可证只影响本机导出，不影响 CI。原先的 A 线草稿已删除。


- `workflow_dispatch` 只认默认分支上的 workflow 文件：本 workflow 已合到 `main`，从 `mt2-ios` 或 `main` 的 Actions 页/REST 均可触发。
- 公开 Release 资产单文件上限 2 GiB；超过就分卷。GHA 的 artifact 与 Release 都公开可见（用户已确认同意）。
