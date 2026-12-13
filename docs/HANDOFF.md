# HANDOFF — BLITZ PULSE 独自 Rekordbox Bridge

更新: 2026-12-13 / 対象 rekordbox: 7.2.18.0311 / 7.3.0.0379

**先に `AGENTS.md` を読むこと。** 絶対条件・作業手順・方法論の教訓・撤回済みの主張は
そちらにある。観測の詳細な根拠は `REKORDBOX_BRIDGE_REPORT.md`。
このファイルは**現在の状態と次にやること**だけを持つ。

---

## 現在の状態

**Windows DDJ-FLX4 縦フェーダーミックス（2026-12-13）**
- 7.3.0.0379起動中にWinMMからDDJ-FLX4を同時オープンし実機の左 B0/CC19、右 B1/CC19 を各0〜127で確認。
  CC51は下位、B6/CC31は対象外。プロセスメモリからフェーダー位置を推定しない。
- /output?mix=flx4 は両方を一度動かした後、再生中の左右のフェーダー比で映像合成。
  両方下端で850msの待機映像フェード。通常 /output は従来どおり。
  管理画面の左右設定が既定以外ならURLのdecksに反映。OBSでURL更新が必要。
- 出力と管理メーターのMIDI入力共有・解放、模擬映像の合成を確認。実機OBSでの同時動画再生は未確認。
  旧メモ「案3」はこの方式で実装。Deck認識・曲の帰属は引き続きBridgeに依存。

**Windows版 rekordbox 7.3.0 MASTER連動（2026-12-13）**
- 7.3.0.0379で再起動を挟んだ2回の検証に合格。MASTER対象と再生位置のみ検証済み。
  既存の7.2.18設定でも起動中の7.3.0を自動選択。ほかの未検証版はLOADで切替。
- 検証記録は REKORDBOX_BRIDGE_REPORT.md の追補を参照。MASTER版の配布名は
  7.3.0-MASTER。先行の7.3.0-LOAD版はMASTER未対応。
- ライブラリ8,750件、ロード通知2件を確認。左右ラベル一致とOBS本番出力は未確認。

**停止中のfallbackと曲頭PLAY時の映像頭出し（2026-09-13）**
- 全Deck停止の猶予は既定1秒。LOAD/CLEARも停止判定へ反映し、停止通知の繰り返しで
  タイマーを延長しない。停止中のMASTER通知・遅延解決でfallbackを解除しない。
  fallback切替では前曲の残像を残さず、ブラウザの古い非同期切替も新しい要求を上書きしない。
- 停止→PLAYかつ通知位置0〜1秒のとき、表示対象の曲へrestart通知を送る。
  ローカル動画（背景含む）/YouTubeとも先頭へseek。途中再開・同じ曲の通常通知ではseekしない。
  これは連続同期ではなくPLAY通知に基づく頭出し。実機/OBSでの遅延は未測定。
- 起動時fallbackファイルは利用者の既存 `Documents/BLITZ/assets/fallback.mp4` を確認済み。
  手動設定の無効化（idle_fallback_seconds: 0）は維持。利用者設定には当該項目がなく既定値が適用。
- 同日配布物を区別するためportable builderに任意のSuffix引数を追加（内容検査は維持）。

**再探索で残る初期対象と曲の誤帰属を修正（2026-09-13）**
- EXE版の実ログ（データ保存先 `Documents/BLITZ/logs/blitzpulse.log`）で、15:51の
  初期対象が15:52の再探索後も保持され、別のMASTER対象がDeck 3として追加された。
  15:54に櫻ノ詩は旧Deck 1へ入り、16:01のMASTER 2→3では曲名なしのため映像通知が出ない。
  実機は2Deck運用・右MASTER。初期対象の正体までは未確認。
- 再探索で読み取り可能な旧対象は番号だけ保留し、新しいMASTERスロット群が連続して
  選ぶまで位置配信しない。Engineの旧曲名・保留中メタデータ・移動/LOAD時刻・重複抑止・
  認識進捗も撤回する。新しい対象は保留番号を再利用し、余分なDeck 3を作らない。
  本物の旧対象が再選択されれば旧番号に復帰。確認済みの3/4Deckは引き続き追加可能。
- 手動Deck番号登録後の曲名補完は候補が1Deckだけの場合に限定。
  2曲から「最近の曲」を推測して移す挙動を削除。手動曲指定の機能は維持。
- 再探索中にMASTERが切り替わった場合も、再利用番号へ新しく付いた曲名を二重に消さない。
- 最終コードで全474件合格（Provider関連57件を含む）。
- 修正版EXE配布: `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260913.zip`。
  ビルドの内容検査・frozen self-test・ZIP整合性確認に合格。利用中のEXEは上書き/再起動していない。
  実機再現と左右番号の一致は未検証。メモリレイアウト・探索offset・権限は変更なし。
  旧対象の曲名は安全に継承できないため再確認/再LOADまたは手動曲指定が必要な場合がある。

**MacのMASTER画面テストを追加（2026-09-03）**
- 依頼者は画面のMASTER表示で判別する方針を選択。2デッキ用の独立した診断画面を追加。
  起動ウィンドウまたは管理画面メニューから開ける。操作手順は `Readme_Master_Screen.txt`。
- 今回はChromeのウィンドウ共有を使うブラウザ内の画像比較。ScreenCaptureKitを直接呼ぶ
  ネイティブ実装ではない。ボタン2つの範囲と、Deck 1/2がそれぞれMASTERの見本を登録する。
  両ボタンの一致が0.6秒・3フレーム続いた場合のみ表示し、不一致・取得停止時は不明へ戻す。
- 画像と見本はページ内のみ。JSON確認記録に画像・曲名・ウィンドウ名は含めない。
  実機での遅延測定機能はなく、手動の正解記録はクリック時点の一致確認だけ。
- **Mac実機と実際のrekordbox画面は未検証。映像切り替えには未接続。** 現MacのLOAD検知には
  確実なDeck帰属がないため、MASTER番号から曲を推測して本番へ流さない。
  Macで手動・自動MASTER、OBS前面、最小化、共有終了を確認し、次に曲の対応付けを検証する。
  古い画像が新しいフレームとして届く場合は完全に見分けられないため、Macでこの点も確認する。
- WindowsでPython全466件・画像判定JavaScript18件合格。ブラウザのサンプルで
  範囲のドラッグ、見本登録、Deck 1/2切替、不一致、取得停止、確認記録を検証。
  静的ファイル4つの配信とJavaScript MIMEも確認。サンプル成功は実機成功を意味しない。
- WindowsのメモリProviderには変更なし。ソース配布検査は `.mjs` / `.css`にも拡大。
- M3担当者向けの最新版ソースZIP:
  `dist/BLITZ_PULSE_Mac1.0.0a_M3_ScreenMaster_AppBuild_rekordbox7.2.18_20260903.zip`
  （485,880 bytes、SHA-256 `d0e6e6af71474e11cc94655f6c5492c1a5e8e41997ebca13cd2ef6c7e127366d`）。
  ZIP整合性・最新ソース一致・個人データ除外を確認済み。`.app`完成品ではない。

**Macの.appビルド手順とMASTER調査の再確認（2026-09-02）**
- 利用MacはM3。Mac側で一度ビルドしてもらえることを依頼者が確認済み。
- `build_mac.command` → `scripts/package_mac.py` / `BLITZ_PULSE_Mac.spec`でPython同梱の
  `.app`を作る構成を追加。`mac_main.py`に管理画面・データフォルダ・終了ボタンを持つ
  起動ウィンドウを追加。データは`~/Library/Application Support/BLITZ PULSE`に保存。
- **Macバイナリ自体は未生成、Mac実機起動も未検証。** 作成担当者の手順は
  `Readme_Mac_App.txt`。Windowsで全466テスト合格。Macで同梱確認後、Finder起動・
  ロード検知・OBS出力・終了・設定保持を検証すること。
- `MAC_MASTER_REVIEW.md`に公式資料と判定を記録。「MacでMASTERが不可能」ではなく
  「現Providerでは未対応・他方式は未検証」。署名だけで保護対象のtask portは取れない。
- ScreenCaptureKitは他ウィンドウの裏でも対象を取得できるため、画面認識を前面必須として
  不採用にした理由はMacでは再検討可能。最小化中は停止する。アクセシビリティ属性と
  MIDI OUTも候補だが未実測。MASTERのDeck番号と曲の帰属は別途検証が必要。
- WindowsのMASTER探索・本番Provider・レイアウト・既存配布ZIPには変更なし。
  ソース配布の内容検査を`.command` / `.spec`にも拡大し、既存のバイナリ拒否を維持。
- M3担当者へ渡すソースZIP:
  `dist/BLITZ_PULSE_Mac1.0.0a_M3_AppBuild_rekordbox7.2.18_20260902.zip`
  （469,092 bytes、SHA-256 `893223507301743c3d3787a0de4822da0927f22c898176185f9a3077703d204c`）。
  `.app`完成品ではない。依存準備は担当Macで1回だけ必要。配布内容検査とZIP整合性確認済み。

**Deck 1/2の両方を確認するまで初期認識を完了にしない（2026-09-02）**
- direct memoryが接続しただけ（起動時にMASTER側1ブロックだけ見つかった状態）を
  `deck_link_ready` としていたため、完了ダイアログ後のDeck 2初回LOADが帰属不能になりやすかった。
- 現在のdirect-memory接続中に、MASTER多数決で採用済みの2つのDeckラベルから実際に位置通知が
  届くまで `0/2`〜`1/2` の認識中とする。Deck 1/2を順番にMASTERへ切り替え、必要なら短くPLAYする
  案内を管理画面に表示し、`2/2` で初めて完了ダイアログを出す。
- 切断時はこの進捗だけを消し、曲名帰属・MASTER探索・transport発見・Deck採番には変更なし。

**setup.bat再実行時の壊れたRust環境エラーを回避（2026-09-02）**
- pipは通信情報を作る際、BLITZ PULSEに不要なPATH上の`rustc`まで起動する。別用途のrustupが
  壊れているPCでは、再セットアップ時に「正しくないイメージ」ダイアログが出ていた。
- 依存関係の内容ハッシュとimport動作を確認し、準備済みならpipを起動せず再利用する。
  本当に更新が必要な場合だけ、rustup/cargoのPATHをその処理中だけ除外してインストールする。
- `setup.bat` は基本初回のみ。新しいZIPを別フォルダへ展開した時は、そのフォルダで1回実行する。
- テスター環境で `.venv` だけ作成済み・PyYAML未導入の途中状態から `start.bat` を実行し、
  `ModuleNotFoundError: yaml` になった。`start.bat` も同じ軽量チェックを毎回行い、不足時だけ
  自動修復するよう変更。正常時はpipを起動しない。
- 別テスターではPython 3.14が選ばれ、Windows wheelのないNumPy 2.1.2をソースビルドして
  コンパイラ不在で失敗した。対応を64bit Python 3.11〜3.13と明示し、setupはその範囲だけを
  選択する。3.14製の既存`.venv`は`.venv-unsupported`へ退避し、対応版で作り直す。
  pipにはbinary wheelのみを許可し、利用者PCでの予期しないコンパイルを禁止した。
- `setup.bat`内の日本語がcmd.exeに分断され、文の後半がコマンドとして実行される事象も実測。
  `start.bat`と同様にsetup本体をASCII限定とし、パッケージ検査を両batへ拡張した。
- 全 **294件合格**。実際の`setup.bat`をPython 3.11環境で完走確認済み。

**配布版の初期設定YAMLを修正（2026-09-02）**
- `config.example.yaml` の `youtube` 先頭3項目だけが過剰にインデントされ、`setup.bat` が
  不正な `config.yaml` を生成して起動時に `yaml.parser.ParserError` で停止していた。
- インデントを修正し、配布用設定を実際にYAMLとして読み込むユニットテストと、ZIP生成を
  中止するパッケージ検査を追加。
- 修正版ZIP: `dist/BLITZ_PULSE_Win1.0.0_rekordbox7.2.18_20260902.zip`。

**再生開始後に遅れて届くLOADの帰属を修正（2026-09-02）**
- 配布版の実測で、Deck 2の無名再生開始が02:25:48、FileAccessの曲名通知が02:25:53と
  **5.535秒後**になり、従来の「LOAD→2秒以内にDeckが動く」順序では曲名が永久に空欄になった。
- direct memory連動時、曲名のないDeckが実際に動き始めた後8秒以内にLOADが届き、候補が
  **一意のときだけ**そのDeckへ帰属する逆順の照合を追加。停止Deckには使わず、2Deckが候補なら
  推測せず保留し、8秒より古い再生開始も再利用しない。ブラウザ試聴単独は引き続き採用しない。
- MASTER探索・transport発見・Deck採番には変更なし。全 **284件合格**。

**管理画面UI（2026-08-31）**
- 常用画面を「再生中 / Deck / マッピング」の3領域に整理。独立していたクイック操作と
  現在曲向けYouTube候補は、Deck／マッピング内の同等操作と重複するため削除した。
- Deck番号登録、出力操作、誤検出修正、ローカル映像フォルダ、映像切替時間は
  「設定とトラブル対応」へ集約。必要な保守機能は削除していない。
- 装飾的なグラデーション、過剰なバッジ、英語の大文字見出し、絵文字を廃止し、
  Windowsの業務アプリに寄せた中立的なダークUIへ変更。狭い画面では1列に収まる。
- ハンバーガーメニューの移動、折り畳みの状態保存、実データ描画を実ブラウザで確認済み。
- ローカル映像フォルダは常用領域へ移動。パスの直入力ではなくOSのフォルダ選択画面を使う。
  動画選択は巨大なselectを廃止して、名前を絞り込める入力欄＋datalistに変更した。
- ローカル映像一覧は管理画面で5秒ごとに更新し、マッチング側も曲解決時に最大2秒間隔で
  インデックスを更新する。動画追加後の手動再スキャンは不要（ボタンは非常時用に残す）。
- 上記UI変更ではDeck検出・MASTER判定・曲帰属には触れていない。現在の全テストは **280件合格**。

**未ロード曲がDeckへ入る誤帰属を修正（2026-08-31）**
- 実ログで `バニラ求人 - メンズバニラ` が繰り返し `[LOAD]` になり、空のDeckへ入る事象を確認。
  ファイルの最終アクセス時刻はアクセス元プロセスを証明しないため、rekordbox以外の読み取りも
  通知され得るのに、「空のDeckが1つならそこへロード」と断定していたのが原因。
- direct memory連動中は、ファイル通知だけで空のDeckへ曲名を入れない。位置リセット、または
  直後の実再生でDeck自身が動いた場合にのみ帰属させる。MASTER選択や再探索だけでも採用しない。
- Deck位置リセットとファイル通知の照合窓を20秒から2秒へ短縮。20Hzの位置監視と1秒周期の
  ファイル監視には十分で、古いCUE／リセットを無関係なファイルアクセスが再利用できなくした。
- direct memory非対応環境（macOS等）は従来どおりファイルアクセスを主証拠として動作する。

**YouTubeはマッピング中心・新規曲の検索は手動（2026-08-31）**
- 通常の選択順は `mapping.json → ローカル動画 → 過去のSQLiteキャッシュ → fallback`。
  キャッシュに無い新規曲へYouTube検索を自動実行しない
  （`youtube.auto_search_enabled: false` が既定）。
- 管理画面から現在曲、各デッキの待機曲、未帰属の待機曲を検索フォームへ送れる。
  候補を人が確認して登録するか、YouTube URL / 動画IDを直接登録する。
- 過去のYouTubeキャッシュは従来どおり再利用する。手動で確定した登録は即座に
  ロード済みデッキを再解決し、次回以降も同じ映像を使う。
- 実ログで確認した429再試行ループに対し、120秒から指数的に伸びる通信休止を追加。
  休止中の手動検索は500ではなく、再試行可能時刻を含む503を返す。
- Deck検出、MASTER判定、曲のデッキ帰属ロジックには変更なし。

**停止Deckの古い曲名を手動消去（2026-08-31）**
- メモリ上では「空の停止Deck」と「曲をロードしてCUE待機中」が同じtransport状態に
  見えるため、時間切れによる自動消去は正しい待機曲まで消す。自動規則は追加しない。
- 管理画面の各Deckに「このDeckの古い表示を消す」を追加。停止中かつ非MASTERの場合だけ、
  Bridgeのidentityを消して `deck_track_cleared` を正式に配信する。再生中またはMASTERは409で拒否。
- 実例: Deck 1はfortissimoを正しく配信中だった一方、Deck 2に以前のHesitation Snowが
  position 0.05 / CUEDのまま残っていた。Bridge再起動で状態は消えたが、現在曲名も再LOADまで
  復元不能なので、今後は管理画面の消去ボタンを使うこと。

**Windows**
- `bridge/layouts/7.2.18.json` は `validated: true`。Bridge は `READY` になり、
  MASTER の transport block と再生位置のみを提供する（`does_not_provide` に
  deck number / track identity / play state を明記）。
- 曲名はメモリからは取れない。`FileAccessProvider` が `ReadDirectoryChangesW` で
  ロード時のファイルオープンを検知し、DBと照合して確定させる。
  デッキ帰属は「位置がリセットされたデッキ」から `EventEngine` が決める。

**macOS**（2026-08-30 追加）
- メモリ読み取りは未実装・未検証（対象側の保護条件とMac専用レイアウトの検証が必要）。
  `bridge/compatibility.deck_link_supported()` が唯一の分岐点で、`bridge/app.py` が
  import 自体を隔離する（`ctypes.wintypes` は Windows 以外で import 不可）。
- ロード検知は `bridge/mac_open_files.py` が `lsof` で rekordbox の
  **開いているファイル表**をポーリングする。プロセスメモリには触れないので、
  クリーンルーム規則の対象外なのは Windows と同じ。
- 映像は **MASTER 切替時ではなくロード時**に切り替わる（`history_track_detected`
  が既存の BLITZ PULSE 経路を駆動する）。診断は `PLATFORM_UNSUPPORTED` を表示する。
- **未検証**: rekordbox が macOS でロード中の音源ファイルを開いたままにするか。
  実機確認は `scripts/measure_load_notify.py`（両OS対応）。テスターに走らせること。

**2026-08-30 に直した「Deck 2 に曲が入らない」**

実ログ（`logs/blitzpulse.log` 19:43 セッション）から確認した4点。すべて回帰テストあり。

1. 起動時に曲が入っていないデッキは transport block が存在せず候補集合に入らないため、
   `master ± 0x960` のシード探索が空振りし、**MASTER になるまで永久に見えなかった**。
   → `_poll` が毎回シードアドレスを step 2 のルールで再検証するようにした（8バイト×2）。
2. 後から低いアドレスのblockを `adopt` すると**出音中のデッキ番号が入れ替わって**いた。
   → **採番はアドレス昇順のまま**（これが物理デッキと一致する。Deck1=`0x24C72315B60`
   < Deck2=`0x24C723164C0`）、ただし**discovery後に見つかったblockは既存の上に追加**し、
   間に挿入しない。番号が間違うことはあっても、動くことはない。

   ※ 一度「初回発見順」に変えたが、それだと Deck 1 が「discovery時にたまたま MASTER
   だったデッキ」に張り付き、**Deck1で再生中の曲が管理画面でDeck2になった**。撤回済み。
   アドレス順は1台での観測に基づくラベル付けであり、検証済みルールではない
   （`does_not_provide` に `deck_number` は残したまま）。
3. ロード由来の曲名が、デッキのリセットを検出できないと
   「6秒前に動き出したデッキ」= **再生中のデッキ1** に渡っていた（ログの
   `[ATTRIBUTE] history track -> deck 1` の連発がこれ）。
   → `observe_history_track(source=...)` で load / history を区別。load は
   リセット→唯一の停止デッキ→保留、の順でしか帰属しない。
4. `_monitor` が `CancelledError` しか捕まえておらず、予期しない例外で**無言で死ぬ**と
   位置報告が止まり、以後すべてのロードが帰属不能になった（19:45:21 の症状）。
   → 例外を握って5秒後に再開し、`log.exception` で必ず記録する。

**2026-08-31 深夜に直した「デッキが固定できない」**

実ログから確定した4点。すべて回帰テストあり。

1. **撤回済み: 相方デッキを近傍探索できるという主張。** `master ± 0x960` 決め打ちを撤回後、
   `0x1E0` の格子探索へ変更したが、これも2026-08-31 04:59の実測で撤回。実デッキ間隔は
   `0x819B3F0`（格子の倍数ですらない）で、MASTER近傍のtransport風候補は偽物だった。
   現在は近傍から相方を推定せず、MASTER多数決が実際に選んだblockだけをデッキとして採用する。
   ※ 途中「25組中23組が0x960」と報告したが**循環論法**。0x960 しか探していないので
   見つかるペアが全部そこにあるのは当然で、規則の証拠になっていなかった。
2. **相方が後から見つかると採番の意味が変わっていた。** `adopt()` は末尾に追加するので
   Deck 1 が「起動時にたまたまMASTERだったデッキ」になり、入れ替え設定が次回逆の意味に
   なっていた。探索直後（10秒以内）に見つかった場合はアドレス順に並べ直す。
3. **全デッキ停止でMASTERが外れると、レイアウトごと捨てて再探索していた（約30秒）。**
   その空白中のロードは帰属先が無く保留され、20秒で期限切れになって消えていた。
   「曲が行方不明」「消えたはずの曲が残る」の主因。MASTER不在は正常状態として扱い、
   デッキ位置は流し続ける。再探索はPID変化かブロックが読めなくなったときだけ。
4. **Historyがロードの結果を上書きしていた。** ロード検知が動いている間、History は
   空のデッキを埋めるか自分が置いた曲を差し替えることしかできない。デッキごとに
   「どの証拠で入ったか」を記録して判定する。ロード検知が無い環境では従来どおり全権。

空のデッキへのロードは位置が**前方**に飛ぶため検出できていなかった点も修正（曲を
持たないデッキに限り前方ジャンプもロードとみなす）。

デッキ番号と実機の対応は 2026-08-31 に実測で一致を確認（左=DECK 1）。ただし1台1回なので
`does_not_provide` の `deck_number` はそのまま。管理画面に入れ替えボタンあり。

**ロード検知は通知だけでは足りない（2026-08-31 実測）**

`ReadDirectoryChangesW` + `FILE_NOTIFY_CHANGE_LAST_ACCESS` は**1時間以内に触った
ファイルの再オープンを通知しない**。NTFS は最終アクセス時刻をメモリ上で更新し、
ディスクへの書き戻しを最大1時間遅延させるため、通知がその書き戻しに追従する。

実測: 同一ファイルを開く → 60ms で通知。**337秒後にもう一度開く → 通知なし。**
そのとき `os.stat` は既に新しい時刻を返していた（`DisableLastAccess = 2` で有効）。

DJセットで再ロードされるのは「さっきかけた曲」なので、**いちばん必要な場面で黙る**。
今夜「曲がログに出てこない」「検知が不安定」と見えていた事象の入力側の原因はこれ。
帰属ロジックではない。

対策: `bridge/access_poll.py` がライブラリ全曲の `st_atime_ns` を1秒間隔で比較する。
`os.stat` はメモリ上の値を読むので取りこぼさない。実測 8713曲で **134ms/パス**
（初回のみ1586ms、ディスクキャッシュが冷えているため）。通知側も残してある —
未アクセスのファイルはこちらの方が速い（60ms）ので、両方動かして provider 側の
重複抑止（`REPEAT_SUPPRESSION_SECONDS`）で吸収する。

## 2026-08-31 未明のセッション（Claude → 次の担当へ）

テスト **269件合格**。配布zipも最新。以下、実測で確定した事実と、**未解決の1件**。

### 実測で確定した事実（推測ではない）

| 事実 | 根拠 |
|---|---|
| デッキブロック間隔に静的規則はない | 小さい間隔で×1 / ×3 / ×5 / ×7を観測したが、同一PIDの実デッキで `0x819B3F0` も実測。近傍探索は禁止 |
| `0x960` が正しく見えたのは**循環論法** | それしか探していないので見つかるペアが全部そこにあるのは当然 |
| `ReadDirectoryChangesW` は1時間以内の再オープンを通知しない | NTFSがアクセス時刻の書き戻しを最大1時間遅延。337秒後の再オープンが未通知、`os.stat` は新しい値を返していた |
| ライブラリ8713曲の `os.stat` 全走査 = **134ms** | ウォームキャッシュ時。初回のみ1586ms |
| 再生中のファイルはアクセス時刻が動き続ける | 立ち上がり（前パス静止→今パス移動）だけをロードとみなす必要がある |
| デッキ番号は実機と一致（左=DECK 1） | 2026-08-31 実測。ただし1台1回のみ。`does_not_provide` の `deck_number` は据え置き |
| 縦フェーダーでもMASTERは追従する | rekordboxが自動でTEMPO MASTERを移すため。チャンネルレベル探索は不要 |
| **rekordboxのブラウザプレビューは `[LOAD]` を発火させる** | ユーザー実機確認済み |

### 未解決：プレビューと本物のロードが区別しきれない

ファイルアクセスだけでは同じに見える。手がかりは「ロードはデッキの再生位置を動かす／プレビューは動かさない」だが、**位置がたまたま動かないロードが存在する**（前の曲の停止位置＝新しい曲のキュー位置など）。

現在の妥協点（`_deck_evidence_available()` で分岐）:

- デッキ連動が動作中（direct_memory接続 + 両デッキ可視）
  - デッキが動かないアクセスは**保留はする**が、`_prepared_track` には入れない
  - MASTER押下でも保留分を拾わない（デッキ自身が動けば拾う）
- デッキ連動なし（Mac / 権限なし / 非対応版）
  - 裏付けが取れないので従来どおり全部信じる

**この妥協は未検証。** 一度「デッキが動かないアクセスは捨てる」まで踏み込んだところ、
本物のロード（`山本美禰子 - 輪廻`, 04:33:11）を落とした。捨てるのは行き過ぎ。

**次の担当への提案**: プレビュー保護が実害（本物のロードの取りこぼし）の方が大きいと
判断したら、`_deck_evidence_available()` を常に `False` にすれば元の挙動に戻る。
ユーザーはプレビューを使う運用なので、まず実機で頻度を測ってから決めること。

### 入れてある計測（次に問題が出たとき使う）

- `MASTER pointer selection changed: 0x... xN/M (deck N)`
  → 2026-08-31 Codex追加。20Hzポーリングの全件は出さず、多数決で選ばれたアドレスが
  変わった瞬間だけ記録する。rekordbox上のMASTER切替時刻と照合し、ポインタ多数決の誤りか、
  block→公開Deck番号／曲名帰属の誤りかを1回の再現で分離する。出力は許可済みの
  アドレスとカウンタのみで、メモリ内容は保持しない。
- **2026-08-31 04:47 実測**: 起動探索は `0x26EA5F42FE0 x8/8 (deck 1)` を選んだが、
  ユーザーが rekordbox のMASTERを Deck 1→2→1 と切り替えても選択変更ログは一度も出ず、
  EngineもDeck 1のままだった。この起動で得た8本はMASTER追従ポインタではなく、Deck 1を
  固定参照するスロットだったと確定。曲名帰属より上流の入力側の問題。
  `observe_startup_master.py` は各パスの参照元アドレスを保存し、1→2→1の3状態すべてで
  共通する（=ターゲットを持ち替えた）スロットと、観測union密度に基づく偶然期待・濃縮比を
  報告するよう補強済み。同一PIDの実測で22外部参照中19本が Deck 1→2→1 に追従した。
- **04:59 実測で追加確定**: 本体は22参照を先頭8件へ切り詰めて追従19本を落としていた。
  全参照を保持するよう修正。また実Deck 2はDeck 1から `0x819B3F0` 離れており、距離フィルタが
  追従19票を捨てていた。起動探索済み候補は距離に関係なく許可するよう修正。さらに近傍の
  transport風偽候補がDeck 2を消費し、実DeckをDeck 3へ押し出したため、相方近傍探索を完全撤去。
- **05:07〜05:08 修正後実機確認済み**: 起動時は実block 1個だけをDeck 1として登録。
  MASTERが反対側へ移ると `19/20` 票で遠方blockを選び、それをDeck 2として追加して
  `[MASTER] None -> 2`。戻すと `21/21` 票で元blockを選び、約2ms後に
  `[MASTER] 2 -> 1`。偽Deck 3は発生せず、再探索もなし。MASTER入力経路は解決。
- **05:11〜05:12 BLITZ PULSE全体の通し確認済み**: Deck 1へ
  `新時あさ美 - SpaceDrive...`、Deck 2へ `ひょん - 新世界のα (male ver)...` をロード。
  FileAccessはそれぞれ正しくDeck 1/2へ帰属。MASTER 1→2でDeck 2曲の
  `master_track_changed` とクロスフェード（15ms）、2→1でDeck 1曲へ復帰（0ms）。
  最終snapshotは `deck_count=2`, `tempo_master_deck=1`, master track=SpaceDrive。
  両曲の動画は未登録かつYouTube API短時間制限のためfallbackだったが、曲名・MASTER・
  映像切替イベントの結線は正常。
- `master pointer slots disagree: 0x... x6 (deck 1), 0x... x2 (deck 2)`
  → rekordboxとBLITZ PULSEでMASTERがずれる件の切り分け用。**この件は未解決**
  （04:09〜04:13、rekordbox側はメリッサがMASTERなのにBLITZ PULSEはdeck 1のまま）
- `MASTER named a new deck block 0x... (deck N ±0x...)` → 実際にMASTERが選んだblockだけを採用
- `[DECKn] playing a track BLITZ PULSE never saw loaded`
- `output client connected: OBS (n now attached)` → OBS到達の可否

**共通**
- テスト: `.\.venv\Scripts\python.exe -m unittest discover -s tests` → **270件合格**。
- direct memory連動中はロード検知を先読みだけにし、映像切替はMASTERイベントだけが行う。
  非対応環境では従来どおりロード検知が映像切替を担当する。
- 検証済みWindowsレイアウトでは、direct memoryの起動探索中もMASTER連動モードとして
  扱う。探索中に届いたロード／Historyで非MASTER映像が表示される経路は閉じた。
- 出力側のYouTube先読みは再生せず `cueVideoById`でキューする。`playVideo`はMASTER切替時だけ。
- 後から現れた2枚目の実デッキが `Deck 3` に誤登録される不具合を修正。MASTERポインタが
  選んだblockをsibling探索より先に採番し、2個目の安定ラベルが偽候補に奪われないようにした。
- direct memoryのポインタが一時無効になったときはMASTER状態もクリアし、再探索後に同じ
  デッキ／同じ曲でも `master_track_changed` を再送する。またMASTERを先に認識し、曲名が後から
  届いた場合もNOW PLAYINGと映像切替を行う。
- 管理画面は、起動探索が終わってproviderが `direct_memory` になった瞬間、「初回認識が
  完了しました」ダイアログを1回だけ表示する。
- 再探索でtransport block全体が置き換わり、新しいMASTERが同じ公開Deckラベルになった場合も
  強制変更として扱う。旧ラベルの曲帰属を破棄し、保留中のロード／History曲名を新MASTERへ帰属させて
  `master_track_changed` を送り直す。
- FileAccessのロード検知で曲名を得たら、Deck帰属がまだ不明でも動画解決と非表示先読みを開始する。
  ロードでは画面を切り替えず、後でDeck帰属とMASTER信号が届いた時は解決済みソースを即時表示する。
- 管理画面の2つの表示枠は、内部Deck 1〜4から個別に選択できる。例えばMASTERが `1 ↔ 3`
  で動くセッションは左=1、右=3とし、選択はブラウザのlocalStorageに保存する。曲名前でも
  MASTERとして検出済みのDeckは「曲名待ち」で表示する。
- 管理／出力HTMLのJavaScript URLにバージョンを付け、`/admin`・`/output`・`/static/*` に
  `Cache-Control: no-store` を付与。新しいHTMLと古いJSが混在してDeck選択が動かない問題を防止。
- 起動時に1Deckしか見つからない場合は45秒後にペア探索を再試行し、既に稼働中のDeck番号は
  挿入でずらさず維持する。
- 起動候補に空の相方Deckが含まれなくても、MASTERポインタのquorumが同じ未知アドレスを選び、
  そのアドレスが既存のtransport規則を満たした時点で再探索せず2枚目として採用する。以前は
  候補集合外という理由で先に捨て、再探索後の1枚を毎回Deck 1と呼び直していた。
- FileAccessがロード曲をDeckへ帰属した後、約6〜16秒遅れて同じ曲がHistoryに現れても、別Deckへ
  再帰属させない。Historyは同一ロードの遅延確認として扱い、先に確定したLOAD帰属を維持する。
- 出力映像はローカル動画の `ended` とYouTube IFrame APIの `ENDED` を明示的に処理し、現在表示中の
  MASTER映像だけを先頭から再生し直す。非MASTERの先読み動画は終端イベントでも再生しない。
- rekordboxのDeck番号は検証済みメモリ規則から得られないため、管理画面に「現在MASTERを
  DECK 1〜4として登録」する明示的な校正ボタンを追加。公開Deck状態・MASTER・曲名をまとめて
  入れ替え、内部block番号を実機Deck番号だと誤表示しない。
- 校正したMASTERが「曲名待ち」で、別の推定Deckだけが曲名を持つ場合は、transport／MASTER番号を
  動かさず曲名と先読み映像だけを校正先へ移す。実機Deck 1がMASTERなのに曲名だけ内部Deck 2へ
  帰属していたケースを回帰テスト化。
- Bridge subprocessはランチャーの親PIDを監視する。Ctrl+C・コンソールを閉じる・親の異常終了の
  どの場合も親終了後に自動終了し、古いBridgeが8766番ポートへ残らない。
  Windows 専用モジュールは import 前に `unittest.SkipTest` を投げるので macOS でも緑。
- 配布 ZIP: `dist/AutoVJ_20260830_rekordbox7.2.18.zip`（143エントリ、Win/Mac 両対応）。
  クリーンルーム検査と macOS スクリプトの改行検査を通過済み。
  `dist/AutoVJ_20260829_*` は旧版。配布しないこと。
- rkbx_link 前提の記述は README / ARCHITECTURE / REPORT / はじめにお読みください /
  THIRD_PARTY_NOTICES から全面撤去済み。`package_dist.ps1` が内容走査で再混入を防ぐ。

## 確立したルール（再起動をまたいで再現済み）

rekordbox を再起動し（PID 38228 → 14552）、別の曲をロードして検証した。

| ルール | 内容 |
|---|---|
| タイトルレコード署名 | `UTF-8` + NUL + **4バイト境界**パディング + `UTF-16LE`。UTF-16 の位置は `align4(len(utf8)+1)`。5タイトルで検証 |
| transport block 探索 | 隣接8バイト対で `frames / sample_rate == seconds`。ただし**再生位置0のblockは探索できない**。起動時の候補完全性は未解決 |
| transport block base | `frames - 0x10` |
| position | block base +0x10 = frames(44100)、+0x18 = seconds(f64)、+0x84 = frames |
| track identity の不変性 | PLAY / STOP / MASTER 切替でタイトルポインタは動かない |
| 実デッキblockの挙動同定 | Deck 1のみ／Deck 2のみ／両停止を各3反復。PID 14552と34332で、当該Deck再生時だけ上昇する2 blockを分離 |

探索チェーンは `scripts/observe_discovery.py` に実装済み（アドレス固定なし、確立済みの3段階）。

## 次にやること

### 1. デッキ帰属を静的に決める手段（最優先・番号割当ては未解決）

transport block は見つけられるが、**どれが Deck 1 でどれが Deck 2 かを起動時に決められない。**
確実なのは実機挙動（当該デッキ再生時のみ値が上昇する）だけで、これは起動時に使えない。

配列方式は撤回済み（`AGENTS.md` 参照）。identity ↔ engine の直接ポインタも存在しないことを
全域走査で確認済み。**この2つの経路は塞がっている。**

第三階層として共有source region仮説を前向き検証したが、**PID 19404で反証された**。

- 全候補のblock base参照をPLAY操作前に全域1パスで列挙する。
- block近傍の局所参照を除き、同一source regionが参照する候補ペアを選ぶ。
- PID 34332では22候補から選んだペアが実デッキと一致した。一様な偶然ペアなら
  `1/C(22,2) = 1/231 = 0.433%`（231倍濃縮）。
- PID 36676では共有source上位が3ペア同率で、実デッキペアを一意に選べなかった。
- PID 19404ではPLAY前に候補36・37を選んだが、挙動では両方とも実デッキではなく**反証**。
  実Deck 2 blockは初期位置0のためPLAY前候補集合そのものに存在しなかった。
- よって共有source regionは研究用ランキング特徴に格下げし、静的選別規則として使用しない。

番号割当てとして「共有region内の低い参照元=Deck 2、高い参照元=Deck 1」をPLAY前に予測したが、
PID 34332で**完全に逆**になり反証された。この順序規則は撤回し、再使用しない。

最優先は、値0を既知値として探しに行かずに**再生位置0のtransport blockを候補化する静的anchor**を
見つけること。候補集合が完全でない限り、どのペア選別規則も起動時には成立しない。

owner近傍はPID 34332の410差分とPID 36676の309差分を交差したが、offset/width/shape/orderまで
一致したのは119件。窓密度からの期待値約71.96に対し**1.65倍**にすぎず、特定fieldは未確定。

### 2. どの transport block が実デッキかの確定 — 完了

`scripts/observe_deck_attribution.py` で両停止7回、Deck 1のみ3回、Deck 2のみ3回を観測した。
各Deckのblockは3/3回で当該Deck時だけ上昇し、停止時・反対Deck時は0/7・0/3だった。
常時上昇するglobal候補と静止候補を差分で除外できた。アドレスは各PID限りなので本番には使わない。

PID 19404ではDeck 1は3/3で確定したが、PLAY前探索時に位置0だったDeck 2は候補外だった。
同一PIDで一度PLAYした後、`scripts/observe_missing_deck2.py` がフィルタ前216件を打切りなしで再探索し、
単独1候補を停止0/4・Deck 2再生3/3で確定した。挙動同定は成立するが、起動時探索は未完成。

### 3. MASTER の同定 — 信号は出た、選択先が未確定

詳細は `REKORDBOX_BRIDGE_REPORT.md` 4.10節。PID 19404で、MASTERボタンのみを操作する8フェーズ
（連続同一フェーズを含む）に対し、**292スロットが完全一致。偶然期待12.51件に対し23.33倍**。
陽性対照成功、打切りなし。初回2候補はフェーダー由来で再現せず、正しく除外された。

幅の重複を整理すると **292件 → 37バイトスパン**（u8証人を持たないスパンは0件）。
そのうち **transport参照ポインタ25本中20本が、参照元アドレスそのもので切り替わっている**
（距離0x0が20スパン／11窓）。指定25スロットへの偶然期待は0.027件なので約740倍。
20本はすべてDeck 2 blockへの参照元で、Deck 1の2本は切り替わらない。

**選択先も確定した（PID 19404）。** 40スロットを事前固定した前向きテストで、
**19スロットが `master_1 → deck1_block` / `master_2 → deck2_block` を選択**した。
陽性対照（`block+0xA0` 自己ポインタ2件）も全8フェーズで通過。
すなわち**MASTERデッキのtransport blockを指すポインタが存在する**。

これは4.6節の異常も説明する。「参照元数が2と23で入れ替わり判別に使えない」現象は
**MASTER状態そのもの**だった。非MASTER側は参照元2件、MASTER側はそこに約20件が加わる。

自己ポインタも全域検証した。`0xA0` は heap全体で923件（自己参照スロット総数720,602件・
1023種のdeltaのうち上位ではない）。位置ルールの候補217件中、自己ポインタを持つ104件は
**すべて `0xA0`**。offsetとしては確定だが、他に819件あるためtransportの十分条件ではない。
**値に依存しない**ので、位置0で停止中のデッキも候補化できる。

### 4. ゼロ遅延の識別 — 6経路すべて閉塞、手掛かり1件

詳細は `REKORDBOX_BRIDGE_REPORT.md` 4.11節。Historyは*再生*を記録するため、ロード起点の
動画トリガには使えない（4:12にロードした曲は4:14時点で未記録）。`rb_local_usn` も
ロードでは更新されない。よって識別もメモリから取る必要があるが、以下すべて陰性だった。

| 経路 | 結果 |
|---|---|
| A. MASTERポインタ保持側 → タイトル | 切り替わる17本は**ポインタではなくスカラー**（領域外/非整列） |
| B. タイトル参照元がMASTERで付け替わるか | 22スロット中0件。完全に静的 |
| C. タイトル同一オブジェクト内のMASTERフラグ | 31,170スロット**全て不変**。当該レコードは静的なライブラリ構造 |
| D. track_id / file_size がMASTERに追従するか | 82スロット全て不変（**MASTERしか変えていないので当然。デッキ帰属の否定にはならない**） |
| E. transport block近傍の曲長・テンポ | 9種の符号化で0件 |
| F. ロードに追従する track_id フィールド | 58スロット中0件 |

**唯一の手掛かり**: 経路Fで `0x27A6CA42C4C`（領域 `0x27A6C800000`）だけが、ロードを境に
title0のidを手放した。57件は完全に不変。この領域はライブラリキャッシュ帯（`0x279C8`–`0x279CC`）
とは別で、元の58件中3件しか含まない。次に試すなら:

1. ロード直後にロード曲のidを再走査し、**ライブラリキャッシュ帯以外**のサイトを特定する
2. そのオブジェクトへの安定した参照元を探す
3. 2回目のロードで、同じ参照元が新しいオブジェクトを指すかを確認する

**曲を名指す情報はすべてライブラリ／DBキャッシュ側、デッキ状態はすべて音声側**という分離が
6経路で一貫している。ここに追加投資するか、識別をACRCloudに寄せるかは製品判断。

### 5. 起動時発見ルール — **成立（PID 11120、アドレス無指定）**

詳細は `REKORDBOX_BRIDGE_REPORT.md` 4.12節。再起動後の新PIDで、**外部からアドレスを
一切渡さずに**MASTERデッキを特定できた。3手順:

1. `A - 0xA0` を保持するスロットでオブジェクトを列挙（値に依存しない）→ 937件
2. `+0x10`/`+0x18` で `frames / rate == seconds` → 候補140件、**うち位置0が36件**
3. 参照元10件以上に絞り、参照元アドレスの**64KiB粒度での散らばり**で順位付け

**参照元「数」は反証された**（無関係オブジェクトが常時62件で首位を占めた）。ただし数の
*変動*は正しい信号で、3パスで変動したのは実デッキ2件のみ（23/2/22 と 2/23/2、完全な逆位相）。
これが正解として機能し、**散らばりでの順位付けは140件中1位を当てた**（13粒度 対 次点8粒度）。

Deck 1 → Deck 2 → Deck 1 の3パスで、毎回ゼロから探索して予測がMASTERに追従した。

### 6. 本番実装 — **稼働（`validated: true`）**

- `bridge/layouts/7.2.18.json` を **`validated: true`** とした。根拠は
  PID 11120 の3パス、**再起動後の PID 42040 での3パス**、および配信値の挙動検証
  （再生 rate 0.994 / 停止 0.000 / MASTER切替でブロック変化・再探索なし）。
  `inspect_compatibility` は `READY` を返す。
- `DirectMemoryProvider` を実装した。`validated: true` でなければ**何もせず接続も名乗らない**
  （従来どおり）。有効時は起動時に1回探索し、以後は**MASTERポインタを1つ読むだけ**で
  現在のMASTER blockを得て、その `+0x18` から位置を読む。再探索は約40秒かかるので毎ポーリングでは行わない。
- 提供するのは**MASTERの再生位置のみ**。デッキ番号もトラック識別も提供しない（4.11節）。
  そのため `HistoryProvider` は direct_memory の接続状態に関わらず**常にポーリングする**よう
  `app.py` を変更した。識別の唯一の供給源だからである。
- テスト120件合格（provider用に6件追加）。

### 7. MASTER即時切り替え — 稼働（2026-08-30）

「マスターになった瞬間に映像を切り替える」を、3層の組み合わせで実現した。

| 層 | 供給元 | ラグ |
|---|---|---|
| 切り替えの瞬間 | メモリのMASTERポインタ | ゼロ |
| どのデッキで曲が始まったか | メモリの位置監視 | ゼロ |
| 曲名 | rekordbox History | 約6秒 |

**時刻で結合する。** メモリには曲名がなく、表示側にはデッキ状態がない（§4.11で6経路とも閉塞）。
そこで「再生開始の時刻」で繋ぐ。Historyは*再生*で記録されるので、直近に動き始めたデッキが
その行の主である。`EventEngine._attribute_history_track` が担当（窓60秒）。
ミックス中は次の曲をbeatmatchしている間に名前が確定するので、MASTERを移す時点では解決済み。

実測ログ: `[ATTRIBUTE] history track -> deck 1` → `master_track_changed` →
`Crossfade Started (master→switch latency: 0ms)`。

#### DB挙動の実測（2026-08-30）

- **ロードではDBに何も書かれない**（65秒待って変化なし、2回確認）
- **再生すると約6秒で `djmdSongHistory` に行が入る**（05:45:02再生 → 05:45:08記録）
- `rb_local_usn` もロードでは動かない。48テーブル全比較で確認
- したがって識別はHistoryで足りる。音声認識より速く、曲名が確定値なので誤認識がない
  （`recognition.enabled: false`、`poll_interval_seconds: 1` に設定済み）

#### 同時に潰したバグ

1. **`direct_memory` 接続で曲名が止まる。** `observe_history_track` が
   `if self.provider != "history": return` で弾いていた。優先順位は「状態の供給元」を
   選ぶためのもので、識別を黙らせる根拠にならない。Historyプロバイダの接続状態で判定するよう修正
2. **起動時に数時間前の曲が流れる。** Historyの最新行は「最後に*再生*した曲」。
   `created_at` が10分以内なら現在曲として配信、それより古ければ黙って基準値にする
3. **`DEGRADED` で音声認識が止まる。** `rekordbox_connected` は `state != DISCONNECTED` なので
   History駆動でも「接続中」だった。`CONNECTED` のときだけ抑制するよう修正
4. **MASTERポインタのquorumが全一致要求。** 走査時点でたまたまアドレスを持っていた一過性の
   参照元が1本混じるだけで25秒の再探索を招いていた。候補集合内の値の多数決に変更

#### デッキ番号について

`deck 1` / `deck 2` は**rekordboxのDeck 1/2とは限らない**。番号を与える構造は見つかっておらず、
それらしき規則は撤回済み（AGENTS.md）。「MASTERが行き来する2ブロック」の安定ラベルであり、
動画切り替えに必要なのはそれだけである。相方の近傍推定は撤回済み。MASTERポインタ多数決が
実際に選んだblockだけをデッキとして採用し、2枚目は最初にMASTERになった瞬間に学習する。

### 次に実行するもの

1. **BLITZ PULSE本体との結線確認。** ブリッジは `master_position` を配信するようになった。
   動画同期側がこれを使えているかを実アプリで確認する（`scripts/run_verify_master.ps1` は
   ブリッジ単体の検証であり、BLITZ PULSE全体の動作確認ではない）。
2. **配布物の再作成。** `scripts/package_dist.ps1`。レイアウトが同梱されることを確認する。
3. **識別のゼロ遅延化**（未解決・§4.11）。6経路すべて閉塞。唯一の手掛かりは
   `0x27A6C800000` 領域。着手するかは製品判断で、現状は History / 音声認識が担当する。
4. Hot Cue / Beat Jump / Loop でMASTER位置が壊れないことの確認（未実施）。

### 4. Hot Cue / Beat Jump / Loop で identity が不変であることの確認（未実施）

### 5. `validated: true` にする

1〜4 を**複数回**再現してから、初めて `bridge/layouts/7.2.18.json` を作成する。
形式は `blitzpulse-rekordbox-layout-v1`（`bridge/compatibility.py` が検証する）。

### 6. `DirectMemoryProvider` への実装

`scripts/observe_discovery.py` がプロトタイプ。起動時／トラック変化時に探索し、
以後は確定したスロットだけをポーリングする設計。
transport 探索は 6.7 秒なので起動時 1 回なら許容範囲だが、**毎ポーリングでの再探索は不可**。

---

## 観測ツール一覧

すべて `bridge/observation.py` の関数。CLI は `scripts/observe_*.py`。
**管理者権限が必要**（`probe_djlink.py` を除く）。

| 関数 / スクリプト | 用途 |
|---|---|
| `survey_regions` | VirtualQueryEx のみでアドレス空間を実測（読み取りゼロ） |
| `find_texts` / `find_title_records` | 複数 needle を1パスで探索。後者は署名判定まで行う |
| `find_pointer_references` | 厳密ターゲットへの整列64bitポインタ参照 |
| `find_pointers_into_range` | 範囲へのポインタ参照（ベース未知のオブジェクト用、numpy 使用） |
| `watch_window` | 最大2 MiB の窓を時系列サンプリングし挙動を分類 |
| `find_monotonic_slots` | ヒープ全域の単調増加スロット検出（バッチ処理でメモリ固定） |
| `find_transport_blocks` | 自己整合性による transport block 探索 |
| `scripts/observe_discovery.py` | 確立済みのtitle / identity / transportだけを繋いだ3段階探索。撤回済みarray stageは削除済み |
| `scripts/observe_deck_watch.py` | 小窓の挙動観測（PLAY / MASTER の切り分け用） |
| `scripts/observe_deck_attribution.py` | 全候補の静的予測をPLAY前に固定し、停止7回・各Deck 3回で照合 |
| `scripts/observe_missing_deck2.py` | フィルタ前の全候補を観測し、位置0で初回探索から欠落したDeck 2を追試 |
| `scripts/observe_owner_fields.py` | 静的候補ペア周辺の全offsetを値非出力で列挙 |
| `watch_state_signatures` | 操作状態に一致して2値を取るスロットを窓内で探索（MASTER同定） |
| `classify_pointer_state_targets` | ポインタスロットが各状態で選ぶ先を既知アドレス名で分類 |
| `find_self_referential_slots` | 自己参照スロットをdelta別に全域集計（値非依存の静的anchor探索） |
| `scripts/observe_master_state.py` | MASTER追従スロットの探索と前向き確認 |
| `scripts/analyze_master_state.py` | 上記結果の幅重複整理と参照元一致判定（**権限不要・オフライン**） |
| `scripts/observe_master_pointer.py` | 切替ポインタが各MASTER状態で何を選ぶかを判定 |
| `scripts/observe_self_pointers.py` | `base+0xA0` 自己ポインタの識別力を全域で検証（操作不要） |
| `scripts/probe_djlink.py` | DJ Link パッシブ受信（権限不要）。§4.8 の再確認用 |
| `scripts/probe_rekordbox_access.py` | READ ONLY アクセス可否の確認 |

観測結果は `logs/observations/` に JSON で出る。

## 実行例

`scripts/observe_discovery.py` を管理者権限で回す `.ps1` を書き、ユーザーに実行してもらう。

```powershell
$env:PYTHONUTF8 = "1"
& .venv\Scripts\python.exe scripts\observe_discovery.py `
    --titles-file <UTF-8のタイトル一覧> --label deck1 --label deck2 `
    --output logs\observations\discovery.json
```

タイトルは rekordbox の画面表示どおり正確に。**一度、末尾の `】` が欠けた不完全な
タイトルで署名検出が0件になり、ルールの failure と誤認しかけた。**
署名が出ないときはまずタイトル文字列を疑うこと。

---

## 2026-09-02 — テスター向けポータブルEXE

Python導入でテスターが躓く問題への対策として、Python 3.11ランタイムと依存物を
PyInstaller onedir形式で同梱するポータブル版を追加した。既存のソース配布用
`scripts/package_dist.ps1` は変更しておらず、従来どおり `.exe` / `.dll` を拒否する。
ポータブル版は別スクリプト `scripts/package_portable.ps1` でのみ生成する。

- エントリポイント: `portable_main.py`
- ビルド定義: `scripts/BLITZ_PULSE.spec`
- ビルド依存: `requirements-build.txt`（PyInstaller 6.22.2）
- 配布説明: `Readme_Portable.txt`（日本語）
- 生成物: `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260902.zip`
- 容量: 44,297,557 bytes（約42.25 MiB）
- SHA-256: `F3452227B998DF9F131FB917E50075C6CAE2F206050BBDD7DA9C9AC1054B5B28`

ポータブル版ではユーザー設定・mapping・cache・logs・videosをEXEの隣へ保存し、
レイアウトとWeb静的ファイルはPyInstallerの内部リソースから読む。通常起動時は自分自身を
管理者権限で再起動し、Bridge子プロセスは同じEXEへ `--bridge` で再入する。

配布監査はPyInstallerの `Analysis-00.toc` で解析入力を検査し、ステージ内の開発用パス、
一番重要な禁止語、第一者・第三者を問わない生の `.py/.pyc/.pyo` を拒否する。
既存クリーンルームゲートは弱めていない。

確認結果:

- frozen自己診断合格（設定、DB読取ヘルパー、両ASGIアプリ、同梱リソース）
- 開発版と衝突しない別ポートで実EXEを起動し、管理画面 HTTP 200 を確認
- Bridge WebSocket接続を確認
- 親EXEを Ctrl+C で終了するとBridge子プロセスと両テストポートが消えることを確認
- 全299テスト合格

未署名EXEなのでSmartScreen等の警告は残る。これは署名証明書なしでは解消できないため、
テスターには配布元とSHA-256を照合してもらう。

## 2026-09-02 — 「Deckを初期認識しています（1/2）」で止まる不具合を修正

ポータブル版の実機ログ（04:15〜04:20）で確定した。推測ではなく、以下の実測行が根拠。

```
04:15:44 master transport discovered: 142 candidates, 22 master pointers
04:15:44 deck numbering: deck 1 = 0x2062FD8E680
04:16:29 only one deck found; looking for the other one again
04:16:58 deck numbering: deck 1 = 0x20600B75890      ← 別blockが再び deck 1
04:17:14 only one deck found; looking for the other one again
04:17:38 deck numbering: deck 1 = 0x20600B75890
04:17:59 only one deck found; looking for the other one again
04:18:24 deck numbering: deck 1 = 0x2062FD8E680      ← 元のblockが再び deck 1
```

**原因1: ペア再探索が既存Deckを保存せず置き換えていた。**
`_discover()` は「探索中にMASTERポインタが選んでいるblock 1個」しか返さない。
ペア再探索の25〜29秒の間にDJがMASTERを反対側へ動かすと、再探索は**相方のblockだけ**を
持って戻り、`self._state` がそれで丸ごと置き換わって、先に獲得済みのDeckが消える。
結果、実在する2つのblock `0x2062FD8E680` と `0x20600B75890` が交互に「deck 1」を
名乗り続け、2つが同時に存在しないので `deck_link` は永久に 1/2 のままだった。

→ 再探索が返さなかった既存Deck blockを引き継ぐ `_carry_over_decks()` /
`_Discovered.keep_blocks()` を追加。引き継ぎ時は**そのアドレスに対して確立済みの
step 2 transport規則（frames / sample_rate == seconds）を必ず再検証**してから採用し、
「以前Deckだったから」だけでは残さない。既存Deckは番号を維持し、再探索が見つけた
blockは `adopt()` と同じく**上に追加**する（間に挿入すると稼働中Deckの曲が動くため）。
PIDが変わっていれば一切引き継がない。

**原因2: 再探索がループを占有し、その間ずっと目隠しだった。**
`_discovered_at` を再探索の**開始時**に更新していたため、45秒周期に対して探索が25〜29秒
かかると、ポーリングできるのは1周期あたり約16〜20秒だけになる。実測でも再探索が
04:16:29 / 04:17:14 / 04:17:59 / 04:18:44 / 04:19:29 と45秒ごとに走り続けていた。
この目隠し中は位置報告もMASTER判定も止まるので、同じ時間帯に届いた
`[LOAD] ... no deck moved for ...` が帰属不能になっていた（04:16:43, 04:17:33, 04:18:47 ほか）。

→ `_discovered_at` を再探索の**終了時**に更新し、相方が見つからない間は待ち時間を
倍々に伸ばす（`PAIR_RETRY_MAX_SECONDS = 300`）。2枚目のDeckを得る本来の速い経路は
MASTERがそこへ乗った瞬間の `adopt()` であり、再探索はその補助でしかない。

**Deck検出・MASTER多数決・transport規則・Deck採番・曲名帰属のロジックは変更していない。**
変えたのは「再探索の結果をどう合成するか」と「再探索をいつ走らせるか」だけ。

- 回帰テスト9件を追加（`PairRetryTests` / `KeepBlocksTests`）。全 **308件合格**。
- ポータブル版を再ビルド。実EXEをテスト用ポート（18765/18766）で起動し、
  管理画面・出力画面・Bridge診断画面すべて HTTP 200、親終了で子Bridgeと両ポートが消滅、
  ZIP内に生の `.py/.pyc/.pyo` は0件（1093エントリ）を確認。
- 新ZIP: `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260902.zip`
  43,200,737 bytes / SHA-256 `FABE9CF268B3B1137E910B6B4FAA3A91333205AA7DE7EABAD46EA4F5C369BB67`
  （前回の44,297,557 bytes版は破棄すること。差分の約1MBは前回ZIPに入っていた
  スモークテストのログ／キャッシュで、今回のステージには残っていない）

**未検証（テスターの実機で確認すること）**: 上記は実ログからの原因特定とユニット検証まで。
rekordbox 7.2.18 + 管理者権限で `2/2` に到達し、Deck 1/2 のロードが正しく帰属することは
まだ実機で確認していない。確認時は `deck numbering:` の行に**2つのblockが同時に**
並ぶことと、`kept deck block 0x...` が出ることを見ること。

**追記（同日 04:39 の実機ログで上記修正の動作を確認）**:
`kept deck block 0x13E17AA7B60, which this pass did not return` →
`deck numbering: deck 1 = 0x13E17AA7B60, deck 2 = 0x13E45EB1B70` → `[MASTER] 1 -> 2`。
2blockが同時に並び、ペア再探索は止まった。

## 2026-09-02 — ロングミックス中にMASTERが往復する不具合を修正

同じ実機ログ（04:40）で確定。両デッキが鳴っている最中に、MASTERが107ms以内に
2→1→2 と往復し、そのたびに `master_track_changed` とクロスフェードが走っていた。

```
04:40:32.361 MASTER pointer selection changed: 0x13E45EB1B70 x1/1 (deck 1)
04:40:32.362 [MASTER] 2 -> 1        → Crossfade Started
04:40:32.468 MASTER pointer selection changed: 0x13E45EB1F30 x19/20 (deck 2)
04:40:32.468 [MASTER] 1 -> 2        → Crossfade Started
04:40:36.966 MASTER pointer selection changed: 0x13E45EB1B70 x1/1 (deck 1)
04:40:37.076 MASTER pointer selection changed: 0x13E45EB1F30 x20/21 (deck 2)
```

**原因: `x1/1` が多数決に勝てていた。** 判定は
`seen.count(busiest) >= min(state.quorum, len(seen))` で、`min()` があるため
**読めたスロットが1本だけになるとレイアウトのquorum 3が1へ縮む**。
MASTERに追従しないデッキ固有の参照元（実測で20対1の「1」の側）は、まさにその
一瞬だけ生き残るスロットなので、追従側20本が瞬間的に読めなくなるたびに
1票の反対者が単独で勝ち、MASTERが反対デッキへ飛んでいた。
ロングミックスは、その瞬間を踏む機会が長く続くだけで、原因はミックス自体ではない。

→ 採用条件を「**quorum以上の票**かつ**読めたスロットの過半数**」に変更。
条件を満たさないサンプルは *inconclusive* とし、**MASTERを動かさず直前のMASTERを
保持したまま**デッキ位置だけ流し続ける（`None` を配信するのも画面が飛ぶので不可）。
本物の切り替えは追従スロットが揃って動くため `19/20` や `20/21` で届き、影響を受けない。
20秒に1回だけ `MASTER pointer sample too weak to move MASTER: n/m slots; holding deck N`
を記録する。

MASTER探索・transport規則・Deck採番・曲名帰属には変更なし。回帰テスト6件追加。

## 2026-09-02 — 新しい版を配布するとマッピングが消える不具合を修正

`package_dist.ps1` と `package_portable.ps1` がどちらも、ステージへ
`mapping.json` と `blacklist.json` の**空テンプレ `{}` を書き込んで同梱**していた。
利用者が今使っているフォルダへ新しいZIPを上書き展開すると、育ててきたマッピングが
その `{}` で置き換わって消える。

→ 両スクリプトから空テンプレの同梱を削除。どちらのファイルも
`server/matching/mapping_store.py` と `server/matching/blacklist.py` が
**存在しなければ空として読み、初回保存時に自分で作る**ので、同梱する必要がない。
あわせて両スクリプトに、`mapping.json` / `blacklist.json` / `config.yaml` / `.env` /
`deck_swap.json` / `*.db` / `*.log` がステージに1つでも残っていたらZIP化を中止する
検査を追加した（ポータブル版はfrozen自己診断が実アプリを走らせるため、その後に
生成物を掃除してから検査する）。

`Readme_Portable.txt` に「今使っているフォルダへ上書き展開してよい」旨の更新手順を追加。
回帰テスト4件追加。**全319件合格。**

再ビルド済み。実EXEをテスト用ポートで起動し、管理画面・Bridge診断ともに HTTP 200、
`mapping.json` が同梱されておらず起動しても作られないことを確認。

## 2026-09-02 — 育てるファイルの保存先を初回起動時に選ばせる

上のパッケージャ修正は「余計なものを同梱しない」という規律頼みなので、保存先そのものを
配布物の外へ出して構造的に守る。両方入れてある。

**2つのルートを分離した（`server/paths.py` 新規）**

| ルート | 中身 | 更新で置き換わるか |
|---|---|---|
| install root | EXE、`_internal`、`config.example.yaml`、Readme | **置き換わる** |
| data root | `config.yaml` / `mapping.json` / `blacklist.json` / `data` / `logs` / `videos` / `assets` / `output` / `.env` | 置き換わらない |

`server/config.py` の `REPO_ROOT` が `resolve_data_root()` を呼ぶだけになり、
`resolve_path()` 経由の全ユーザーパスが自動的に追従する。同梱物側は `INSTALL_ROOT` /
`RESOURCE_ROOT` に分けた（`config.example.yaml` はプログラム側から読む。data rootに
移すと初回の config.yaml 生成ができなくなるため）。

**保存先の決め方（優先順）**

1. 環境変数 `BLITZ_PULSE_DATA_ROOT`（テストと、パッケージャのfrozen自己診断で使用）
2. frozen時のみ、記録済みポインタ `%ProgramData%\BLITZ PULSE\data_root.json`
3. install root（従来どおりEXEの隣）

ポインタを `%APPDATA%` ではなく `%ProgramData%` に置いたのは、ポータブル版が自分を
管理者権限で起動し直すため。標準ユーザーのPCでUACを承認するのが**別の管理者アカウント**
だと、`%APPDATA%` も「ドキュメント」も本人のものではなくなる。ProgramDataは共通。

記録先が消えていたら「記録なし」として扱い、再度たずねる。見えない場所へ勝手に作り直すのは
マッピングを二度失う道なので採らない。

**初回起動時の動作（`portable_main.choose_data_root`）**

- frozen かつ `--bridge` / `--self-test` 以外の経路でだけ、設定をimportする前に実行する。
  Bridge子プロセスは環境変数を継承するので二度たずねない。ソース版では動かない。
- 案内ダイアログ → フォルダ選択（既定 `ドキュメント\BLITZ PULSE`、新規作成可）。
- キャンセルなら install root。どちらの場合もポインタを書くので二度目は聞かない。
- EXEの隣に既存の設定・マッピング・キャッシュ・映像があれば選択先へ**コピー**する。
  移動ではないので失敗しても元の環境は無傷。選択先に既にある物は上書きしない。
- ダイアログを開けない環境（tkinter不可など）は例外を握って install root へ倒す。

**あとから変更**: 管理画面「設定とトラブル対応 → データ保存先」。新フォルダを準備して
コピーし、ポインタを書き換えるところまで行い、**再起動で反映**すると明示する
（起動時に全パスが解決済みなので、稼働中の差し替えはしない）。ソース版ではこの枠を隠す。

- 回帰テスト16件追加（`tests/test_data_root.py`）。**全335件合格。**
- `admin.js` のURLバージョンを `20260902-2` へ更新。バージョン文字列を直値で照合していた
  統合テストは、UI変更のたびに無関係な修正が必要になっていたため正規表現へ変更した。
- 実EXEで確認: ポインタを置いた別フォルダを data root として起動し、管理画面 HTTP 200、
  `/api/data_root` が当該フォルダを返し、`config.yaml` はEXEの隣に作られず、
  ログとマッピングは data root 側にあることを確認。

- 最新ZIP: `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260902.zip`
  43,213,175 bytes / 1091エントリ / 生の `.py` 0件 / ユーザーデータ0件
  SHA-256 `DDC589B28D9FABA24524FF774B594389E9283626C0E5BEA42E558AB131EAFA67`

**未検証**: 初回起動のフォルダ選択ダイアログ自体は自動テストできないため、実機で
「ダイアログが出る → 選ぶ → そこにファイルができる → 2回目は聞かれない」を確認すること。

## 2026-09-02 — YouTube手動検索をAPIキー不要にし、上位10件からワンクリック登録

Data API v3 は利用者がキーを作る必要があり、日次quotaがあり、セットの最中に429を返す
（＝いちばん検索したい場面で使えない）。手動検索の経路を**公開の検索結果ページ読み取り**に
切り替えた。自動検索（`auto_search_enabled`、resolverの経路）は従来どおりで、変更していない。

**`server/matching/youtube_scrape.py`（新規）**

- `https://www.youtube.com/results?search_query=...&sp=EgIQAQ%3D%3D`（sp = 動画のみフィルタ）を
  取得し、ページ内の `ytInitialData` JSON から `videoRenderer` を拾う。
- JSONの形はYouTube側のものなので**防御的に走査**する。結果リストへのパスは版によって
  移動する（sectionList / richGrid / shelf挿入）ため、パス指定ではなく**キー名で再帰収集**する。
  ブラウザのUAとconsentクッキーが無いとデータブロックごと返ってこない／同意画面へ飛ばされる。
- **「読めなかった」と「見つからなかった」を区別する**。前者は `ScrapeUnavailable`、後者は空リスト。
  同じ扱いにすると、ページ形式が変わったことに誰も気づけない。
- `check_embeddable()` は oEmbed（キー不要）で埋め込み可否を並列確認する。401/403 が
  「埋め込み無効」。判定できないものは再生可として扱う。動くものを隠す方が害が大きい。

**`youtube_search.manual_search()`（新規）**

- **並べ替えをしない。** DJは番号の付いた一覧から選ぶので、こちらで並べ替えると画面の
  「3番目」がYouTubeの「3番目」と別物になる。`score` は公式らしさのヒントとして計算するが
  順序には使わない。
- 自動検索の段階的クエリ（`official` などを付け足すもの）は**使わない**。あれは無人の推測を
  成立させるための仕組みで、人が読む場面では探していたものを下に押しやるだけ。
- blacklistは従来どおり適用する。

**管理画面**

- マッピング欄に**自由入力の検索語**を追加。空ならアーティストと曲名で検索する。
  「supercell 君の知らない物語」では埋もれる公式ノンクレジットEDが「化物語 ノンクレジット ED」で1位に出る、
  という実測ケースがそのまま動機。
- 結果はサムネイル付きの一覧（順位・時間・再生数・ライブ配信/埋め込み不可バッジ・
  「YouTubeで見る」リンク）にし、「これで登録」のワンクリックで確定する。
  管理画面はローカル配信なのでCSP制約がなく、`i.ytimg.com` のサムネイルをそのまま出せる。
- 自由入力だけで検索した場合は登録キーがないので、ボタンを無効化して理由を出す。
- Deck／待機曲から検索フォームへ送るとき、前回の自由入力が残っていると**そちらが優先されて
  別の曲を検索してしまう**ため `fillPremap` で消す。

**設定**: `youtube.search_backend`（`scrape` 既定 / `api`）と `youtube.manual_results`（既定10）。
`api` を選んだときだけ APIキーが要る。

- 回帰テスト19件追加（`tests/test_youtube_scrape.py`）。**全354件合格。**
- 実測確認: ソース版とfrozen EXEの両方で `/api/mapping/search` が10件返すこと、
  自由入力クエリが効くこと、時間・埋め込み可否が付くことを確認。
- `admin.js` のURLバージョンを `20260902-3` へ。

**注意**: 検索結果ページの構造はYouTube側の都合で変わりうる。変わったときは
`ScrapeUnavailable` が上がり、管理画面に「ページの形式が変わった可能性があります」と出る。
その場合は `_parse` の走査対象キー（`videoRenderer` など）を実ページで確認すること。
`search_backend: api` に戻せば従来の経路で凌げる。

### 応答の形を変えて、開きっぱなしの管理画面を壊した（同日中に修正）

実機で「検索を押しても候補が見つかりませんでした」と報告された。切り分けの結果:

- スクレイパー単体: 4クエリすべて10件（`【化物語ED】` 入りでも問題なし）
- 稼働中サーバーへ直接POST: **10件返っていた**。`/admin` も `admin.js?v=20260902-3` を配信
- つまりサーバーは正常で、**ブラウザ側が古いJSのまま**だった

原因は私が応答をJSON配列から `{query, backend, items}` オブジェクトへ変えたこと。
更新前に読み込まれたままのスクリプトは `items` を知らず、`.length` が `undefined` になり、
**10件返っている検索を「候補が見つかりませんでした」と表示**していた。

管理画面はサブモニタに開きっぱなしで再起動をまたぐ運用なので、これは表示上の問題ではない。
配列に戻し、新しい項目（`thumbnail` / `duration` / `views` / `live`）は**要素側**に置いた。
古いスクリプトはそれらを単に無視する。「何を検索したか」はJSが送信内容から同じ規則で
組み立てるので、応答に持たせる必要はない。契約を固定する回帰テストを2件追加。

**教訓**: この管理画面では、既存エンドポイントの**トップレベルの形**を変えてはいけない。
JSのURLバージョンと `no-store` は次回の読み込みを新しくするだけで、**すでに開いている
タブには効かない**。追加は要素の中へ。

- `admin.js` のURLバージョンは `20260902-4`。全 **356件合格**。

## 2026-09-02 — 登録してもOBSが真っ暗のまま（リロードで直る）を修正

「rekordboxに曲を入れる → 管理画面で検索 → 映像を割り当てて登録 → **OBSが真っ暗**。
ブラウザソースをリロードすると出る」。**独立した2つの不具合**が重なっていた。片方だけでも再現する。

### 原因1（ブラウザ側）: 同じキーの層は差し替えられなかった

`output.js` は層をトラックキーで管理する。すでに画面に出ている曲へマッピングを登録すると、
**同じキーのまま中身の映像だけが変わった** `preload` と `switch` が届く。ところが:

- `prepare()` は `if (prepared.has(key)) return prepared.get(key);` で**古い層をそのまま返す**
- `activate()` は `if (key === activeKey) return;` で**何もせず戻る**

結果、画面は古い映像のまま。そして古い映像が **fallback だった場合、「変わらない」＝真っ暗**に見える。
リロードで直るのは、読み込み時に現在ソースから作り直すため。

→ 層に `srcId`（kind + video_id + play_url）を持たせた。`prepare()` は srcId が違えば作り直す。
`activate()` は「同じ映像なら従来どおり即return、違う映像なら差し替える」。
**表示中の層は壊さず `retireActive()` で私的キーへ退避**してから新しい層を作り、クロスフェードで
入れ替えて古い方を捨てる。先に壊すと、作り直しの間（YouTube埋め込みなら数秒）画面が黒くなる。

### 原因2（サーバー側）: MASTERデッキ以外は画面が切り替わらなかった

`api_add_mapping` は `deck_manager.reresolve_key()` しか呼んでいなかった。これは
**MASTERデッキのときだけ**画面を切り替える。曲名がHistory由来のときは画面に出ている曲が
どのMASTERデッキにも属さないので、登録しても表示は何も変わらなかった。

実ログ 05:45:40 がまさにこれ:
```
mapping.json updated (5 entries)
Deck2 Resolve Started
Manual Mapping: HIT (local)
Deck2 Video Ready in 16ms: [local] ロザリオとバンパイア CAPU2 ノンテロップOP.mp4
```
**`Crossfade Started` が無い。**

→ `reresolve_key()` は `(found, switching)` を返すようにした。`switching` が False で、
かつ登録した曲が `state.current_track`（＝画面に出ている曲）なら、通常の解決チェーンを通して
`apply_source(..., "Manual mapping")` で即座に表示を差し替える。マッピングが先に当たるので
検索は発生しない。マッピング削除も同じ経路を通す。

`state.current_track` は「画面に出ている曲」しか入らない（`main.py:on_track_change` と
deck_manager の Master Changed の2箇所のみ）ので、非MASTERの待機曲を誤って表示することはない。
MASTERデッキのときは `switching=True` なのでこちらは動かず、二重切り替えにもならない。

- 回帰テスト11件追加（`tests/test_mapping_takes_effect.py`）。**全367件合格。**
- 実測確認: 曲を確定させてからマッピングを登録し、応答が `applied: true`、ログに
  `Player B Loading (Manual mapping): ...` → `Crossfade -> B` が即座に出ることを確認。
- `output.js` のURLバージョンを `20260902-1` へ（**開いたままのブラウザソースには効かないので、
  テスターには一度リロードしてもらうこと**。以後は不要）。

- 最新ZIP: `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260902.zip`
  43,224,502 bytes / 1091エントリ / 生の `.py` 0件 / ユーザーデータ0件
  SHA-256 `54E47F1DB0E40B117F665778619A8D836BF8D13CE6949A418DEF5C76343B0775`

**未検証**: ブラウザ側の差し替えは実ブラウザで動作確認できていない（Chrome拡張が未接続）。
コードとテストは入れてあるが、実機で「登録した瞬間に映像が変わる」ことを確認すること。

### テストが実機の設定を書き換えていた（同日中に修正）

`tests/test_data_root.py` の一部が `prepare_data_root()` を **`%ProgramData%` を差し替えずに**
呼んでいた。`prepare_data_root()` は選んだフォルダをポインタに記録するのが仕事なので、
テストを流すたびに**実機のポインタが一時フォルダを指すよう書き換わっていた**。実際に
`C:\ProgramData\BLITZ PULSE\data_root.json` が `…\Temp\tmp2vqbnvvv\chosen`（削除済み）を
指した状態になっていたのを発見し、`%USERPROFILE%\Documents\BLITZ` へ戻した。
データ自体は無事（ポインタ先が存在しなければ再度たずねる実装なので、起動不能にはならない）。

→ `IsolatedProgramData` 基底クラスを追加し、ポインタを書きうるテストクラスはすべてこれを
継承して `%ProgramData%` と `%ALLUSERSPROFILE%` を一時フォルダへ向ける。各クラスで隔離が
効いていることを確認するテストも入れた。**マシン共通の場所へ書く機能のテストは、必ず
書き込み先を差し替えてから呼ぶこと。** 全 **371件合格**（本番コードの変更なし）。

## 2026-09-02 — 曲の途中で映像を割り当てるとfallbackのまま（続き）

前項の修正後も再現。実測で**サーバー側は正常**と確認した（06:06:42、稼働中の実サーバーへ直接確認）:

```
mapping.json updated (6 entries)
Deck1 Resolve Started / Manual Mapping: HIT (youtube)
Deck1 Video Ready in 0ms: [youtube] Suzuki Konomi - アルカテイル...
Deck1 became master while resolving — switching now
Crossfade Started (deferred switch — video became ready)
```
稼働中サーバーが配信している `output.js` にも `sourceId` / `retireActive` が入っていた
（＝新しいビルドが動いていた）。つまり残っていたのは**ブラウザ側**。

### 原因: 切り替え先の層が、待っている間に追い出されていた

`prepare()` の枝刈りは「activeでない層が2つ以上あれば古い方を捨てる」。ところが
`activate()` は YouTube 層の cue 完了を1〜2秒待つ。**その待ち時間に届いた preload が
枝刈りを走らせ、いま切り替えようとしている層を捨てていた。** その後
`if (!prepared.has(key)) return;` で黙って戻るので、画面は元の映像（＝fallback）のまま。

FileAccessのロード通知は再生中の曲に対して繰り返し発火する（ログの
`Unassigned Track Video Ready: [fallback] fallback` の連発がそれ）ので、preloadは
まとまって届く。理論上の競合ではなく、**曲の途中ほど起きやすい**。

→ 切り替え中のキーを `activating` に登録し、**枝刈りの対象から外す**。
それでも失われた場合は黙って戻らず**一度だけ作り直す**。

### 併せて: OBSのブラウザソースには開けるコンソールが無い

`Crossfade Started` の先で何が起きたかがログから完全に見えないのが、この件の切り分けを
遅らせた主因。出力ページがWebSocketで `video:<text>` を送り返し、サーバーが
`[OBS] switched to youtube "..." in 210ms` のように記録するようにした。
「切り替えた」「同じ映像なので何もしなかった」「層が消えたので作り直した」「諦めた」を区別できる。

### fallback映像の置き場所が分からない問題（同時に報告）

`fallback.video: ./assets/fallback.mp4` はデータ保存先からの相対パス。ところが
**選んだ保存先に `assets` フォルダが作られていなかった**（実機の
`%USERPROFILE%\Documents\BLITZ` にも無かった）。置き場所が存在せず、UIにも表示が無く、
ファイルが無いfallbackは画面上ただの黒なので「切り替え失敗」と見分けが付かない。

→ `prepare_data_root()` と、起動時の `ensure_data_folders()` で
`assets / videos / data / logs / output` を必ず作る。
管理画面「データ保存先」にfallback映像の**絶対パスと有無**を表示するようにした
（`/api/data_root` が `fallback_video` / `fallback_exists` / `videos_dir` を返す）。
実機の `Documents\BLITZ\assets` は手動で作成済み。

- 回帰テスト5件追加。**全376件合格。**
- `admin.js` は `20260902-5`、`output.js` は `20260902-2`。
- 最新ZIP: `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260902.zip`
  43,225,631 bytes
  SHA-256 `D971EDB952D6EFE7399A3874BC1DF676E4526CA16BA72EB490F0AB6EF20A7657`

**未検証**: ブラウザ側の競合修正は実ブラウザで確認できていない（Chrome拡張が未接続）。
ただし今回から出力ページが結果をログへ返すので、**次の再現ではログだけで判定できる**。
`[OBS] switched to ...` が出れば成功、`gave up switching to ...` が出れば別の原因。

## 2026-09-02 — 長時間プレイで、ロードしていない曲の映像が出る

導入した出力ページのログ返しが**その日のうちに役に立った**。約1時間のセットのログで確定。

```
07:09:41.398  [MASTER] 1 -> 2
07:09:41.401  Master Changed: 藍月なくる - クオリアの輪郭
07:09:41.403  [Chrome] switched to local "…クオリアの輪郭.mp4"
07:09:46.401  Track Confirmed: fripSide - Hesitation Snow      ← History、約20秒遅れ
07:09:46.404  Player B Loading (auto): fripSide - Hesitation Snow
07:09:46.886  [Chrome] switched to youtube "…Hesitation Snow"  ← 前の曲が画面に戻る
```

### 原因: DetectionManager だけがdeck link連動の対象外だった

Historyは「**再生**を約6秒遅れで記録」し、そこに `confirmation_seconds` が乗る。deck link連動中は、
その名前が**すでにミックスし終えた曲**を指していることが頻繁にある。

`main.py` の Bridge イベント経路は最初から `deck_link_is_driving()` で守られていた。しかし
`DetectionManager` は `on_track_change` を**直接**呼ぶ配線だったため、この経路だけ素通りしていた。
結果、**いちばん遅くていちばん当てにならない情報源だけが、MASTERを無視して映像を差し替えていた。**

このセッションでの内訳（実測）:

| 映像切替の出所 | 回数 |
|---|---|
| MASTER切替 | 75 |
| 遅延切替（映像準備完了） | 31 |
| **DetectionManager（auto）** | **61** |

全切替の3分の1以上が、MASTERを無視した遅い経路から来ていた。

→ `on_detected_track()` を挟み、deck link連動中は `deck_manager.on_identity_track()`
（**先読みのみ。switchは出さない**）へ回して映像は動かさない。deck link非対応環境
（macOS・権限なし・未検証バージョン）では従来どおり `on_track_change` が映像を駆動する。
管理画面の「曲の誤検出を修正」は人が明示的に決める操作なので、従来どおり `on_track_change` を直に呼ぶ。

deck link連動中、Historyが名指す曲はたいていすでにDeckに載っているので
`on_identity_track` は即座に何もせず返る（`if any(deck.key == key ...): return`）。

- 回帰テスト5件追加（`tests/test_late_identity_never_switches.py`）。**全381件合格。**
- 最新ZIP: `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260902.zip`
  43,226,591 bytes
  SHA-256 `C9D6A856D4457DADFD679413BFD9C74F42EEE5648FBB15C6A6427A405110A32E`

### ついでに確認できたこと

- 出力ページのログ返しは機能している（`switched to ...` / `already showing ...` が出ている）。
  `gave up switching` は1件も出ていない。
- `MASTER pointer selection changed: none (0 valid slots)` → 100ms後に復帰、という瞬断が
  1回あった（07:15:13）。`[MASTER] 1 -> None -> 1` になるが、出力ページは
  `already showing …; nothing to switch` を返しており**画面は動いていない**。
  実害が観測されていないので、MASTER判定側は触っていない。


## 2026-09-02 — セット最初のロードで曲名が取得できない

> 「最初のロードの時が曲名取得不安定になる。Deckの認識は終わっているが曲名が取得できない」

### ログが言っていること

```
20:05:53.048  BLITZ PULSE server ready
20:06:32.550  deck numbering: deck 1 = 0x14BF011EA20
20:07:12.846  deck numbering: deck 1 = 0x14BF011EA20, deck 2 = 0x14BF011F380
20:07:51.335  [LOAD] mizna - LAMU…
20:07:51.335  [ATTRIBUTE] no deck moved for mizna - LAMU…
20:07:58.696  [DECK1] playing a track BLITZ PULSE never saw loaded
20:08:05.023  [LOAD] mizna - LAMU…          ← DJ が同じ曲をもう一度ロードした
20:08:05.027  [ATTRIBUTE] load -> deck 2    ← それで初めて成功
```

同じ日のログ全体の内訳:

| ロードの帰結 | 回数 |
|---|---|
| `[ATTRIBUTE] load -> deck N`（成功） | 73 |
| **`no deck moved`（どのDeckにも紐づかず消滅）** | **51** |
| `prepared track -> deck N`（MASTERが拾った） | 4 |

失敗はどれもサーバ起動直後に集中している。19:56:49起動→19:58:09で失敗、
20:05:53起動→20:07:51で失敗。一方 19:53:15起動→19:53:23のロードは成功しているが、
これは discovery 前で direct_memory が未接続だったため別経路（prepared track）に乗ったもの。

### 原因

ロードは「その瞬間に position が動いた Deck」に紐づける。
**入ってくる曲の cue 位置にちょうど止まっている Deck は動かない。**
セット開始時は両Deckとも 0.0 で止まっているのが普通なので、これが
「最初のロードだけ」不安定に見える理由。中盤は前の曲を抜いた位置で止まっているので
必ず飛びが出る。

さらに悪いことに、名前は捨てられていた:

- `_hold_identity` は direct_memory 接続中、`_prepared_track` に入れない
  （ブラウザ試聴も「どのDeckも動かないロード」に見えるため。これは正しい判断）。
- `_claim_pending_identity` の有効期限は `LOAD_ATTRIBUTION_SECONDS = 2.0` 秒。
  再生ボタンで拾い直す経路は**存在していた**が、ロード→ビートマッチ→投入は数十秒〜数分
  かかるので、実際の現場では必ず期限切れになっていた。

結果、DJに残る手段は「もう一度ロードして飛びを作る」しかなかった。

### 修正

**1. 名前を捨てず、見せる。**
`_prepared_claimable` を追加。direct_memory 接続中に紐づかなかったロードも
`_prepared_track` に入れるが `claimable=False` を立て、**MASTERが勝手に拾うことはしない**
（ブラウザ試聴を勝手に載せない従来の保護はそのまま）。管理画面の「Deck判定待ち」枠に出る。

**2. ワンクリックで置けるようにする。**
`EventEngine.place_waiting_track(deck)` / `POST /api/decks/place_waiting/{deck}`
（server側は既存の `/api/decks/clear` と同じ形で中継）。
管理画面に「Deck 1にいる」「Deck 2にいる」ボタン。曲のロード再実行が不要になる。
映像はすでに `Unassigned Track Preload` で準備済みなので、押した瞬間に効く。

**3. 再生ボタンでの拾い直しに現実的な期限を与える。**
`_claim_pending_identity` に `window` 引数を追加。再生開始の呼び出し箇所でのみ、
**「見えているDeckのうち名前が無いのが1台だけ」** なら `PREPARED_TRACK_SECONDS`（300秒）に延ばす。
position reset 経路は 2.0 秒のまま（あちらは「その」ロードとの対応付けが本体なので延ばすと危険）。

「1台だけ」の条件は飾りではない。20:07:58 がまさに反例で、ロードはDeck 2だったのに
7秒後に再生されたのはDeck 1（起動前からの曲を持っていて、同じく名前が無い）だった。
無条件に延ばしていたら LAMU がDeck 1に載り、間違った映像が出ていた。
`_only_nameless_visible_deck()` はこの状況では None を返して拒否する。

**4. 失敗時のログに根拠を出す。**
`_deck_evidence()` を追加。`no deck moved` の行に各Deckの
`pos= / moving|still / named|unnamed / reset= / start=` を付ける。
これまでは「動かなかった」としか残らず、**「Deckをサンプリングできていなかった」のか
「していて実際に動かなかった」のか**が事後に区別できなかった。次回はログ自身が答える。

- 回帰テスト11件追加（`tests/test_first_load_identity.py`）。**全392件合格。**
- `admin.js` は `?v=20260902-6` に更新。


## 2026-09-02 — 起動時にページを自動で開く / MASTERの瞬断を止める

### 1. exe起動でページを自動で開く

`server/open_pages.py`。`server.open_browser`（既定 true）で管理画面と
Bridge診断画面を開く。

**ポートが応答してから開く。** タイマーで開くと「接続できません」に着地する。
Bridgeは別プロセスで、こちらより少し遅れてbindするため。
各ページに個別の待ち時間を持たせている（20秒）。共有にすると、bindしないBridgeが
管理画面の分まで待ち時間を食いつぶす。

**`explorer.exe <url>` 経由で開く。** BLITZ PULSE はメモリ読み取りのため昇格して
動いている。ここから直接ブラウザを起動すると**管理者権限のChromeが別プロファイルで
もう1つ立ち上がる**（そもそも起動を拒否する環境も多い）。explorer.exe は
ログインユーザーとして動いているので、DJ本人のブラウザが本人の権限で開く。
失敗時は `webbrowser.open` にフォールバックし、それも失敗しても落ちない。

`build_app` ではなく `main()` に置いている。`build_app` はパッケージングの
self-test からも呼ばれるので、そこに置くとビルドのたびにタブが2枚開く。

### 2. MASTERの瞬断（実測28回）

`EMPTY_SLOTS_HOLD_SECONDS = 1.0` を追加。

ポインタスロットが**全部読めない**とき、従来は即座に MASTER = None を publish して
いた。1日のログで28回発生し、**28回とも復帰している**:

| 復帰までの時間 | 回数 |
|---|---|
| 250ms以内 | 26 |
| 383ms | 1 |
| 8.9秒 / 17.2秒 | 2 |

短いものはトラックのロード中にスロットが書き換わっている瞬間で、
長い2回が本物（両デッキ停止）。1回のpollではこの2つを区別できない。

各瞬断は `[MASTER] x -> None` → `None -> x` を出し、`master_track_changed` を
2回余計に発行し、さらに **master deck の保護が外れる窓**（`_claim_pending_identity`
が「MASTERデッキが曲を持っているなら奪わせない」判定に `tempo_master_deck` を使う）
を作っていた。

→ 「何も読めない」は**エビデンスが無い**のであって「MASTERが無い」証拠ではない。
1秒持続して初めて None を publish する。前回入れた `inconclusive`（票が足りない場合）
と同じ扱いに寄せた。両デッキ停止は実在する状態なので報告自体は残す。

- 回帰テスト15件追加（`tests/test_open_pages.py` 9件、
  `EmptySlotSampleTests` 6件）。**全407件合格。**

### 調べたが直していないこと

ログの `Rekordbox Bridge unavailable (no close frame received or sent)` 6件は
**すべて直後に `Rekordbox Bridge ready` が続いている**。つまりユーザーによる
BLITZ PULSE の再起動であって、接続の不安定ではない。
自然発生の切断は `keepalive ping timeout` 1件のみで、**1秒後に自動再接続**している。
再接続まわりは触っていない。

- 最新ZIP: `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260902.zip`
  42,445,156 bytes
  SHA-256 `2B974038C3D12568A6560182B6BC6E4FE731C2CE2FAD1D94DFE70494CA0E7A3D`


## 2026-09-02 — 動画トラックがDeckに紐づかない（「fallback」という曲）

> 「再生中では拾えてるんだけどDeckのとこで拾えてない」

最初「アーティスト名がない曲だから」という筋で調べたが、**それは原因ではなかった**。

### 切り分け

ライブラリを直接数えた:

| | 件数 |
|---|---|
| 全曲 | 8,715 |
| ArtistID が NULL | 61 |
| Title が NULL/空 | 0 |
| `file_access` の索引に載る曲 | **8,715（全曲）** |

索引SQLは `LEFT JOIN djmdArtist` なのでアーティストNULLでも行は残る。除外条件は
`if not title: continue` だけで、該当0件。よってアーティスト無しでも `[LOAD]` は出る。
表示側 `admin.js:694` も `d.artist || d.title` なので消えない。

**ログの読み違いをしていた。** `Unknown Artist - fallback` を「代替映像の行」だと
思って除外していたが、実在の曲だった:

```
id=212768985 title='fallback' artist=None
FolderPath='E:/AutoVJ/assets/fallback.mp4'
```

DJが代替映像そのものをrekordboxライブラリに入れていた。

### 原因

`file_access.py` の `_on_access` 冒頭:

```python
AUDIO_SUFFIXES = {".mp3", ".m4a", ".wav", ".aiff", ".aif", ".flac", ".ogg"}
if path.suffix.lower() not in AUDIO_SUFFIXES:
    return
```

**`.mp4` が無いので門前払い。** rekordboxは動画トラックを再生できるので、
fallback.mp4 に限らず**動画トラック全般がロード検出されない**。

- `file_access` → 弾く → `[LOAD]` 無し → Deck紐づけ無し → **Deckカード空**
- `history` → 拡張子を見ない → 拾う → **再生中には出る**

これが「再生中には出るがDeckに出ない」の正体。`AccessTimePoller` は索引の全パスを
atimeで監視しており roots に依存しないので、`E:\AutoVJ\assets` が監視rootに
入っていないことは関係なかった（`_on_access` が唯一の関門だった）。

### 修正

**許可リストをやめて除外リストにした。** `NON_TRACK_SUFFIXES`（.db / .jpg / .xml など）。

「何がトラックか」をこちら側で列挙することはできない。それを知っているのは
ライブラリ索引だけで、索引は既に関門として機能している（索引に無いパスは2行下で弾かれる）。
許可リストは**実在のトラックを落とすことしかできなかった**。

macOS側の `.jpg` 除外テストは実在の理由（`OpenFileWatcher` が
rekordboxの開いているファイルを全部報告する）で書かれていたので、
除外リストとして意図を保存した上で残した。

- 回帰テスト追加（動画5形式 / 未知の音声4形式 / アートワーク・DB除外 / 索引外は無視）。
  **全410件合格。**

### DJに伝えるべき副作用

代替映像をrekordboxライブラリに入れたままだと、**BLITZ PULSE自身が
`assets/fallback.mp4` を再生したときにatimeが動き、ロードとして報告されうる**
（`_moving` の立ち上がりエッジのみなので連続再生中は出ないが、停止→再開で出る）。
ライブラリから外すのが安全。

- 最新ZIP: `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260902.zip`
  42,445,967 bytes
  SHA-256 `1CC540A0C377CD51E56A54B89C9B76E270288A36E1CC38E3C0385B860DB1F186`


## 2026-09-02 — 同じ動画が頭出しされる / 再生ボタンが見える / 映像ミックス

### 1. 一度再生された動画が数秒後に頭出しされる

> 「HISTORYに入った瞬間に巻き戻されてる」— DJの見立てが正しかった。

出力ページのログ返しで確定。**同一動画への二重switchが41件、間隔の中央値18秒**。
これはrekordboxが再生開始からHistoryに書くまで(約6秒)＋確定待ちの合計。

```
22:25:01.779  Master Changed: fripSide - only my railgun
22:25:01.782  [OBS] switched to youtube "…" in   0ms   ← 正しい切替（準備済み=0ms）
22:25:15.882  Track Confirmed: fripSide - only my railgun
22:25:15.885  Player B Loading (auto): fripSide - only my railgun
22:25:16.319  [OBS] switched to youtube "…" in 433ms   ← 再構築＝頭出し
```

**1回目0ms / 2回目433msが決定的**。2回目はYouTubeプレイヤーを作り直しており、
新しいプレイヤーは0秒から始まる。

原因はWebSocketの両側に1つずつ。

**サーバ側**: `on_detected_track` の判定が `master_control_expected` のみだった。
これはbridge snapshotのcompatibilityフラグ由来で、**MASTERが正常動作中にFalse**に
なっていた（22:25:15が実例）。Bridge自身のイベントを守る `deck_link_is_driving` は
`provider == "direct_memory"` も見ている。同じ判定に揃えた。

**クライアント側**: 照合が「届いたキー」基準だった。

| 経路 | キー |
|---|---|
| Deck/MASTER | `artist｜title` |
| `apply_source` | **キーを送らない** → `keyOf` が `video_id` にフォールバック |

同じ動画に2つの名前があるため `already showing` が一度も一致せず毎回再構築。
→ **画面に出ている層(`activeKey`)のsrcIdと比較**し、一致すれば新しいキーを引き継いで
再生を続ける。1曲に複数トラックが同じ動画を割り当てている場合にも単独で再現する不具合。

### 2. 切替時にYouTubeの再生ボタンが見える

CUED状態のプレイヤーはポスターフレーム＋大きな再生ボタンを描く。
**`controls: 0` では消えない**（あれはコントロールバーの話で、オーバーレイは別）。
層をフェードインさせてから `playVideo()` していたので、再生開始までの間それが見えていた。

→ `untilPlaying(entry)` を追加。**PLAYING状態になってからopacityを上げる**。
層は既にcue+バッファ済みなので通常は数十ms。上限 `PLAY_START_TIMEOUT_MS = 1200`
（壊れた埋め込みで前の曲が残り続けるよりは、再生ボタンが出るほうがまし）。
ローカル動画は自前のコントロールを描かないので待たない。

待っている間 `activating` からキーを外さないよう `finally` の範囲を広げた。
外すと、この待ち時間中に届いたpreloadが**これから映す層を破棄**しうる
（`activating` セットを入れた時と同じレース）。

### 3. 映像もミックスできるように

機能自体は既にあった（管理画面のcrossfadeスライダー、`/api/crossfade` は即時反映＋永続化）。
足りなかったのは**上限が4000msで、実際のつなぎより短かった**こと。→ 10000msに引き上げ。

**DJの申告**「MASTERは基本縦フェーダーで切り替えてるからMASTERボタンを押すのは煩わしい」
を受けて実測（72ブレンド）:

| | 中央値 |
|---|---|
| 入りデッキPLAY → MASTER移行 | **3.5秒** |
| MASTER → 前デッキSTOP | 28.1秒 |

**MASTERは縦フェーダーで自動的に、つなぎの入り口で移っている。**
よってMASTERボタンを押す必要はなく、ディゾルブ長をつなぎに合わせるだけでよい。
最初に書いた「つなぎ始めにMASTERを押すと揃う」という案内は誤りだったので撤回・修正した。

**できないこと**: 実際のクロスフェーダーに追従させること。内部ミックスのHIDコントローラから
チャンネルフェーダー状態を読む無償の確実な手段が無い（ARCHITECTURE.md 1.1）。
デッキのPLAYは代用にならない — ヘッドホンでビートマッチしている間も位置は進むため
（実測でlead=127秒の例あり）。MASTERはDJが意図的に起こす事象なので、ここに固定する。

- `output.js` → `?v=20260902-4`、`admin.js` → `?v=20260902-7`。
- 回帰テスト26件追加（`test_no_restart_of_the_same_video.py` 11件、
  `test_no_play_button_on_switch.py` 8件、`test_video_mix_length.py` 7件）。**全436件合格。**
- 最新ZIP: 42,448,390 bytes
  SHA-256 `DE4AAE95BD3B1417127EAA0FD240609175EB7FA4ED52C56BEB091DBD3C12E8B2`


## 2026-09-02 — 映像ミックス（案1＋案2）/ 曲終了で映像を止める / YouTube UI

### 決まったこと

DJに3案提示して**案1＋案2**を選択。クロスフェーダー追従（案3）は保留。

### 案1: ディゾルブのカーブ

`video.dissolve_curve: soft | linear`。soft は `cubic-bezier(0.05, 0.30, 0.60, 0.85)` —
原点を急に立ち上がって3割まで行き、あとはゆっくり。切り替わった瞬間から新しい映像が
うっすら乗り、じわじわ馴染む。

### 案2: 前デッキが鳴っている間、前の映像を薄く残す

`video.ghost_opacity: 0.15` / `video.ghost_max_seconds: 45`。

- サーバ: `on_master_track` で `_ghost_key` / `_ghost_deck` を退避 →
  `on_play_state` でそのデッキが止まったら `{"type":"release","key":...}` を broadcast。
- クライアント: 前レイヤーを破棄せず inline opacity で残す。`release` か上限で `dropGhost()`。

上限がある理由: 実測でMASTERから前デッキ停止まで**中央値28秒**。
前の曲を鳴らしっぱなしにするスタイルだと永久に残るため。

**注意**: ゴーストは inline opacity を持つので、そのレイヤーが再び active になるとき
`style.opacity = ""` で消さないと `.active` クラスに勝ってしまう。

### 曲が終わったら映像も止める

> 「rekordboxで曲が終わった時の状態で曲が止まった場合はBridge側で補足してるのかな」

**捕捉できている。** 位置が `play_stop_seconds`(0.35s) 進まなければ `deck_play_stopped`
（`[DECKn] STOP`）が出ている。足りなかったのは受け側で、`loop_current: true` のまま
映像がループし続けていた。

`video.idle_fallback_seconds: 6`。判定は「**どのデッキも鳴っていない**」。
「この曲が終わった」ではない — トラック長を読める場所が無いのと、どちらかのデッキが
回っていればまだ音が出ているため。鳴り始めたら `_leave_idle` で戻す。

**一時停止(pause)にはしない。** YouTubeプレイヤーを一時停止すると再生ボタンが出る。
直したものをここで出しては本末転倒。

### YouTubeのUIは消せない（確認済み）

| | |
|---|---|
| `controls: 0` | バーは消えるがタイトル/ブランディングは対象外 |
| `modestbranding` | **2023年8月に廃止** |
| cue中/一時停止中のブランディング | **YouTube規約上、表示が必須** |

できるのは「描かれる状態にしない」ことだけ:
1. 再生が始まってから表示（`untilPlaying` + `PLAY_SETTLE_MS = 220`）
2. `pointer-events: none`（ホバーでUIが出るのを封じる。OBSの「対話」、Chromeプレビュー、
   タッチのいずれでも出ていた）
3. `fs: 0` / `annotations: 3`

最後の手段として `video.youtube_overscan`（0〜25%）を追加。埋め込みを拡大して
タイトルを枠外へ押し出す。**同じ割合だけ映像がクロップされる**ので既定0。

### ディゾルブが効かない件（DJ報告、未確定）

第一候補: **OBSのCEFで iframe に opacity が効いていない。**
ハードウェアデコードされた動画を含む iframe は親の opacity を無視して上から塗ることがある。
ローカル動画は `<video>` なので影響を受けない ＝ 症状がYouTubeだけに出る説明がつく。

→ `.layer` に `will-change: opacity` / `transform: translateZ(0)` /
`backface-visibility: hidden` / `isolation: isolate` を追加して、
各レイヤーを独立した合成レイヤーに載せた。**実機未検証。**

第二候補（というより前提）: DJの config が `crossfade_ms: 250` のままだった。
事実上カット。管理画面のスライダー（0〜10秒、即反映＋保存）で5000ms程度にしてもらう。

**DJが旧バージョンで検証すると言っているが、旧バージョンにはこの合成修正が入っていない**ため、
その検証では第一候補を切り分けられない。

### DJ確認済み・決着した項目

- Deckカードからのマッピングは**動作している**（`assignToDeck` / `pickDeckCandidate` →
  `/api/mapping` → `mapping.set()` で永続化）。DJが実機で確認済み。
- YouTubeのUIは消せないことでDJが割り切り。

- `output.js` → `?v=20260902-6`。
- 回帰テスト16件追加（`tests/test_video_follows_the_mix.py`）。**全455件合格。**
- 最新ZIP: 42,453,375 bytes
  SHA-256 `B0F5AB88707F396FED9DBA8A4F674A69A48B875F2C10C233B3CE767CF8D0C8ED`


## 2026-09-02 — 引き継ぎ（Codexへ）

### 現在の配布物

| 対象 | ファイル | サイズ | SHA-256 |
|---|---|---|---|
| Windows | `dist/BLITZ_PULSE_Win1.0.0_Portable_rekordbox7.2.18_20260902.zip` | 42,453,375 | `B0F5AB88707F396FED9DBA8A4F674A69A48B875F2C10C233B3CE767CF8D0C8ED` |
| macOS(α) | `dist/BLITZ_PULSE_Mac1.0.0a_rekordbox7.2.18_20260902.zip` | 450,793 | `4090BF57B7128B936414D78902CC69BB782B00E660500ADB778728FC35AA227C` |

両者は**同じコード**（`output.js?v=20260902-6` / `admin.js?v=20260902-7`）。**全455件合格。**

- Windows: `scripts/package_portable.ps1`（PyInstaller onedir）
- macOS: `scripts/package_dist.ps1`（ソース配布。`setup.command`/`start.command`）
  - `-Version` パラメータ追加。既定 `Mac1.0.0a`。以前は `Win1.0.0` 固定で、
    Macのテスターに渡すと別プラットフォームに見えていた。
  - **WindowsからmacOSのバイナリ(.app)は作れない**（PyInstallerはクロスコンパイル不可）。
    frozen Mac版が要るならMac実機でビルドすること。

### DJが実機で確認済み（決着）

- ディゾルブ動作。「全然許容範囲」
- Deckカードからのマッピングは動作している
- YouTubeのUIは消せない件は割り切り

### macOSで効かない機能（イベント自体が来ないので誤作動もしない）

現行Mac版はメモリProviderを実装していないためDeck連動が無く、デッキの再生状態が取れない。

- `ghost_opacity`（前の映像を薄く残す）
- `idle_fallback_seconds`（曲が終わったら映像を止める）

どちらも `on_play_state` からしか発火しない。Macのチェックリストからは外すこと。

### 未着手・要対応

1. **テスター向け文書が未反映。** `dist/更新内容_20260902.txt` と
   アーティファクト https://claude.ai/code/artifact/f4114a76-d6a7-40f7-a634-57cdeec2786d
   に、以下がまだ入っていない:
   - YouTube UI対策（`pointer-events: none` / `PLAY_SETTLE_MS` / `fs:0` / `youtube_overscan`）
   - ディゾルブのカーブ（`dissolve_curve`）
   - 前の映像を薄く残す（`ghost_opacity` / `ghost_max_seconds`）
   - 曲終了で映像を止める（`idle_fallback_seconds`）
   - OBS/CEF合成修正（`will-change` / `translateZ`）※DJ確認済みで有効だった
   - 上記2つのZIPのハッシュ（現在の記載は2版前）
   - macOS版の存在と、Macで効かない機能の注記
2. **アーティファクトの共有リンクが古い版でピン留めされたまま。**
   テスターに最新を見せるにはページの共有メニューから現在の版に更新する必要がある。
   これはDJ本人の操作。
3. **ZIP名が前回配布分と同名**（Windows側）。上書き保存すると見分けがつかないので、
   ハッシュを添えるかリネームして配ること。

### 保留中の大きめの案件

**クロスフェーダー追従ディゾルブ（案3）。** DJの理想は「縦フェーダーが一定以上で
ディゾルブ開始」。現状はMASTER駆動の固定秒数ディゾルブで代替している。

実現には rekordbox のメモリからチャンネルフェーダー値を読む調査が必要。
FLX4はrekordboxがソフトミックスしているので**値はrekordboxのメモリ内にあるはず**
（ARCHITECTURE.md 1.1 の「非対応」記述は、この可能性を否定するものではない）。
デッキ探索と同じ手法・同じ道具（`bridge/observation.py`）が使える。

- **成功保証なし。** 絞り込めない可能性が実際にある
- **DJの実機作業が必須**（フェーダーを動かしてもらいながらスキャン）＋管理者権限
- 時間を区切って試し、駄目なら現状維持に戻す進め方をDJに提案済み・未着手

### 今日の調査で得た実測値（再利用可能）

| 項目 | 値 | 出典 |
|---|---|---|
| 入りデッキPLAY → MASTER移行 | 中央値 3.5秒 | 72ブレンド |
| MASTER → 前デッキ停止 | 中央値 28.1秒 | 72ブレンド |
| MASTERポインタの瞬断 | 28回、うち26回が250ms以内 | 1日分 |
| 同一動画への二重switch | 41件、間隔中央値18秒 | 1日分 |
| ロード帰属失敗 `no deck moved` | 51件 / 成功73件 | 1日分 |

### 追記: テスター向け文書を最新化（Windows版）

`dist/更新内容_20260902.txt` とアーティファクトの両方を更新済み。追加した項目:

- 修正11 ディゾルブせずカットになる（OBS/CEFの合成問題。DJ確認済みで解消）
- 修正12 YouTubeのUIが映り込む（続き）＋「消せない」ことの根拠と `youtube_overscan`
- 新機能 つなぎの間、前の映像を薄く残す（`ghost_opacity` / `dissolve_curve`）
- 新機能 曲が終わったら映像も止まる（`idle_fallback_seconds`）
- ハッシュを現行の `B0F5AB88...` に差し替え
- チェックリスト 23 → 28項目

**HANDOFF.md の「未着手・要対応」1番は消化済み。**
残るのは 2番（アーティファクトの共有リンクが古い版でピン留めされたまま。DJ本人の操作が必要）と
3番（Windows版ZIPが前回配布分と同名）。

macOS版の記載は入れていない（DJの指示が「WIN版のテスター向け文書更新」だったため）。
Mac用の文書が要るなら、Macで効かない機能（`ghost_opacity` / `idle_fallback_seconds`）を
除外した版を別途起こすこと。
