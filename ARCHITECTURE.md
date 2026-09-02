# ARCHITECTURE.md — BLITZ PULSE 設計文書

このドキュメントは技術調査の結論と、それに基づく全体設計をまとめたものです。実装前に必ず一読してください。

> **改訂履歴**：初版はYouTube映像を `yt-dlp` で直接ストリームURL抽出する設計だったが、
> YouTube利用規約・API Services Terms・Developer Policies準拠を最優先する方針に変更し、
> **YouTube Data API v3（検索・検証）+ YouTube IFrame Player API（再生）** のみを使う設計に全面改訂した。
> 本ドキュメントは改訂後の内容のみを記載する。

---

## 1. 技術調査 結論

### 1.1 rekordbox の現在再生曲取得

| 方式 | 概要 | 判定 |
|---|---|---|
| **A. rekordbox History DB ポーリング（採用・Primary）** | rekordbox は再生したトラックを自動で「History」プレイリスト（`djmdHistory` / `djmdSongHistory` テーブル）に記録する。これを [pyrekordbox](https://github.com/dylanljones/pyrekordbox)（OSS・積極的にメンテナンスされている）で定期的に読み取り、最新セッションの最後のトラックを「現在再生中」とみなす。 | **採用** |
| B. Pro DJ Link (Beat Link Trigger等) | DDJ-FLX4のような内蔵ミキサー機ではリンク情報が出ない、または追加ライセンスが必要な場合があり不確実。 | 不採用（追加課金なし要件） |
| C. rekordbox 内蔵配信(Shoutcast/Icecast)メタデータ | 調査の結果、rekordbox には内蔵配信機能が無いことを確認（外部エンコーダが必要）。 | 不採用（存在しない） |
| D. 画面OCR | rekordbox画面が可視状態である必要があり、VRChat/OBSを前面にする本番運用と相性が悪い。 | 不採用 |
| E. Shazam系音声認識 (shazamio) | PCオーディオループバックを定期的にフィンガープリント照合。 | **実運用で Primary へ格上げ（1.7節参照）** |

**留意点（History DB方式）**：History への追記タイミングは数秒〜十数秒のラグが出ることがある。2Deck時の「実際に客席に聞こえている曲」判定について、History DBにはChannel Fader/Crossfaderの値が記録されないため、**「最後に再生が開始されたデッキ」を現在曲とみなす簡易ロジック**を採用している。しかし実運用（DDJ-FLX4での2デッキ運用）で、次曲を先にPLAYして仕込んでから後でフェーダーを上げる、という一般的なDJ操作をすると、History上の「再生開始順」と「実際に聞こえている順」がズレて誤ったデッキの曲を拾い続けるケースが確認された。この根本原因はHistoryにデッキ情報が無いことなので、History方式のままでは解消できない。次善策として、admin画面に「クロスフェーダー」（直近2曲を手動選択できるUI、3.7節）を用意している。加えて、Deckロード中のチラつきや瞬間的なMaster切替による誤爆を防ぐため、**`track_detection.confirmation_seconds`（既定2秒）だけ同じ候補が継続してから確定**するデバウンスを挟む（詳細は3.2節）。

`master.db` は SQLCipher で暗号化されているが、pyrekordbox（`sqlcipher3-wheels` 同梱）が復号キーの取得・復号を自動で行うため、利用者側での手動操作は不要（実機確認済み）。rekordboxの大型アップデートで暗号化方式が変わった場合、pyrekordbox側のアップデート追従が必要（保守ポイント）。`setup.bat` はセットアップの最後に `scripts/dump_rekordbox_history.py` を実行してDB接続を自動確認する。

実装は `db.get_history()`（`DjmdHistory` を返す）→ 各セッションの `.Songs`（`DjmdSongHistory` のリスト、`.TrackNo` で順序管理）→ `.Content`（`DjmdContent`、`.Title`/`.Artist.Name`）という、pyrekordbox公式チュートリアルで示されている高レベルAPI・リレーションシップのみを使う。pyrekordboxは調査時点でクラス名を `Rekordbox6Database` から `MasterDatabase` へ移行中だったため、`server/detection/rekordbox_history.py` の `_import_pyrekordbox()` は両方のクラス名・モジュールパスを試すフォールバックを持つ。スキーマ関連のトラブル時は `scripts/dump_rekordbox_history.py` で実際の戻り値を確認できる。

### 1.7 検出方式の格上げ：音声認識をPrimaryにする判断（実運用フィードバックによる改訂）

実際にDDJ-FLX4での2デッキ運用を試した結果、History DB方式の「デッキ左右の取り違え」が実用上無視できない頻度で発生することが確認された。これを受けて、`rekordbox.detection_method: audio` を選べば **音声認識のみ** で動作するモードを追加した。

- **メリット**：実際にスピーカーから聞こえている音（＝仮想オーディオケーブル経由でキャプチャした音）を直接認識するため、デッキの左右を問わず常に「今鳴っている曲」を検出できる。History方式のような構造的な誤検出が原理的に起きない。
- **デメリット・留意点**：
  - 1回の認識に数秒（`recognition.capture_seconds`、既定5秒）の音声キャプチャ＋API往復が必要なため、瞬間的な切り替わりへの追従はHistory方式の理想値より遅くなり得る（実測でおよそ7〜8秒/回）。
  - Shazamが返すタイトル・アーティスト名は英語ローマ字表記になることが多く（例：「創聖のアクエリオン」→「Sousei No Aquarion」）、rekordboxのタグ（原語表記）と表記ゆれが生じる。YouTube検索クエリにもそのまま使われるため、検索精度に影響する場合がある。
  - **規約上の留意点（重要）**：`shazamio` はShazamの非公式（アプリ内部向け）APIをリバースエンジニアリングして利用するラッパーであり、Shazam/Appleが公開する開発者向け利用規約でカバーされた使い方ではない。代替として公式の音声認識API（例：AudD.io、従量課金・明確な利用規約あり）も検討したが、本プロジェクトでは「エロゲ・アニメソング等ニッチな楽曲の認識精度」を優先する利用者判断により、`shazamio` を採用している。YouTube側の判断（1.2節：規約準拠を最優先）とは異なる基準を採用している点に注意。個人のワンオペDJ用途を想定しており、商用配信等リスク許容度が異なる用途で使う場合は AudD.io 等への切替を推奨する（`server/detection/audio_recognition.py` を差し替えることで対応可能）。
  - `_capture_wav()` はブロッキングI/Oのため、必ず `asyncio.to_thread` 経由で呼び出す（Primary運用でサーバー全体が毎回数秒フリーズするのを防ぐため）。

`detection_method: auto`（既定）はHistory DBを優先しつつ失敗時のみ音声認識にフォールバックする従来の挙動を維持しており、`history_db` / `audio` と合わせて用途に応じて選択できる。

### 1.8 リアルタイムDeck連動への再設計（最新・現行のPrimary方式）

検出遅延を最小化するため、検出アーキテクチャを「リアルタイムDeck情報 + 先読み + Master切替」中心に再設計した。**現行の優先順位は以下の通り**（1.1〜1.7の方式はフォールバックに降格）：

```text
1. DirectMemoryProvider (BLITZ PULSE独自クリーンルーム実装)  ← Primary
2. rekordbox.detection_method (auto/history_db/audio)  ← Deck検出が未確立/切断時のフォールバック
```

**検出方式**：BLITZ PULSE独自の**クリーンルーム実装**。第三者製ツールのコード・データ形式・オフセットは一切参照せず、rekordbox 7.2.18を**ブラックボックス観測**して得た構造だけを使う。制約：

- Windows APIは**READ ONLYのみ**。`OpenProcess`は`PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ`のみを要求し、`PROCESS_VM_WRITE` / `WriteProcessMemory`は使用しない
- 固定オフセットを埋め込まず、**実行時に探索する**（下記の署名ルール）
- 未検証のアドレスは本番Providerで使用しない。`bridge/layouts/{version}.json`が`validated: true`になるまで`DirectMemoryProvider`はCONNECTEDを名乗らない

**Deck識別の探索ルール**（`bridge/observation.py`のREAD ONLY観測で確立）：

1. トラックのタイトル文字列を、`UTF-8` → 2バイト整列パディング → 同一文字列の`UTF-16LE`コピー、という隣接レコード署名で探す
2. その署名サイトのうち、**整列64-bitポインタからの参照がちょうど1件**のものだけを残す
3. 残った参照元はいずれも単一のprivate heap regionに一定strideで並ぶ = デッキスロット列

実測（7.2.18 / 2デッキロード時）：署名一致は全ヒープ5.7 GB中3箇所のみ、うち参照1件はデッキごとに1つ。参照元2つは同一region内に stride 0x44A0 で並んだ。PLAY / STOP / MASTER切替のいずれでもこのポインタは変化せず、**transport操作でtrack identityが不変**であることを実測で確認済み。

**パイプライン**（独立`bridge/` + `server/realtime/bridge_client.py`）：

```text
rekordbox.exe (READ ONLY プロセスメモリ観測)
   ↓ deck title record        ↓ play/position候補        ↓ tempo master候補
bridge.providers.DirectMemoryProvider (署名探索・再探索)
   ↓ ProviderSink observation
bridge.core.EventEngine (50ms metadata settle / previous→current差分 / PLAY状態機械)
   ├ deck_track_loaded / deck_play_started|stopped / tempo_master_changed
   ├ master_track_changed（tempo master AND position進行時のみ）
   └ EventBus → ws://127.0.0.1:8766/events + /api/status|decks|master
   ↓ JSON event
BridgeClient → DeckStateManager (BLITZ PULSE側)
   ├ Deckロード時: resolve(mapping→local→cache→YouTube検索) → WS "preload" → 裏Playerでcue
   │   ・per-deck generationカウンタで、resolve中に曲が差し替わった場合の古い結果を破棄
   ├ Master変化時: 準備済みなら WS "switch" のみ（検索・I/O一切なし）→ 実測レイテンシ0〜5ms
   │   ・未準備なら現在映像を継続し、resolve完了時に自動switch（曲検索が間に合わない場合の要件）
   └ Deckイベント未観測の曲がMasterになった場合: cold resolve（起動直後・Deck数超過時の保険）
```

**フロントエンド**（`output.js`）：固定2レイヤー構成を廃止し、トラックキー毎の動的レイヤー方式に変更。理由は**iframeはDOM上で親を移動するとリロードされ、準備済みYouTube Playerが破棄される**ため、各レイヤーは preload の時点で最終位置に生成し、以後 opacity 遷移のみで切り替える。YouTubeはミュート・非表示で一度decoderをprimeして直ちにpauseし、switch時はseekせずresumeする。ローカル動画も未再生のままpreloadする。rekordbox positionから映像playerへのseek命令は存在しない。プール上限は「表示中1 + 待機2（Deck毎）」で、超過分は古い順に `destroy()`。

**接続監視**：Deck観測が `bridge.stale_seconds`（既定5秒）途絶えたら `DISCONNECTED` → `DetectionManager`（履歴/音声認識フォールバック）が自動再開。復帰すれば自動でフォールバックを休止しリアルタイム方式へ戻る。Bridge診断画面にCONNECTED/DEGRADED/DISCONNECTED、Provider、最終観測からの経過、検出遅延、最後のeventを表示する。レイアウト未検証のあいだは `OBSERVATION_REQUIRED` / `DEGRADED` を表示し、History DBで動作する。

**互換性ゲート**（`bridge/compatibility.py`）：受理するのは独自形式 `blitzpulse-rekordbox-layout-v1` のみ。`bridge/layouts/{target}.json` が存在し、`rekordbox_version` が対象と一致し、`validated: true` である場合にだけ `READY` になる。いずれかを欠くと `OBSERVATION_REQUIRED` に留まり、Deck連動は有効化されない。未検証アドレスへのアクセス、`PROCESS_VM_WRITE`、rekordbox DB書込みは行わない。

**観測ツール**（`bridge/observation.py` / `scripts/observe_*.py`）：レイアウト確立のためのREAD ONLY観測群。返すのは**アドレス・リージョン属性・カウンタのみ**で、メモリ内容・周辺バイト・復号した文字列は返さず記録もしない。`survey_regions`（VirtualQueryExのみでアドレス空間を実測）、`find_texts`（複数needleを1パスで探索）、`find_pointer_references`（整列64-bitポインタ参照）、`watch_window`（小窓の時系列挙動分類）、`find_monotonic_slots`（ヒープ全域の単調増加スロット検出。リージョンをバッチ処理して破棄するためピークメモリは`samples × batch_bytes`に固定され、スナップショットをディスクへ書かない）。

**遅延実測**（シミュレータによるE2Eテスト）：Master変化イベント→switch配信 = 0〜5ms（内部）、metadata settle 50ms + WebSocket配信込みでも63ms。目標の100ms未満を達成。`crossfade_ms` の既定は800→**250ms**に短縮（`video.switch_mode: next_beat|next_bar` は将来拡張用のプレースホルダー）。

### 1.2 YouTube検索・再生方式（最優先で規約準拠）

**判断基準**：規約準拠 > 本番安定性 > DJ中の操作量の少なさ > quota節約 > PC負荷 > 自動化率 > 実装の簡単さ。

- **検索**：**YouTube Data API v3** の `search.list` / `videos.list` のみを使用する。APIキーが必要（README参照）。非公式検索・スクレイピング・`yt-dlp`によるダウンロード系機能は一切使用しない。
- **再生**：**YouTube IFrame Player API** のみを使用する。`youtube.com/iframe_api` を読み込み、`YT.Player` を生成して `loadVideoById`/`playVideo`/`mute`等、公式メソッドのみで制御する。ストリームURLの抽出・`<video>`への直接読み込みは行わない。ブランド表示や必須UIをCSS/DOM操作で隠す処理も行わない。
- **APIキーの扱い**：APIキーは BLITZ PULSE のローカルサーバー（Python側）でのみ使用し、OBS Browser Source へ配信される HTML/JavaScript には一切埋め込まない。`.env`（`YOUTUBE_API_KEY`）から読み込み、ログにも出力しない。

この方式により、YouTube由来の映像はダウンロード・キャッシュされず、常に公式プレイヤー経由でストリーミング再生される。広告表示やブランドUIの扱いも含め、YouTube側の挙動をそのまま尊重する。

### 1.3 OBS Browser Source × IFrame Player API

- OBS の Browser Source は Chromium (CEF) ベースであり、YouTube IFrame Player API・ミュート付き自動再生ともに問題なく動作する。
- IFrame Player は `mute: 1` かつ `autoplay: 1` の `playerVars` で生成し、`onReady` で改めて `mute()` → `playVideo()` を呼ぶことで自動再生ポリシーに対して二重に備える。
- 万一OBS内蔵Chromiumでの動作が不安定な場合の代替案として、README に「ローカルChromium/Edgeで `/output` を開き、OBS Window Captureで取り込む」構成を明記する（この場合もYouTube側は引き続き公式IFrame Playerを使用する）。
- OBSの「ソースが非表示の間もアクティブに保つ」を有効にするようREADMEで案内する（バックグラウンドロードを妨げないため）。

### 1.4 Embed制限・再生可否の再確認

`search.list` の時点で `videoEmbeddable=true`・`videoSyndicated=true` を条件に含めるが、これだけでは埋め込み再生可能性を完全に保証できない（キャッシュの陳腐化、後日の権利者変更等）。そのため、候補を絞り込んだ後に **`videos.list`（`part=status,snippet,contentDetails`）を1回だけ呼び、`embeddable` / `privacyStatus` / `regionRestriction` / `uploadStatus` を確認**した上で採用する。キャッシュ済みIDも `verification_ttl_days` を超えたら裏で再検証する（3.5節）。

### 1.5 APIキー・quotaの現実性

- YouTube Data API v3 は無料枠（既定 1日10,000 unit）で運用可能。`search.list` は1回100 unit、`videos.list` は1回原則1 unitと軽量。
- quota節約のため、**同一曲について毎回検索しない**（手動Mapping→ローカル動画→SQLiteキャッシュの順で検索を回避）。検索する場合も**段階的クエリ**（`youtube.max_search_stages`、既定3段階）とし、十分なスコアの候補が見つかった時点で打ち切る。また `youtube.minimum_search_interval_seconds`（既定30秒）でAPI呼び出し全体にクールダウンをかける。
- README に Google Cloud Console でのプロジェクト作成〜APIキー発行〜制限設定〜quota確認手順を記載する。

### 1.6 ローカル動画とYouTubeを同じUIで扱う方法

ローカル/フォールバック動画はプレーンな `<video>` 要素、YouTube動画は `YT.Player`（IFrame）というように**内部実装は異なる**が、`output.js` 側では両者を同じ「レイヤーオブジェクト」として抽象化し、`playSource(source)` という単一の関数からクロスフェード制御する（詳細は3.4節）。

**背景ぼかし合成について**：ローカル/フォールバック動画は同一動画をもう1枚複製して背景に敷きぼかすことで、`fit`（レターボックス）時の黒帯を軽減できる。しかしYouTube IFrameは別オリジンの埋め込みコンテンツであり、ピクセルデータを読み出して複製・加工することはできず、複製再生は二重のPlayerインスタンスを常時走らせることになり負荷面でも避けたい。そのため、**背景ぼかしはローカル/フォールバック動画のみに適用し、YouTube動画は単色（黒）レターボックス**とする。

---

## 2. 全体構成図

```
┌─────────────┐      poll (2-5s)      ┌────────────────────┐
│ rekordbox   │ ───────────────────▶  │ detection/           │
│ master.db   │  (pyrekordbox, RO)    │  rekordbox_history.py│
└─────────────┘                       └─────────┬────────────┘
                                                 │ TrackInfo(artist,title)
      (fallback, config有効時のみ)                ▼
┌─────────────┐   loopback capture    ┌────────────────────┐
│ PC音声出力   │ ───────────────────▶  │ detection/           │
│ (WASAPI loop)│  (shazamio)           │  audio_recognition.py│
└─────────────┘                       └─────────┬────────────┘
                                                 ▼
                                       ┌────────────────────┐
                                       │ detection/manager.py │  正規化 + confirmation_seconds
                                       └─────────┬────────────┘   デバウンス
                                                 │ on track confirmed
                                                 ▼
                       ┌───────────────────────────────────────────┐
                       │ matching/resolver.py                        │
                       │  mapping.json → local videos → cache(SQLite)│
                       │  → fallback（過去YouTube cacheは再利用）   │
                       └─────────┬─────────────────────────────────┘
                                 │ VideoSource(kind, video_id or path)
                                 ▼
                       ┌────────────────────┐        ┌───────────────────┐
                       │ matching/            │        │ nowplaying_writer  │
                       │  youtube_api.py       │        │  → output/*.txt    │
                       │  (search.list/        │        └───────────────────┘
                       │   videos.list, サーバー側)│
                       └─────────┬────────────┘
                                 ▼
                       ┌────────────────────┐  WebSocket  ┌────────────────┐
                       │ FastAPI server       │◀───────────▶│ admin.html       │
                       │  /output /admin /ws   │            │ (管理画面)        │
                       │  /media/* (local/fb)  │            └────────────────┘
                       └─────────┬────────────┘
                                 │ WebSocket push: {kind, video_id or play_url}
                                 ▼
                       ┌───────────────────────────────┐
                       │ output.html (OBS Browser Source) │
                       │  Player A / Player B の二重構成  │
                       │  - youtube: YT.Player (IFrame)   │
                       │  - local/fallback: <video>        │
                       │  crossfadeで opacity切替          │
                       └───────────────────────────────┘
```

**重要**：YouTubeの動画本体・音声はBLITZ PULSEサーバーを一切経由しない。サーバーが扱うのは `video_id` 等のメタデータのみで、実際の映像取得・再生はブラウザ（OBS内蔵Chromium）とYouTubeの公式IFrame Playerの間で完結する。

## 3. 設計詳細

### 3.1 データモデル（SQLite: `data/cache.db`）

**YouTube動画ファイル・ストリームURLは一切キャッシュしない。** 保存するのはメタデータのみ。

```sql
CREATE TABLE tracks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  normalized_artist TEXT NOT NULL,
  normalized_title TEXT NOT NULL,
  display_artist TEXT,
  display_title TEXT,
  source_type TEXT,                 -- 'local' | 'youtube' | 'fallback'
  local_path TEXT,
  youtube_video_id TEXT,
  youtube_title TEXT,
  youtube_channel_id TEXT,
  youtube_channel_name TEXT,
  youtube_embeddable INTEGER,
  youtube_last_verified TEXT,
  mapping_source TEXT,              -- 'auto_cache' | 'manual_mapping'
  manual_override INTEGER DEFAULT 0,
  last_used TEXT,
  created_at TEXT,
  updated_at TEXT,
  UNIQUE(normalized_artist, normalized_title)
);

CREATE TABLE blacklist ( ... ) -- 実体は blacklist.json 側で管理（3.6参照）
```

`mapping.json`（人手による最終上書き、常に最優先）と `cache.db`（自動採用の学習キャッシュ）は役割を分離する。管理画面から「この動画を採用」を押すと、まず `cache.db` に保存され、`save_mapping` が true の場合は `mapping.json` にも書き込む。

### 3.2 曲確定のデバウンス（`detection/manager.py`）

```
新曲候補検出
↓
候補キーが直前と異なる？
  ├ Yes → candidate_key更新、タイマーリセット、"Candidate Track" ログ
  └ No  → 経過時間 >= confirmation_seconds ?
             ├ Yes → confirmed_keyへ昇格、"Track Confirmed" ログ、on_track_change発火
             └ No  → 何もしない（待機継続）
```

これにより、Deckロード中のチラつきやCue操作、瞬間的なMaster切替による誤爆を吸収する。加えて `matching/normalize.py` の正規化キー比較により、同一曲の連続検出では再検索が発生しない。

### 3.3 検索クエリと段階的検索・スコアリング（`matching/youtube_search.py`）

クエリは以下の順で**1ステージ=1回の`search.list`呼び出し**として順に試し、`auto_accept_score_threshold` 以上のスコアが出た時点で打ち切る（`youtube.max_search_stages` で最大ステージ数を制限）:

1. `"{artist} {title} official"`
2. `"{artist} {title} Music Video"`
3. `"{title} アニメ OP"`
4. `"{title} アニメ ED"`
5. `"{title} ノンクレジット OP"`
6. `"{title} ゲーム OP"`
7. `"{artist} {title} PV"`
8. `"{artist} {title}"`（最終手段）

スコア = `content_score`（キーワードベース）+ `official_score`（チャンネル信頼度）:

- `content_score` 加点: `official`, `mv`, `music video`, `pv`, `op`, `ed`, `opening`, `ending`, `ノンクレジット`, `公式`
- `content_score` 減点(-5): `cover`, `歌ってみた`, `karaoke`, `カラオケ`, `instrumental`, `reaction`, `piano`, `guitar`, `nightcore`, `slowed`, `sped up`, `shorts`
- `content_score` 弱減点(-3・完全除外はしない): `amv`, `mad`, `remix`（ただし元曲タイトル自体に remix を含む場合は無効化）
- `official_score`: チャンネル名が「`- Topic`」で終わる（YouTube自動生成の公式アーティストチャンネル、強いシグナル +4）／アーティスト名とのあいまい一致 +3／レーベル名等のヒント +2／`official`という語を含む +1、を積み上げた**内部スコア**として扱い、「公式」と断定はしない。

ブラックリスト登録済み `video_id`/`channel_id` は検索結果から除外する。

上位候補（`youtube.max_candidates`、既定5件）に対して `videos.list` を**1回**呼び、`embeddable`/`privacyStatus`/`uploadStatus`/`regionRestriction` を確認し、再生不可のものは除外する。

### 3.4 Crossfade / 独立再生の実装方針（`output.js`）

- 2つのレイヤー（Player A / Player B相当）を常に保持。次の映像は非表示レイヤー側にロードする。
  - `kind === 'youtube'`: 非表示レイヤーに `YT.Player` を新規生成し `videoId` をロード。`onStateChange` で `PLAYING`/`BUFFERING` になるのを待つ（4秒セーフティタイムアウト付き）。
  - `kind === 'local'/'fallback'`: `<video>` を生成し `canplaythrough` を待つ。
- 準備ができたら `opacity` を CSS `transition`（`video.crossfade_ms`、既定800ms）でクロスフェードし、旧レイヤーは遷移完了後に **`stopVideo()` + `destroy()`**（YouTube）または `pause()`+`src`解放（local）で確実に破棄し、二重再生によるCPU/GPU負荷を残さない。
- **現在再生中レイヤーは rekordboxの再生位置と一切連動しない。** 曲が変わるまでは同じ動画をループ再生し続ける（YouTube側は `loop:1`+`playlist:videoId`、localは `loop` 属性）。Hot Cue/Beat JumpはDJソフト側のみで完結し、本ツールには一切のシーク要求を送らない。
- 検索中・ロード中は現在のレイヤーを止めない。次動画の再生準備完了イベント発火後にのみクロスフェードを実行する。
- OBS Browser Sourceの再読み込み（シーン切替・OBS再起動等）に備え、ページロード時に `GET /api/state` で現在のソースを取得し、`crossfade_ms=0` で即座に復元する。

### 3.5 キャッシュ再検証（TTL）

```
キャッシュ済みVideo IDを使用
↓
youtube_last_verified が verification_ttl_days を超えている?
  ├ No  → そのまま使用
  └ Yes → 現在の映像はそのまま再生を継続しつつ、
          裏で videos.list による再検証をバックグラウンドタスクとして実行
             ├ 再生可能 → youtube_last_verified を更新して終了
             └ 再生不可 → キャッシュ行を削除し、同じ曲がまだ再生中であれば
                          resolver.resolve() を再実行してクロスフェードで自己修復
```

DJ本番中に検証失敗で映像が止まることはない。

### 3.6 ブラックリスト・手動マッピングの無効化

- `blacklist.json`: `{"video_ids": [...], "channel_ids": [...]}`。管理画面の「除外」ボタンから追加。
- 手動マッピング (`mapping.json`) のVideo IDが再生不能になっていた場合（`_quick_check_playable`）、警告ログを出し、マッピングを無条件に信頼せず通常の優先順位チェーン（ローカル→キャッシュ→検索→fallback）にフォールバックする。

### 3.7 admin「クロスフェーダー」（History方式のデッキ誤検出の手動修正）

`rekordbox.detection_method: history_db` / `auto` 使用時のみ有効。`RekordboxHistoryDetector.recent_tracks` が直近History2件（重複除去済み）を保持し、`DetectionManager.recent_tracks` 経由でWebSocket state (`recent_tracks`) にブロードキャストされる。admin画面のスライダーUIから `POST /api/force_track {artist, title}` を叩くと、`DetectionManager.force_confirm()` が debounceを無視して即座にその曲をNow Playing扱いにし、次の自動ポーリングで同じHistory行を再度拾っても上書きされないよう `confirmed_key`/`candidate_key` を同時にピン留めする。`detection_method: audio` では音声認識自体がデッキ非依存のため、このUIは実質使わない（`recent_tracks` は常に空）。

### 3.8 パフォーマンス方針

- OBS Browser Source内で常時走るのは **YouTube IFrame Player 最大2枚（クロスフェード中のみ）**。クロスフェード完了後は旧Playerを `destroy()` して1枚に戻す。
- 管理画面 (`/admin`) は別ブラウザタブでの利用を想定し、常時起動は不要。
- `search.list` はquota・負荷両面で高コストなため、未登録曲へ自動実行しない。管理画面からの手動検索時だけ、3.3節の段階検索・早期打ち切り・レート制限を適用する。
- rekordbox DBポーリングは軽量なSQLクエリのみ。SQLiteキャッシュへの書き込みは曲変更時のみ（毎秒書き込みはしない）。

---

## 4. 既知の制約・今後の課題

- pyrekordbox のDBスキーマ解析はコミュニティのリバースエンジニアリングに依存しており、rekordboxの将来のアップデートで追従が必要になる可能性がある。
- YouTube Data API の無料quota上限に達した場合、検索は一時的に停止するが、手動マッピング・ローカル動画・既存キャッシュ・fallback.mp4は引き続き機能する。
- 2Deck時の「実際に聞こえている音」の厳密な判定（チャンネルフェーダー値等）は本バージョンでは非対応。
- 著作権・上映権の扱いについては README.md の「著作権・利用規約に関する重要な注意」を参照。本ツールはその判断を代行しない。
