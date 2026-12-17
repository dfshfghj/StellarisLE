#!/usr/bin/env bash
# Build lible_obs.so (C bridge + modular C++ Engine API).
# Usage: ./build.sh [output.so]
set -e
cd "$(dirname "$0")"
OUT=${1:-lible_obs.so}
CC=${CC:-gcc}
CXX=${CXX:-g++}
OBJ=build
rm -rf "$OBJ"
mkdir -p "$OBJ"
CXXFLAGS="-std=c++17 -O2 -fPIC -Wall -Wextra -Wno-unused-parameter -Wno-missing-field-initializers -I. -Iinclude -Ischema -Iactions"

for f in ../native/le_obs/*.c; do
  o="$OBJ/$(basename "${f%.c}").o"
  $CC -O2 -fPIC -Iinclude -I../native/le_obs -c "$f" -o "$o"
done
for f in core/*.cpp actions/*.cpp; do
  o="$OBJ/$(basename "${f%.cpp}").o"
  $CXX $CXXFLAGS -c "$f" -o "$o"
done
$CXX -shared -o "$OUT" "$OBJ"/*.o -ldl -lpthread
ls -l "$OUT"
