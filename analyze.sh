#!/usr/bin/env bash
# Reproduce data/findings.json. Run inside Linux/WSL (CodeChecker does not run on native Windows).
# Needs: clang, clang-tidy, cppcheck, `pip install --user codechecker`.
set -euo pipefail
cd "$(dirname "$0")/data"
[ -d lua ] || git clone -q --depth 1 --branch v5.4.7 https://github.com/lua/lua.git
cd lua
make clean >/dev/null 2>&1 || true; rm -f ./*.o ./*.a lua
# -k: lua.c needs readline headers; the other 33 TUs still get logged
CodeChecker log -b "make -k -j8 CC=clang MYCFLAGS=-DLUA_USE_LINUX MYLIBS=" -o compile_commands.json || true
rm -rf ../reports
CodeChecker analyze compile_commands.json -o ../reports --analyzers clangsa clang-tidy cppcheck -j8 --enable sensitive
CodeChecker parse ../reports -e json -o ../findings.json --trim-path-prefix "$PWD/" || true  # exits 2 when findings exist
