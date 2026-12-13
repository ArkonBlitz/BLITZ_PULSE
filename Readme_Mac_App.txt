BLITZ PULSE — Mac アプリ版（α）

この説明は、ビルドして生成した「BLITZ PULSE.app」用です。
ソースZIPに入っている build_mac.command は、作成担当者だけが使います。
現時点でM3実機でのビルド・起動は未検証です。

受け取った人の起動手順

1. ZIPを展開し、「BLITZ PULSE.app」をアプリケーションフォルダへコピーします。
2. 「BLITZ PULSE.app」をダブルクリックします。
   Pythonのインストール、setup.command、ターミナルでの起動は不要です。
3. 起動すると管理画面がブラウザで開きます。
   OBSのブラウザソースには http://127.0.0.1:8765/output を指定します。
4. 終了はBLITZ PULSEの小さなウィンドウの「終了」を押します。
   自分が起動したサーバーとBridgeも停止します。

初回に開けない場合

このビルドは既定でAppleの公証を行いません。別のMacに渡すと、初回にmacOSが
起動を止めることがあります。作成者と入手元を確認したうえで、起動を一度試した後、
システム設定 → プライバシーとセキュリティ →「このまま開く」を使用してください。
管理端末では管理者のポリシーに従ってください。
保護機能を無効化するコマンドは不要です。

設定・映像の保存場所

アプリの「設定・映像フォルダを開く」ボタンで開けます。
既定: ~/Library/Application Support/BLITZ PULSE

・config.yaml: 設定
・.env: YouTube APIキー（候補検索を使う場合）
・mapping.json: 手動で登録した曲と映像の対応
・videos: ローカル映像
・assets/fallback.mp4: 待機映像
・logs: 動作ログ

アプリを新しい版に入れ替えても、このフォルダは残ります。
ソース版を既に使用していた場合は、両方を終了してから、旧フォルダの設定・
マッピング・映像をこちらへコピーしてください。同名ファイルの上書きは内容を確認してください。

Mac版の機能範囲

映像は曲をロードした時点で切り替えます。MASTER変更への追従、デッキの再生状態取得、
再生終了を使った自動停止は未対応です。.app化でMASTER検出が増えるわけではありません。
ロード検知についても、実際のrekordbox 7.2.18で確認が必要です。

画面からMASTERを読む試作を追加しました（2026-09-03）。
起動ウィンドウの「MASTER画面テストを開く」から利用できます。
MacのChromeでrekordboxウィンドウを選び、点灯・消灯の見本を登録します。
詳しい確認手順は Readme_Master_Screen.txt を参照してください。
現時点では判定表示のみで、映像切り替えに接続していません。

作成担当者の手順（M3）

1. Python 3.12のmacOS universal2版をpython.orgからインストールします。
   https://www.python.org/downloads/macos/
   Apple Command Line Toolsが未導入なら、ターミナルで xcode-select --install を
   実行してインストールを完了してください。これらは作成担当者のMacだけに必要です。
2. ソースZIPを展開します。ターミナルで展開フォルダへ移動し、次を一度実行します。

   bash build_mac.command

   「bash 」まで入力してbuild_mac.commandをターミナルへドラッグすると、
   空白を含むパスも指定できます。そのままEnterで実行してください。
3. 依存関係の準備・.app作成・同梱ライブラリと画面部品の起動確認を自動実行します。
   完了するとdistフォルダの新しいZIPがFinderに表示されます。
   arm64がApple Silicon用です。M3ではRosettaを使わずに作成してください。
4. ZIPを展開し、Finderから起動 → 管理画面 → rekordboxでロード → OBS出力 → 終了 →
   再起動を確認してから配布します。設定とマッピングが残ることも確認してください。

ビルドしたMacのmacOSバージョン以上を対象として記録します。
別のMacで開く場合の初回許可は、ビルド時のライブラリ確認では検証できません。
配布先のMacでも一度確認してください。

Apple Silicon版をIntel Mac用として配布しないでください。
初回の警告も減らした一般配布には、Developer ID署名とAppleの公証が別途必要です。

【ライセンス】
Copyright (c) 2026 blitz (ark-on.com)
BLITZ PULSE 本体は GNU GPL 第3版（GPL-3.0-only）で提供され、無保証です。
GPL 第3版に従って改変・再配布・販売できます。実行ファイルを配布する場合は
第6条に従い、その版に対応するソースコードも提供してください。
詳細は同梱の LICENSE と THIRD_PARTY_NOTICES.md を参照してください。
ソースコードの公開先 https://github.com/ArkonBlitz/BLITZ_PULSE
