# ソースコードから起動する

**[Windowsポータブル版](../README.md) をダウンロードした方は、この作業は不要です。** ZIPをすべて展開し、`BLITZ_PULSE.exe` を起動してください。

## 初回の準備

1. [Python 3.11〜3.13](https://www.python.org/downloads/) の64ビット版を用意します。Windowsではインストール時に「Add python.exe to PATH」を選びます。
2. ソースコードを展開し、`README.md` と `requirements.txt` があるフォルダを開きます。
3. Windowsでは `setup.bat` を実行します。macOSではターミナルでそのフォルダに移動し、`bash setup.command` を実行します。
4. セットアップが完了したら、映像に使う動画を `videos` に入れます。管理画面で別の動画フォルダも選べます。待機映像を使う場合は `assets/fallback.mp4` を用意します。

セットアップはPythonの仮想環境 `.venv` に必要なライブラリを入れ、設定ファイル `config.yaml` と `.env` を用意します。既存の設定は引き継ぎます。ローカル動画で試す場合はAPIキー不要です。

## 毎回の起動

rekordboxを先に起動し、次の手順でBLITZ PULSEを起動します。

| OS | 起動方法 | 映像が切り替わるタイミング |
| --- | --- | --- |
| Windows 10 / 11 | `start.bat` を実行。デッキ連動には管理者権限が必要です。 | rekordbox 7.2.18 / 7.3.0 のMASTER切り替え |
| macOS | ターミナルで `bash start.command` を実行 | 曲をデッキに読み込んだとき |

[管理画面](http://localhost:8765/admin) で曲名を確認し、[動画の登録とOBSの設定](../README.md) に進みます。終了するときは起動したウィンドウで **Ctrl+C** を押します。

## 困ったとき

- **データベースに接続できない**　rekordboxで曲を一度再生してから、セットアップを再実行します。
- **曲名が空欄**　起動後にローカル曲を読み込み、[Bridgeの診断画面](http://127.0.0.1:8766/) で接続を確認します。Apple Music曲は管理画面のコレクションからも選べます。
- **Macで読み込みを検出できない**　プロジェクトのフォルダで `.venv/bin/python scripts/measure_load_notify.py --seconds 60` を実行し、計測中にローカル曲を読み込みます。
- **自動検索や検出方式を設定したい**　[詳細ガイド](ADVANCED.md) を参照してください。APIキーや個人の設定ファイルは公開しないでください。
