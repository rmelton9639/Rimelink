#!/usr/bin/env bash
# Regenerate every STL from rimelink_case.scad (needs OpenSCAD 2021.01 or newer and the
# Liberation Sans font for the engraved labels).
#   bash build.sh            -> writes into ./stl
#   bash build.sh /tmp/out   -> writes into /tmp/out
set -euo pipefail
cd "$(dirname "$0")"
OUT="${1:-stl}"
mkdir -p "$OUT"
for part in body tester_lid farend_lid dock_joiner belt_hook; do
  echo "building $part ..."
  openscad -o "$OUT/rimelink_${part}.stl" -D "part=\"${part}\"" rimelink_case.scad
done
echo "done: $OUT"
