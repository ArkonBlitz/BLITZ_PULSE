BLITZ PULSE for Windows 1.0.0
rekordbox 7.2.18 対応
========================================

■ これは何？

rekordboxのDeckへロードした曲に、ローカル動画またはYouTube動画を割り当て、
MASTERの切り替えに合わせてOBSの映像を自動で切り替えるツールです。


■ 対応環境

- Windows 10 / 11
- rekordbox 7.2.18
- Python 3.11〜3.13（64bit版。Python 3.14は未対応）
- OBS Studio

【重要】rekordboxをアップデートしないでください

Windows版のMASTER連動はrekordbox 7.2.18専用です。
BLITZ PULSE側から新しいrekordboxバージョンへの対応案内が出るまでは、
rekordbox 7.2.18からアップデートしないでください。

非対応バージョンへ更新すると、MASTERの検出や映像の即時切り替えが
動作しなくなる可能性があります。rekordboxの自動更新も無効にすることを推奨します。


■ 初回セットアップ

1. ZIPを C:\BLITZ_PULSE など、日本語や空白を含まない場所へ展開します。
2. Python 3.11〜3.13の64bit版が入っていることを確認します。
3. setup.bat をダブルクリックします。
4. YouTube検索を使う場合は、作成された .env にAPIキーを設定します。
5. ローカル動画は、管理画面の「ローカル映像」からフォルダを選択します。

setup.bat は基本的に初回だけ実行します。同じフォルダでもう一度実行しても、
準備済みの環境と設定はそのまま再利用されます。新しい配布版を別フォルダへ
展開した場合は、そのフォルダでsetup.batを一度実行してください。
セットアップが途中で閉じられていた場合は、start.batも不足パッケージを確認して
起動前に修復を試みます。


■ 毎回の起動順序（重要）

1. rekordboxを起動します。
2. start.batを起動し、UAC画面で「はい」を選びます。
3. 管理画面に「Deckの認識が完了しました」と表示されるまで待ちます。
4. 認識完了後、Deck 1とDeck 2へ曲をロードします。
5. 出力したいDeckをrekordboxでMASTERにします。

BLITZ PULSEは、起動後にrekordboxが開いた音源ファイルから曲名を取得します。
start.batより前にロードされていた曲は認識できません。
すでに曲がDeckに載っている場合も、認識完了後にもう一度ロードしてください。


■ 管理画面とOBS

管理画面:
http://127.0.0.1:8765/admin

OBSブラウザソース:
http://127.0.0.1:8765/output

OBSのブラウザソースは幅1920、高さ1080を推奨します。


■ ローカル動画

- 管理画面の「フォルダを選択」から動画フォルダを指定できます。
- 動画名の入力欄へ文字を入れると、候補を絞り込めます。
- フォルダへ追加した動画は自動認識されます。通常、手動更新は不要です。
- 曲名と動画名が近い場合は、自動的にローカル動画が優先されます。


■ 終了方法

start.batのウィンドウで Ctrl+C を押してください。
右上の「×」で閉じると、バックグラウンドに処理が残る場合があります。


■ 困ったとき

- Deckに曲名が出ない
  Deck認識完了後に、その曲をもう一度ロードしてください。

- MASTERを切り替えても映像が変わらない
  対象Deckに曲名が表示されているか確認してください。

- 以前のBLITZ PULSEが残っている
  PowerShellで次の1行を実行してからstart.batを起動してください。

  Get-NetTCPConnection -LocalPort 8765,8766 -State Listen | Select-Object -Expand OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force }

- 管理画面が404になる
  アドレスが http://127.0.0.1:8765/admin になっているか確認してください。
  それでも404なら、別のソフトまたは以前のBLITZ PULSEが8765番を使用しています。
  上の終了コマンドを実行してからstart.batを起動し直してください。

- 詳しいセットアップや技術情報が必要
  「はじめにお読みください.md」または「README.md」を参照してください。


■ 注意

表示する映像・楽曲の著作権、およびrekordbox・YouTubeの利用規約は
利用者自身の責任で遵守してください。

【ライセンス】
Copyright (c) 2026 blitz (ark-on.com)
BLITZ PULSE 本体は GNU GPL 第3版（GPL-3.0-only）で提供され、無保証です。
GPL 第3版に従って改変・再配布・販売できます。実行ファイルを配布する場合は
第6条に従い、その版に対応するソースコードも提供してください。
詳細は同梱の LICENSE と THIRD_PARTY_NOTICES.md を参照してください。
ソースコードの公開先 https://github.com/ArkonBlitz/BLITZ_PULSE
