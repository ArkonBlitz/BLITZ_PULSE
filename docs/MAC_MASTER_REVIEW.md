# Mac起動・MASTER検出の再確認（2026-09-02）

対象はrekordbox 7.2.18とBLITZ PULSE。依頼者のMacはM3で、Mac側でビルド可能。
確認したのは既存コード、観測記録、AppleとAlphaThetaの公式資料。
Mac実機でMASTER検出の成功・失敗を新しく観測したわけではない。

## 2026-09-03追記: 画面方式を選択し、判定テストを追加

依頼者が画面のMASTER表示を読む方針を選択。管理画面メニューとMacランチャーに
「MASTER画面テスト」を追加した。2デッキを手動で囲み、1/2がMASTERの両状態を
各6枚登録する。画面はブラウザの`getDisplayMedia`で選択したウィンドウのみから取得し、
そのページ内のcanvasで比較する。画像の送信・録画・保存やBridgeへの状態送信は行わない。
ネイティブScreenCaptureKitを直接使う実装ではなく、Chromeの取得挙動は実機確認が必要。

両デッキの見本が一致したときだけ候補にし、600ms以上・3フレーム以上で確定する。
不一致、取得ミュート・終了、1500ms超の新規フレーム欠落では不明に戻す。
画像サイズが変われば登録を解除する。同じ大きさのレイアウト変更は手動で登録し直す。
ブラウザが古い画像を新しいフレームとして再送するケースは画像だけでは区別できない。
最小化・背面・省電力時にその挙動が出ないか確認し、必要なら取得部をネイティブ化する。
状態遷移はサンプルで確認済み。Macのrekordboxの認識精度や動作成功はまだ主張しない。

試験手順は`Readme_Master_Screen.txt`。次は実画面の判定確認と、Deckと曲の対応付けの検証。
本番の映像切り替えに接続する前に両方が必要。

出典: [Chrome公式: 画面共有の制御](https://developer.chrome.com/docs/web-platform/screen-sharing-controls/)、
[W3C Screen Capture仕様](https://www.w3.org/TR/screen-capture/)。

## 結論

- Pythonを同梱した`.app`にすれば、利用者はダブルクリックで起動できる。
  `build_mac.command`、Mac専用の起動ウィンドウ、ビルドと同梱確認の手順を追加した。
  このWindows環境ではMacバイナリは生成していない。M3でのビルドと動作確認が残る。
- 「現在のMac版ではMASTERが取れない」は正しい。WindowsのメモリProviderを
  Macで構築しないためである。「MacではMASTER検出そのものが不可能」は立証されていない。
- メモリ読み取りの権限問題は実在するが、署名だけで解決するという説明も不正確。
  メモリを読まない画面取得・アクセシビリティ・MIDI通知には、別々の検証余地がある。

## 1. ダブルクリック起動

既存の`setup.command` / `start.command`はソース実行用で、Pythonの別途準備が必要。
追加したビルドはPythonと依存ライブラリを`.app`に含める。
管理画面を開く・設定フォルダを開く・終了を小さいウィンドウにまとめる。
設定は`~/Library/Application Support/BLITZ PULSE`に置く。
アプリの署名領域へ書き込まず、アプリ更新でも利用者の設定を置き換えない。

PyInstallerはクロスコンパイラではないため、この方式はMac上でビルドする。
M3ではarm64版を生成する。Intelや古いmacOSへの対応は別途ビルド・検証が必要。
初回のダウンロードアプリ警告を減らすにはDeveloper ID署名に加えてAppleの公証が必要。
既定ビルドはローカルのad-hoc署名までで、公証済みとは扱わない。

出典: [PyInstaller公式](https://pyinstaller.org/en/stable/)、
[macOSのビルド・署名](https://pyinstaller.org/en/stable/feature-notes.html)、
[Apple: 未確認の開発元のアプリを開く](https://support.apple.com/ja-jp/102445)。

## 2. メモリ読み取りの説明の精度

Appleは、debugger entitlementがあっても、保護対象でget-task-allowを持たない
プロセスのtask portは取得できないと説明している。
「BLITZ PULSEに署名を付ければ、市販のrekordboxを読める」とはならない。
一方「task_for_pidは常にSIP無効化が必須」も一般論としては強すぎる。
対象アプリ側の署名・保護状態・許可条件に依存する。

今回、Mac版rekordbox 7.2.18の署名状態やtask port取得を実測していない。
権限問題を解決できても、Windowsで得たメモリの配置をMacへ持ち込む根拠にはならない。
本番Providerと検証済みレイアウトは変更しない。SIP無効化、対象の再署名、注入は行わない。

出典: [Apple: Debugging tool entitlement](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.security.cs.debugger)。

## 3. メモリを読まない候補

### ウィンドウのMASTER表示を読む

ARCHITECTURE.mdは、画面OCRを「rekordboxが前面に必要」という理由で不採用としていた。
AppleのScreenCaptureKitの単一ウィンドウ取得は、他のウィンドウに隠れたり画面外に移動しても
そのウィンドウ全体を取得できる。OBSを前面にすることだけでは不採用の根拠にならない。
画面収録の許可で利用でき、他プロセスのメモリ権限は使用しない。

ただし最小化するとストリームが停止する。UIが描画しなくなる状況、レイアウト・テーマ・
表示倍率、2/4デッキ配置、再起動後のウィンドウ再取得は実機で確認する必要がある。
MASTERの文字が存在するだけでONと判断せず、選択表示の差を比較する。
読めないときは不明を返し、最後のMASTERを新しい観測として再発行しない。

これはAPI仕様に基づく候補であり、rekordbox上での認識精度・遅延の保証ではない。
MASTERのDeck番号が読めても、そのDeckの曲との対応付けは別に検証が必要。
現在のMacのファイルロード検出だけからDeck番号を推測して補うことはしない。

出典: [Apple WWDC22: Take ScreenCaptureKit to the next level](https://developer.apple.com/videos/play/wwdc2022/10155/)、
[Apple: Capturing screen content in macOS](https://developer.apple.com/documentation/screencapturekit/capturing-screen-content-in-macos)。

### アクセシビリティAPI

Appleは別アプリのUI要素の属性を読むAPIを提供する。rekordboxがMASTERの選択状態を
公開していれば、画素の認識より直接的に読める可能性がある。
rekordboxが必要な属性を公開しているかは未確認。許可しても属性が存在しなければ使えない。
まず標準アプリの既知のボタンで取得系を確認し、その後rekordboxの状態変化を調べる。

出典: [Apple: AXUIElementCopyAttributeValue](https://developer.apple.com/documentation/applicationservices/1462085-axuielementcopyattributevalue)。

### MIDIの出力通知

rekordbox 7の公式MIDI LEARNガイドは、Indicator型とMIDI OUTによる点灯情報の出力を説明している。
MASTERの出力が7.2.18で使え、自動MASTER切替でも送られるなら候補になる。
ただしガイドだけではMASTERの出力可否、仮想MIDIポート、利用機材・プランの条件は確定できない。
ボタンを押したMIDI INだけを監視しても、自動MASTER移行の検出にはならない。
コントローラー宛てのMIDI OUTが別アプリの通常MIDI INへそのまま流れるとも仮定しない。

出典: [rekordbox 7 MIDI LEARN公式ガイド pp.4–5](https://cdn.rekordbox.com/files/20241203210623/rekordbox7.0.5_midi_learn_operation_guide_EN.pdf)。

## 4. 実機確認の順序

1. M3で`.app`をビルドし、Finder起動、DB接続、ロード検知、OBS出力、終了・再起動を確認。
   自動の同梱確認が成功しても、この実機確認の代わりにはしない。
2. アクセシビリティAPIでMASTER選択状態が取れるか短時間で確認。
3. 取れなければScreenCaptureKitでrekordboxを取得し、左右のMASTER表示を比較。
   1→2→1の手動切替、自動切替、両方停止、同期OFF、OBS前面、最小化を分けて観測。
4. プロセスとウィンドウの再起動を複数回行い、誤検出・取りこぼし・切替遅延を測定。
   Deck番号と曲の対応付けも確認してから、本番の映像切替へつなぐ。

PRO DJ LINKとAbleton Link、および既に閉じたメモリ探索経路は再調査しない。
