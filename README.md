# BLITZ PULSE

rekordbox の再生曲に合わせて OBS に映像を出すオープンソースの自動 VJ ツールです。
ローカル動画を使うほか、YouTube とニコニコ動画から候補を検索できます。

## 2026-12-13 の変更

- Windows で rekordbox 7.3.0 の MASTER 切り替えに対応しました。7.2.18 も引き続き使えます。
- DDJ-FLX4 の左右の縦フェーダーで2本の映像をミックスできます。両方を下げ切ると待機映像にフェードします。
- YouTube とニコニコ動画（試験版）の候補を合計最大20件表示します。手動登録前には無音で再生を確認します。
- 自動検索はサービスごとに初期オフです。管理画面の「マッピング」で有効にすると、未登録曲の曲名とアーティスト名を検索先に送り、一致度が高く埋め込み可能な候補を自動選択します。

管理画面は `http://localhost:8765/admin`、OBS のブラウザソースは通常 `http://localhost:8765/output`、
縦フェーダー連動時は `http://localhost:8765/output?mix=flx4` です。
ニコニコ動画2本の同時再生は Chrome と模擬フェーダーで確認しました。OBS と実機の組み合わせは本番前にお試しください。

rekordboxで再生中の曲を自動検出し、登録済み・キャッシュ済みのアニメOP/ED・ゲームOP・MV等を自動再生して
OBS Browser Source経由でVRChatスクリーンへ映像を送ります。**DJ音源（rekordbox）とVJ映像は完全に独立して再生されるため、
Hot CueやBeat Jumpで音源側の再生位置をジャンプしても映像側はジャンプしません。**

設計の背景・技術選定の理由は [ARCHITECTURE.md](./ARCHITECTURE.md) を参照してください。

> YouTube自動検索はData API v3、埋め込み再生はIFrame Player APIを使います。
> 手動検索には従来の公開ページを読む設定もあります。
> 詳細は下記「YouTube利用規約について」を参照してください。

---

## ライセンス・免責（配布前に必読）

Copyright (c) 2026 blitz (ark-on.com)

BLITZ PULSE 本体は [GNU General Public License 第3版](./LICENSE)（`GPL-3.0-only`）で提供します。
この版から、GPL v3 の条件に従って、商用利用、改変、無償・有償での再配布ができます。

- 再配布時は著作権表示とライセンス、無保証に関する表示を保持し、GPL v3 の全文を同梱してください。
- 改変版を配布する場合は変更の事実と日付を明示し、改変したプログラム全体を GPL v3 で提供してください。
- 実行ファイルを配布する場合は、GPL v3 第6条に従って、その版に対応するソースコードを提供してください。
  例えば、ダウンロードページに同じ版のソースコード（ビルド用スクリプトを含む）を追加料金なしで掲載できます。

### 外部サービスとコンテンツの利用条件

- 本ツールは rekordbox・YouTube・ニコニコ動画・各種映像/楽曲コンテンツと連携します。これらの
  **利用規約（EULA）・API規約・著作権・上映/公衆送信の権利処理は、すべて利用者の責任**です。
YouTube自動検索・自動選択は任意です。オンにするとアーティスト名と曲名をYouTubeに送信し、
APIの利用枠を消費します。候補が自動で出力され、意図しない映像が表示される場合があります。
選曲の正確性、再生可否、継続的な利用は保証されません。地域・年齢・公開設定・通信状況・
API上限・OBSの環境により再生できない場合があります。再生確認は上映・配信の許諾を意味しません。
利用者の責任でYouTubeの利用規約、API規約、著作権、上映・公衆送信の許諾を確認してください。

- 特に留意（詳細は [THIRD_PARTY_NOTICES.md](./THIRD_PARTY_NOTICES.md)）:
  - Rekordbox Bridge は**BLITZ PULSE独自のクリーンルーム実装**です。第三者製ツールの
    コード・データ形式・オフセットは一切使用しておらず、外部実行ファイルの導入も不要です。
  - rekordbox のメモリ/DB 読み取りは rekordbox の EULA に抵触する可能性があります。
    読み取りは **READ ONLY**（`PROCESS_VM_READ` のみ）で、書き込みは一切行いません。
  - 音声認識フォールバックの **shazamio は非公式 API** です。私的利用に留めてください。
  - 表示する映像・楽曲の著作権処理は利用者の責任です。
- 本ソフトウェアは無保証で提供されます。

> GPL v3 による許諾は、YouTube の動画や楽曲の販売、外部サービスの利用を許諾するものではありません。
> 利用・配布の前に、[YouTube API サービスのデベロッパー ポリシー](https://developers.google.com/youtube/terms/developer-policies?hl=ja)など、各サービスの条件を確認してください。

---

## できること

- rekordboxの再生履歴DBを定期監視し、現在再生中の Artist / Title を自動検出（音操作不要）
- 誤検出防止のデバウンス（既定2秒間同じ候補が続いたら確定）
- 曲が変わったら登録済みマッピング → ローカル動画 → 過去キャッシュの順に映像を選択
- 未登録曲のYouTube自動検索と最大20件の候補表示。手動登録時はURL入力・候補選択ともに無音プレビューで再生確認
- 選んだ映像を OBS Browser Source (`http://localhost:8765/output`) にクロスフェード付きで表示
- DJのHot Cue/Beat Jumpと映像シークは完全に独立（映像はループし続ける）
- 誤検索時のみ、ブラウザの簡易管理画面 (`http://localhost:8765/admin`) から候補選び直し・手動マッピング保存が可能
- Now Playing テキスト (`output/Artist.txt` 等) を書き出し、OBSのText Sourceでも表示可能

## 動作要件

- Windows 10/11 または macOS 12 以降
- Python 3.11〜3.13（64bit版。Python 3.14は未対応）
- rekordbox 6/7
- OBS Studio（Browser Source機能）
- （YouTube自動検索を使う場合）Googleアカウント（YouTube Data API v3のAPIキー発行用、無料）
- （`detection_method: audio` 使用時、任意）[ffmpeg](https://www.gyan.dev/ffmpeg/builds/) — 無くても動作するが、入れておくと音声認識まわりが安定する

### OSによる違い

映像側（再生・OBS出力・管理画面・YouTube検索・ローカル動画照合）は両OSで同一です。
違うのは rekordbox からどこまで状態を取れるかだけです。

| | Windows | macOS |
|---|---|---|
| ロード時の曲名特定 | `ReadDirectoryChangesW`（カーネルからのpush） | `lsof` で rekordbox の開いているファイルを監視 |
| どのDeckがMASTERか | ✅ メモリREAD ONLY（rekordbox 7.2.18 / 7.3.0） | ❌ |
| 映像が切り替わる契機 | 通常はMASTER切替時、DDJ-FLX4では縦フェーダー連動も選択可 | ロード |
| 管理者権限 | 必要 | 不要 |
| 起動スクリプト | `setup.bat` / `start.bat` | `setup.command` / `start.command` |

WindowsのDDJ-FLX4でロングミックスする場合は、管理画面の「設定とトラブル対応」から
縦フェーダー用のOBS URLをコピーします。既定は `/output?mix=flx4` です。
出力を開いた後に左右を一度ずつ動かすと、再生中の映像がフェーダーの高さの比率で混ざります。
両方を下げ切ると約0.85秒で待機映像に移ります。左右を割り当て直した場合はURLも更新します。

macOSではメモリを読むDeck連動は未実装・未検証で、ロード検知のみで動作します。
`task_for_pid`の許可は対象側の保護・entitlementにも依存し、こちらのアプリに署名するだけで
保護されたrekordboxを読めるわけではありません。検証済みレイアウト（`bridge/layouts/*.json`）
はWindows版固有で、Macには適用できません。画面取得など別方式は未検証です。
詳しくは[Mac版の再確認](MAC_MASTER_REVIEW.md)を参照してください。

### Macをアプリとして起動する（ビルド手順追加・実機未検証）

Mac上で一度 `bash build_mac.command` を実行すると、Pythonを同梱した
`BLITZ PULSE.app`を作成する構成を用意しています。M3ではApple Silicon向けに作成します。
完成品を受け取る人はPythonの準備なしでダブルクリック起動できます。
作成担当者の準備、初回のmacOSの許可、実機確認は[Macアプリ版の説明](Readme_Mac_App.txt)を参照してください。
以下は従来のソース版の起動手順です。

### MASTER画面テスト（2026-09-03追加、実機未検証）

管理画面メニューの「MASTER画面テスト（試作）」から、MacのChromeでrekordboxの
ウィンドウを共有し、MASTERボタンの点灯を比較できます。2デッキの範囲と両方の状態を
登録して確認します。判定表示のみで、映像切り替えにはまだ接続していません。
[実機確認の手順](Readme_Master_Screen.txt)に従ってください。画像はページ内だけで処理します。

---

## セットアップ（初回のみ）

### 1. Python

[python.org](https://www.python.org/downloads/) からPython 3.11〜3.13の64bit版をインストール
（"Add python.exe to PATH" を必ずチェック）。Python 3.14は、固定している依存パッケージの
Windows用バイナリが揃っていないため、BLITZ PULSE 1.0.0では未対応です。

### 2. YouTube Data API v3 のセットアップ（YouTube自動検索を使う場合）

自動検索には各自のAPIキーが必要です。URLの手動登録はキーなしでも利用できます。

1. [Google Cloud Console](https://console.cloud.google.com/) にアクセスし、新規プロジェクトを作成する。
2. 左メニュー「APIとサービス」→「ライブラリ」から **YouTube Data API v3** を検索して「有効にする」。
3. 「APIとサービス」→「認証情報」→「認証情報を作成」→「APIキー」でキーを発行する。
4. 発行したキーの「キーを制限」を開き、**「APIの制限」で YouTube Data API v3 のみを許可**する
   （他のGoogle APIには使わせない）。可能であれば「アプリケーションの制限」も自宅IP等に絞ると、より安全。
5. 発行したキーを `.env`（後述）に `YOUTUBE_API_KEY=xxxxxxxx` として設定する。
6. quotaは「APIとサービス」→「有効なAPIとサービス」→「YouTube Data API v3」→「割り当て」から確認できる
   （[既定の検索枠](https://developers.google.com/youtube/v3/determine_quota_cost)はプロジェクトごとに1日100回。実際の上限は管理画面で確認してください）。

### 3. BLITZ PULSE本体のセットアップ

1. 本フォルダで `setup.bat`（macOSは `setup.command`）をダブルクリック。以下を自動で行います。
   macOSでは初回のみ、ターミナルで `chmod +x *.command && xattr -dr com.apple.quarantine .`
   を一度実行してからになります（zipが実行権限を保持しないため）。
   - venv 作成 (`.venv`) と `pip install -r requirements.txt`
   - `config.yaml` が無ければ `config.example.yaml` からコピー
   - `.env` が無ければ `.env.example` からコピー（**その後、必ず`.env`を編集してAPIキーを設定してください**）
   - rekordboxデータベースへの接続確認（復号キーの取得はpyrekordboxが自動で行うため手動操作は不要）
   - `videos/` `assets/` `output/` `data/` `logs/` フォルダ作成
2. `.env` を開き、`YOUTUBE_API_KEY=` の後ろに手順2で発行したキーを貼り付けて保存。
3. `videos/` フォルダに手持ちのアニメOP/ED・MV等のローカル動画を置きたい場合はここに配置
   （ファイル名は `Artist - Title.mp4` のような形式を推奨。曖昧一致で照合します）。
4. `assets/fallback.mp4` に、検索失敗時に流すループ用のVJ映像を1本用意してください（同梱していません）。
5. rekordboxを一度起動し、DJコントローラーで少し曲を再生してから終了してください
   （`master.db` が生成されていること、History機能が有効であることを確認するため）。

## 起動

`start.bat`（macOSは `start.command`）をダブルクリックするだけです。venv起動 → サーバー起動まで自動で行います。

起動後：

- OBSで「ブラウザ」ソースを追加し、URLに `http://localhost:8765/output` を指定（1920x1080）。
  「ソースが非表示の間もアクティブに保つ」を有効にしてください。
- 管理画面（任意）: ブラウザで `http://localhost:8765/admin` を開く。
- 初回のみ、管理画面の **[▶ Enable BLITZ PULSE]** ボタンを一度押してください（ブラウザの自動再生ポリシー対策。
  ミュート状態なので通常は不要ですが、環境によって必要になる場合があります）。
- あとはrekordboxで普段通りDJするだけです。曲が変わると自動で映像も切り替わります。

## OBSシーン構成の例

```
Scene: VRC_DJ
├ VJ_AUTO          ← Browser Source (http://localhost:8765/output), 画面全体
├ Logo
├ Overlay
├ Now Playing       ← Text Source (output/ArtistTitle.txt を読み込み)
└ ...
```

OBS内蔵ChromiumでYouTube IFrame Player APIの動作が不安定な場合は、代わりにローカルのChrome/Edgeで
`http://localhost:8765/output` を開き、OBSの「ウィンドウキャプチャ」で取り込む方法も利用できます
（この場合もYouTube側は引き続き公式IFrame Playerです）。

## 管理画面（曲と映像のマッピング）

`http://localhost:8765/admin` で以下ができます。

- 現在の Artist / Title / 映像ソース種別 (Local/YouTube/ニコニコ/Fallback) の確認
- 現在曲・各デッキの待機曲・未帰属の待機曲から動画の候補検索へ移動
- 候補を確認して登録、またはYouTube・ニコニコ動画のURL / 動画IDを直接登録
- 登録済みマッピングは即プリロードに反映され、次回以降も同じ動画を使用
- ローカル動画への切替 / Fallback映像への強制切替 / 映像停止
- 候補の「除外」でブラックリスト登録
- YouTube API状態・キャッシュHIT/MISS状況の簡易表示

## 手動マッピング (`mapping.json`)

管理画面の「マッピング」で「YouTube自動検索・自動選択」を切り替えます。初期設定はオフです。
オンにすると登録済み映像、ローカル、キャッシュで解決できない曲を検索します。
検索1回で25件まで取得し、一括確認後に最大20件表示します。曲名・アーティストが一致し、
スコア基準とAPIの再生条件を満たした候補を自動採用します。該当なしなら待機映像で選択を待ちます。
自動採用はキャッシュに保存されます。手動登録では管理画面の無音プレビューで再生開始を確認してから保存します。
Outputでエラー100、101、150が出た動画は、そのサーバーで10分間除外します。

```json
{
  "lia|鳥の詩": { "type": "youtube", "video_id": "XXXXXXXXXXX" },
  "eufonius|リフレクティア": { "type": "local", "path": "true_tears_op.mp4" }
}
```

キーは `normalize(artist) + "|" + normalize(title)` です（詳細は `server/matching/normalize.py`）。
管理画面から保存すると自動でこの形式で追記されます。YouTube指定は **URLではなくVideo ID** を保存します。
指定したVideo IDが後日再生不能になった場合は自動検出してログに警告を出し、通常の検索チェーンにフォールバックします。

## ブラックリスト (`blacklist.json`)

管理画面の候補一覧から「除外」を押すと、その動画ID/チャンネルIDが登録され、以後の検索結果から除外されます。

## 設定ファイル (`config.yaml`)

主な項目は [config.example.yaml](./config.example.yaml) を参照してください。特に調整することが多い項目：

| 項目 | 説明 |
|---|---|
| `realtime.enabled` | Bridgeリアルタイム連動のON/OFF |
| `realtime.bridge_url` | BLITZ PULSEが購読するBridgeイベントURL（既定 `ws://127.0.0.1:8766/events`） |
| `bridge.provider` | Deck検出方式（`direct_memory` / `mock`） |
| `bridge.expected_rekordbox_version` | MASTER連動を許可する版（7.3.0利用時も `7.2.18` のままで可） |
| `bridge.history_fallback_enabled` | ファイル検知が使えないときHistory DBで代替するか（既定ON）。ファイル検知が接続している間、Historyはポーリングを止める（曲名とデッキの両方が確定するファイル検知に対し、Historyはデッキを推測するしかないため） |
| `video.crossfade_ms` | クロスフェード時間（リアルタイム連動では150〜500ms推奨、既定250） |
| `video.scaling_mode` | `fit`(黒帯) / `fill`(拡大埋め) / `crop` ※ローカル/フォールバック動画のみ |
| `track_detection.confirmation_seconds` | 曲確定までのデバウンス秒数 |
| `youtube.auto_accept_score_threshold` | この値未満のスコアは自動採用せず要確認扱い |
| `youtube.minimum_search_interval_seconds` | API検索のクールダウン（quota節約） |
| `youtube.verification_ttl_days` | キャッシュ済みIDをバックグラウンド再検証する周期 |
| `rekordbox.poll_interval_seconds` | rekordbox DBのポーリング間隔 |
| `recognition.enabled` | 音声認識を使うか |

APIキーは `config.yaml` には書かず、必ず `.env`（`YOUTUBE_API_KEY`）または Windows環境変数から設定してください。

### リアルタイムDeck連動（Rekordbox Bridge）

Rekordbox Bridge はBLITZ PULSE独自のクリーンルーム実装です。**外部ツールのインストールは不要**で、
起動スクリプトから自動的に起動します。Deck状態が取得できると以下の動作になります
（**Windowsのみ**。macOSはロード検知のみで、ロードした時点で映像が切り替わります）。

```text
次曲をDeckへロード → その場で映像を検索・裏Playerへ事前ロード（表示は変わらない）
　↓
DJがMixしてMasterが切り替わる → ほぼ同時（内部遅延 数ms）に映像もクロスフェード
```

Hot Cue / Beat Jump / Loopを使っても映像はワープしません（曲内の再生位置と映像は非同期）。

起動スクリプトは動画側とは独立したRekordbox Bridgeも起動します。ブラウザで
`http://127.0.0.1:8766/` を開くと、Deck 1〜4の曲名、PLAYING、TEMPO MASTER、検出遅延、
最後のJSON eventを動画機能とは無関係に確認できます。

**動作条件：**

- rekordbox のメモリ読み取りには**管理者権限**が必要です。権限がない場合、Bridgeは
  Deck検出を行わずHistory DB／音声認識へ自動的に移行します。
- macOSではメモリ読み取り自体を行いません。Bridge診断は `PLATFORM_UNSUPPORTED` を表示し、
  ロード検知で動作します（異常ではありません）。
- 読み取りは **READ ONLY** です（`PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ` のみ）。
  rekordboxへの書き込み・改変は一切行いません。

> **Windows版の対応状況（2026-12-13）**
> 起動中の実行ファイルの版を自動判定します。7.2.18と7.3.0はMASTERと再生位置を検証済みです。
> 未検証の版では診断に `OBSERVATION_REQUIRED` と表示され、ロード検知で映像が切り替わります。
> 実機検証の結果は
> [REKORDBOX_BRIDGE_REPORT.md](./REKORDBOX_BRIDGE_REPORT.md) を参照してください。

Deck検出が利用できない・途絶えた場合は、BLITZ PULSEは自動的に下記のフォールバック検出へ移行し、
復帰すると自動でリアルタイム方式へ戻ります。管理画面の接続表示と「Last switch latency」で状態を
確認できます。

rekordbox無しでBridgeだけを試す場合：

```text
.venv\Scripts\python.exe -m bridge --mock
```

その後、`POST /debug/deck/1/load`、`POST /debug/deck/1/play`、
`POST /debug/master/1` を使えます。Mockも本番と同じEvent Bus・状態機械を通ります。

### 曲検出方式の切り替え（`rekordbox.detection_method`）— LINK切断時のフォールバック

| 値 | 動き | 向いているケース |
|---|---|---|
| `auto`（既定） | rekordbox History DBを優先し、失敗時のみ音声認識にフォールバック | 標準的な運用 |
| `history_db` | History DBのみ | 音声認識を使いたくない場合 |
| `audio` | 音声認識のみ（rekordbox DBは見ない） | 2デッキ運用で「左右どちらのデッキか」の誤検出に困っている場合。実際に鳴っている音を直接認識するのでデッキを問わない |

`audio` を使う場合は `recognition.enabled: true` にし、`recognition.loopback_device` にキャプチャ対象のデバイス名（部分一致）を設定してください。DJミキサー出力を仮想オーディオケーブル（[VB-Audio Virtual Cable](https://vb-audio.com/Cable/) 等）経由にしている場合は、その録音側デバイス名（例: `"CABLE Output"`）を指定すると確実です。デバイス名の一覧は以下で確認できます。

```
.venv\Scripts\python.exe -c "import soundcard as sc; [print(m.name) for m in sc.all_microphones(include_loopback=True)]"
```

> ⚠️ 音声認識には `shazamio`（Shazamの非公式APIラッパー）を使用しています。Shazam/Appleが公開する開発者向け利用規約でカバーされた使い方ではない点に留意してください（詳細はARCHITECTURE.md 1.7節）。規約準拠を厳密に優先したい場合は、`server/detection/audio_recognition.py` を [AudD.io](https://audd.io/) 等の公式音声認識APIに差し替えることを推奨します。

## トラブルシューティング

- **曲が検出されない**：rekordboxを一度でも再生した状態で終了しているか確認。`logs/` の最新ログで
  `master.db` の読み込みエラーが出ていないか確認してください。`.venv\Scripts\python.exe scripts\dump_rekordbox_history.py`
  で直接DBを覗けます（復号キーの取得はpyrekordboxが自動で行います）。
- **YouTube検索が動かない**：`.env` の `YOUTUBE_API_KEY` が正しいか、Google CloudでYouTube Data API v3が
  有効化されているか確認してください。管理画面の「YouTube API」欄にエラー内容が表示されます。
  quota超過の場合は翌日リセットされるまで、ローカル動画/既存キャッシュ/fallback.mp4で運用が継続されます。
- **重い/カクつく**：`videos/` にローカル動画を用意してYouTube検索そのものを減らす、管理画面のブラウザ
  タブを閉じておく、などが有効です。

---

## YouTube利用規約について（重要）

自動検索にはYouTube Data API v3を使用します。キーはサーバー側だけで読み込みます。
自動検索オフ時の手動検索には、公開検索ページを読む旧設定（`scrape`）があります。
[YouTube利用規約](https://www.youtube.com/static?template=terms)と
[開発者ポリシー](https://developers.google.com/youtube/terms/developer-policies)は
自動アクセスやスクレイピングを制限しています。公式APIを使う場合は `search_backend: api` を指定します。

## 著作権・上映権について（重要・必ずお読みください）

**動画を技術的に再生できることと、イベント・VRChat・配信等の場で当該コンテンツを
上映・公衆送信する権利があることは別問題です。** 「YouTube公式APIで取得した動画だから上映して良い」
とは自動的にはなりません。ローカル動画・YouTube動画いずれについても、以下を利用者ご自身の責任で
確認してください。

- 著作権者の許諾条件
- 各イベント主催者側の規定
- VRChat上でのコンテンツ利用に関する規約
- 配信先プラットフォームの規約

本ツールはこれらの可否を判定・保証するものではありません。

## 開発フェーズ（実装状況）

- [x] Phase 1: 技術調査（ARCHITECTURE.md参照）
- [x] Phase 2: MVP（検出→検索→表示→OBS）
- [x] Phase 3: ローカル動画優先 / SQLiteキャッシュ / クロスフェード / フォールバック / Now Playingテキスト
- [x] Phase 4: 管理画面（候補選択・再検索・マッピング保存）
- [x] Phase 5: start.bat / エラー処理 / README（本番安定化は運用しながら継続調整推奨）


## ニコニコ動画（試験版）

このPCでは管理画面 http://localhost:8765/admin と縦フェーダー用の
http://localhost:8765/output?mix=flx4 を使います。旧127.0.0.1の画面も自動で移動します。
OBSに前の画面が残っている場合はブラウザソースを更新してください。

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
