#!/usr/bin/env bash
# Offline unit tests for the Engine API wire/result layer (no game process needed).
set -e
cd "$(dirname "$0")/.."
CXX=${CXX:-g++}
OBJ=build_test
mkdir -p "$OBJ"
$CXX -std=c++17 -O2 -Wall -Wextra -I. -Iinclude -c core/wire.cpp -o "$OBJ/wire.o"
$CXX -std=c++17 -O2 -Wall -Wextra -I. -Iinclude -c core/result.cpp -o "$OBJ/result.o"
$CXX -std=c++17 -O2 -Wall -Wextra -I. -Iinclude -c tests/test_result_wire.cpp -o "$OBJ/test.o"
$CXX -o "$OBJ/test_result_wire" "$OBJ/test.o" "$OBJ/wire.o" "$OBJ/result.o"
"$OBJ/test_result_wire"
