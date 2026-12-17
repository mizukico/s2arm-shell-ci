#!/usr/bin/env bash
# Compile Unity-iOS Metal (MSL) sources to AIR on a macOS runner and disassemble.
# Usage: bash compile-msl-air.sh <msl_dir> <out_dir>
# Flags mirror S2Arm's chain_metal (see MTLB meta): metal -c -w -O1 -fwrapv
# -mios-version-min=18.0 -fmetal-math-mode=relaxed -fpreserve-invariance.
set -uo pipefail

IN="${1:-payload/msl}"
OUT="${2:-out}"
mkdir -p "$OUT"

printf 'file\tmetal_rc\tmetallib_rc\tobjdump_rc\tair_lines\tair_defines\tair_br\tair_call\tair_switch\n' > "$OUT/summary.tsv"

n=0
while IFS= read -r -d '' f; do
  rel="${f#"$IN"/}"
  base="${rel//\//__}"
  base="${base%.msl}"
  metal="$OUT/$base.metal"
  air="$OUT/$base.air"
  lib="$OUT/$base.metallib"
  txt="$OUT/$base.air.txt"

  cp "$f" "$metal"
  xcrun -sdk iphoneos metal -c -w -O1 -fwrapv -mios-version-min=18.0 \
    -fmetal-math-mode=relaxed -fpreserve-invariance "$metal" -o "$air" \
    > "$OUT/$base.metal.log" 2>&1
  mrc=$?

  lrc=1
  orc=1
  lines=0
  defs=0
  br=0
  calls=0
  sw=0

  if [ "$mrc" -eq 0 ]; then
    xcrun -sdk iphoneos metallib "$air" -o "$lib" > "$OUT/$base.metallib.log" 2>&1
    lrc=$?
    if [ "$lrc" -eq 0 ]; then
      xcrun metal-objdump -d "$lib" > "$txt" 2> "$OUT/$base.objdump.err"
      orc=$?
      if [ "$orc" -eq 0 ]; then
        lines=$(wc -l < "$txt" | tr -d ' ')
        defs=$(grep -c '^define ' "$txt" || true)
        br=$(grep -cE '^[[:space:]]+br ' "$txt" || true)
        calls=$(grep -c ' call ' "$txt" || true)
        sw=$(grep -cE '^[[:space:]]+switch ' "$txt" || true)
      fi
    fi
  fi

  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
    "$base" "$mrc" "$lrc" "$orc" "$lines" "$defs" "$br" "$calls" "$sw" >> "$OUT/summary.tsv"
  n=$((n + 1))
  echo "[$n] $base metal=$mrc metallib=$lrc objdump=$orc lines=$lines"
done < <(find "$IN" -name '*.msl' -print0 | sort -z)

echo "compiled $n MSL files"
