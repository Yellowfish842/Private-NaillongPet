#!/bin/sh
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
SRC="$ROOT/nailongpet/desktop/macos_launcher.m"
OUT="$ROOT/奶龙桌宠.app/Contents/MacOS/NailongPet"
clang -fobjc-arc -framework Cocoa -arch arm64 -arch x86_64 -o "$OUT" "$SRC"
codesign --force --deep --sign - "$ROOT/奶龙桌宠.app"
