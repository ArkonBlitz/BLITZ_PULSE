#!/bin/bash
# BLITZ PULSE 起動 (macOS)
# Finder からダブルクリックするか、ターミナルで  bash start.command  で実行します。
#
# Windows 版と違い管理者権限は要りません。デッキのメモリを読む機能は macOS では
# 未実装・未検証のため、曲をロードした瞬間に映像を切り替えるモードで動作します。
set -u
cd "$(dirname "$0")" || exit 1

PYEXE=".venv/bin/python"
export PYTHONUTF8=1

if [ ! -x "$PYEXE" ]; then
    echo "venv が見つかりません。先に setup.command を実行してください。"
    read -r -p "Enter キーで閉じます..." _
    exit 1
fi

if [ ! -f "config.yaml" ]; then
    echo "config.yaml が見つかりません。config.example.yaml からコピーします..."
    cp "config.example.yaml" "config.yaml"
fi

if [ ! -f ".env" ]; then
    echo "[WARN] .env が見つかりません。YouTube検索は無効になります（README参照）。"
fi

if ! command -v lsof >/dev/null 2>&1; then
    echo "[WARN] lsof が見つかりません。曲のロード検知が動きません。"
    echo "       通常は macOS に標準で入っています。"
fi

cat <<'BANNER'

==========================================================
   BLITZ PULSE
==========================================================

   OBS の Browser Source に入れるアドレス:

       http://127.0.0.1:8765/output

   管理画面 (ブラウザで開く):

       http://127.0.0.1:8765/admin

   Bridge診断: http://127.0.0.1:8766/

   終了するには このウィンドウで Ctrl+C を押してください。
   ※ 起動後のログにも同じアドレスを表示します。
==========================================================

BANNER

"$PYEXE" -m server.launcher

echo
read -r -p "終了しました。Enter キーで閉じます..." _
