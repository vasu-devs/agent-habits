#!/bin/sh
# Every test file at once, each in its own process. Pass a Python to test another version.
cd "$(dirname "$0")" && ls test_*.py | xargs -P 6 -I{} sh -c 'o=$("$0" -m unittest "$(basename "$1" .py)" 2>&1); r=$?; printf "%s: %s\n" "$1" "$(echo "$o" | tail -1)"; [ $r = 0 ] || { echo "$o"; exit 1; }' "${1:-python3}" {}
