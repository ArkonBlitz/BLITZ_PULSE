# 第三者コンポーネントについて (THIRD-PARTY NOTICES)

BLITZ PULSE は、それぞれ独自のライセンス・利用規約を持つ第三者のソフトウェア、
API、サービスを利用します。BLITZ PULSE 本体のライセンス（[LICENSE](./LICENSE)）とは
別に、以下の各コンポーネントには**そのコンポーネント自身の条件が優先して適用**されます。

配布・利用にあたっては、下記の義務・注意点を必ず確認してください。

---

## 1. Rekordbox Bridge （BLITZ PULSE独自実装・第三者コードなし）

- 用途: rekordbox のリアルタイムDeck検出。
- **外部プログラムを一切必要としません。** 以前のバージョンで併用していた第三者製ツールは
  廃止し、BLITZ PULSE独自のクリーンルーム実装に置き換えました。
- クリーンルーム条件:
  - 第三者製ツールの**コード・データ形式・メモリオフセットを参照も流用もしていません**。
  - 対象rekordboxを**ブラックボックス観測**して得た構造だけを使用します。
  - Windows APIは**READ ONLY**のみ（`PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ`）。
    `PROCESS_VM_WRITE` / `WriteProcessMemory` は使用しません。
  - 固定オフセットを埋め込まず、実行時に署名探索します。
- この機能のために第三者製の外部実行ファイルは同梱していません。
  BLITZ PULSE 本体の配布には [GPL v3](./LICENSE) が適用されます。

## 2. YouTube Data API v3 / YouTube IFrame Player API

- 用途: 映像候補の検索（Data API v3）と再生（IFrame Player API）。
- 規約: **YouTube API Services Terms of Service** および Google のポリシー。
- 注意:
  - APIキーは各利用者が自分で発行し、`.env` に設定します（BLITZ PULSE は鍵を同梱しません）。
  - 自動検索はData API v3を使います。手動検索の旧設定 `scrape` は公開ページを読み取るため、規約上の制限に注意してください。
  - 表示する映像・楽曲そのものの著作権、および公衆送信・上映に関する権利処理は
    利用者の責任です。

## 3. shazamio （非公式 Shazam API・フォールバック用）

- 用途: リアルタイム検出が使えないときの音声認識フォールバック（`server/detection/audio_recognition.py`）。
- 注意: shazamio は **Shazam/Apple の非公式 API** を利用するライブラリです。当該サービスの
  利用規約に抵触する可能性があるため、**私的評価利用に限定**してください。有償配布・商用
  利用時は、ライセンス済みの音声認識サービス（例: ACRCloud）への置き換えを推奨します。

## 4. pyrekordbox （rekordbox DB 読み取り・フォールバック用）

- 用途: rekordbox 履歴 DB の読み取り（`server/detection/rekordbox_history.py`）。
- ライセンス: pyrekordbox 自体は MIT。
- 注意: rekordbox のデータベースへのアクセスやプロセスメモリの読み取りは、
  **rekordbox（AlphaTheta / Pioneer DJ）の EULA が禁じるリバースエンジニアリング**に
  抵触する可能性があります。私的利用の範囲を超える配布・商用利用の前に必ず確認してください。

## 5. Python 依存ライブラリ

`requirements.txt` に記載の主なライブラリと概略ライセンス（詳細は各配布物を参照）:

| ライブラリ | ライセンス（概略） |
| --- | --- |
| fastapi / starlette | MIT |
| uvicorn | BSD-3-Clause |
| pydantic | MIT |
| PyYAML | MIT |
| aiosqlite | MIT |
| rapidfuzz | MIT |
| numpy | BSD-3-Clause |
| soundcard | BSD-3-Clause |
| websockets | BSD-3-Clause |
| requests | Apache-2.0 |
| python-dotenv | BSD-3-Clause |
| shazamio | 上記 3 を参照 |
| pyrekordbox | MIT（上記 4 の注意点あり） |

いずれも MIT / BSD / Apache 系で再配布可能ですが、再配布時は各ライセンス表記を保持してください。

## 6. PyInstaller（Windowsポータブル版の生成）

- 用途: Python本体と依存ライブラリを、テスター向けWindowsポータブルフォルダへ同梱。
- ライセンス: GPL-2.0-or-later。生成物に組み込まれるbootloaderには、PyInstallerが定める
  非GPLアプリケーション配布の例外が適用されます。
- PyInstaller自体は実行時機能ではなく、Windows用配布物を生成するビルドツールです。

---

> 免責: 本書は法的助言ではありません。各コンポーネントの正確な条件は、必ず各配布元の
> ライセンス・利用規約の原文を確認してください。


## ニコニコ動画（試験版）

管理画面の検索先で「両方」「YouTube」「ニコニコ」を選べます。合計最大20件です。
ニコニコはAPIキー不要です。動画URL、nico.ms の短縮URL、sm番号でも登録できます。
登録前に無音・コメント非表示で動画の再生時間が進むことを確認します。
検索で見つかっても外部プレーヤーの制限や通信環境により再生できない場合があります。
本番前にOBSのOutputでも確認してください。

ニコニコの自動検索は初期OFFです。有効にすると未登録曲のアーティスト名と曲名を
ニコニコに送信します。上位3件まで埋め込み可否を照会し、一致度の高い候補を自動選択します。
再生失敗時は、YouTube自動検索が有効で取得済みの高一致候補があればそちらを、
なければ待機映像を使用します。誤選択や再生失敗の可能性があります。
利用規約や上映・配信に必要な許諾を確認し、ご自身の責任でご利用ください。
