#!/bin/bash
# Run once on the build Mac. Recipients only need the resulting .app.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
export PYTHONUTF8=1

finish() {
    result=$?
    if [ "$result" -ne 0 ]; then
        echo "ビルドに失敗しました。上のエラーを確認してください。"
    fi
    if [ -t 0 ]; then read -r -p "Enter キーで閉じます…" _ || true; fi
}
trap finish EXIT

if [ "$(uname -s)" != "Darwin" ]; then
    echo "このビルドはMacで実行してください。"
    exit 1
fi
if ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
    echo "ビルド用のApple Command Line Toolsを先にインストールしてください。"
    echo "ターミナルで xcode-select --install を実行し、完了後にやり直してください。"
    exit 1
fi

echo "BLITZ PULSE.app を作成します（初回は数分かかります）。"
PYEXE=""
for candidate in \
    /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 \
    /Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 \
    /Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11 \
    python3.12 python3.13 python3.11; do
    if command -v "$candidate" >/dev/null 2>&1 && \
        "$candidate" -c 'import sys, tkinter; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 14) else 1)' 2>/dev/null; then
        PYEXE="$candidate"
        break
    fi
done
if [ -z "$PYEXE" ]; then
    echo "ビルドするMacにPython 3.12（python.org版）をインストールしてください。"
    echo "https://www.python.org/downloads/macos/"
    exit 1
fi
# An Apple Silicon Mac running Terminal via Rosetta must not silently make an Intel app.
if [ "$(sysctl -in hw.optional.arm64 2>/dev/null || echo 0)" = "1" ] && \
    [ "$("$PYEXE" -c 'import platform; print(platform.machine())')" != "arm64" ]; then
    echo "Apple Silicon用Pythonを使用し、ターミナルのRosetta起動をオフにしてください。"
    exit 1
fi
"$PYEXE" -m venv .venv-mac-build
PYBUILD=".venv-mac-build/bin/python"
if [ "$("$PYBUILD" -c 'import platform; print(platform.machine())')" != \
    "$("$PYEXE" -c 'import platform; print(platform.machine())')" ]; then
    echo ".venv-mac-build が別CPU向けです。新しいフォルダにソースを展開して再実行してください。"
    exit 1
fi
"$PYBUILD" -m pip install --upgrade pip
"$PYBUILD" -m pip install -r requirements.txt -r requirements-build.txt
"$PYBUILD" scripts/package_mac.py
