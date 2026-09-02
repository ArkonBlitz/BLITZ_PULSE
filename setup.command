#!/bin/bash
# BLITZ PULSE セットアップ (macOS)
# Finder からダブルクリックするか、ターミナルで  bash setup.command  で実行します。
set -u
cd "$(dirname "$0")" || exit 1

echo "=== BLITZ PULSE セットアップ (macOS) ==="
echo

# --- Python を探す ---------------------------------------------------------
# macOS に最初から入っている /usr/bin/python3 は Xcode Command Line Tools が
# 必要だったり古かったりするので、新しいものから順に探します。
PYEXE=""
for candidate in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c 'import sys; sys.exit(0 if (3, 11) <= sys.version_info[:2] < (3, 14) else 1)' 2>/dev/null; then
            PYEXE="$candidate"
            break
        fi
    fi
done

if [ -z "$PYEXE" ]; then
    echo "[ERROR] Python 3.11〜3.13 が見つかりません。"
    echo "        https://www.python.org/downloads/macos/ からインストールするか、"
    echo "        Homebrew をお使いなら  brew install python@3.12  を実行してから、"
    echo "        このファイルをもう一度実行してください。"
    echo
    read -r -p "Enter キーで閉じます..." _
    exit 1
fi
echo "使用する Python: $($PYEXE --version) ($(command -v "$PYEXE"))"

# --- venv ------------------------------------------------------------------
if [ ! -d ".venv" ]; then
    echo "[1/6] venv を作成しています..."
    "$PYEXE" -m venv .venv || { echo "[ERROR] venv の作成に失敗しました。"; read -r -p "Enter..." _; exit 1; }
else
    echo "[1/6] venv は既に存在します。スキップします。"
fi

VENV_PY=".venv/bin/python"
if [ ! -x "$VENV_PY" ]; then
    echo "[ERROR] venv の作成に失敗しました（$VENV_PY が見つかりません）。"
    read -r -p "Enter キーで閉じます..." _
    exit 1
fi

# --- 依存パッケージ ---------------------------------------------------------
echo "[2/6] 依存パッケージをインストールしています..."
"$VENV_PY" -m pip install --upgrade pip >/dev/null
if ! "$VENV_PY" -m pip install -r requirements.txt; then
    # 音声認識用の soundcard / shazamio は環境によってビルドに失敗します。
    # 既定でオフの機能なので、それ以外を入れて起動できる状態まで持っていきます。
    echo
    echo "[WARN] 一部のパッケージをインストールできませんでした。"
    echo "       音声認識（既定でオフ）用のものを除いて再試行します..."
    grep -v -E '^(soundcard|shazamio)' requirements.txt > .requirements-core.txt
    if ! "$VENV_PY" -m pip install -r .requirements-core.txt; then
        rm -f .requirements-core.txt
        echo "[ERROR] 依存パッケージのインストールに失敗しました。上のエラーを確認してください。"
        read -r -p "Enter キーで閉じます..." _
        exit 1
    fi
    rm -f .requirements-core.txt
    echo "       音声認識なしでセットアップを続行します（BLITZ PULSE の動作には影響しません）。"
fi

# --- 設定ファイル -----------------------------------------------------------
if [ ! -f "config.yaml" ]; then
    echo "[3/6] config.example.yaml から config.yaml を作成します..."
    cp "config.example.yaml" "config.yaml"
else
    echo "[3/6] config.yaml は既に存在します。スキップします。"
fi

if [ ! -f ".env" ]; then
    echo "[4/6] .env.example から .env を作成します..."
    cp ".env.example" ".env"
    echo "       ※ .env を開いて YOUTUBE_API_KEY を設定してください（README参照）。"
else
    echo "[4/6] .env は既に存在します。スキップします。"
fi

# --- rekordbox DB -----------------------------------------------------------
echo "[5/6] rekordbox データベース接続を確認しています..."
if ! "$VENV_PY" scripts/dump_rekordbox_history.py; then
    echo "       [WARN] rekordbox のデータベースに接続できませんでした。"
    echo "       rekordbox を一度起動して曲を再生してから、再度このセットアップを実行してください。"
    echo "       （復号キーは pyrekordbox が自動で取得するため、手動操作は不要です）"
fi

# --- フォルダと実行権限 ------------------------------------------------------
echo "[6/6] フォルダを確認しています..."
mkdir -p videos assets output data logs
# start.command をダブルクリックで開けるようにしておきます。zip は実行権限を
# 保持しないので、ここで戻すのがいちばん確実です。
chmod +x start.command setup.command 2>/dev/null

echo
echo "=== セットアップ完了 ==="
echo "次にやること:"
echo "  1. .env を開いて YOUTUBE_API_KEY を設定 (README.md参照)"
echo "  2. assets/fallback.mp4 にループ用のVJ映像を1本配置"
echo "  3. videos/ に手持ちのローカル動画を配置（任意）"
echo "  4. start.command をダブルクリックして起動"
echo
read -r -p "Enter キーで閉じます..." _
