# America Watch V2 開発監査・隔離試験

## 第4回検証　情報源と日本語短報

**EIAの2件で隔離HTML生成まで成功。一般ニュースの無人編集・本番移行はHOLD。**

1. 設計。data/awne 0a07499 の41件はFederal Register 22件、CDC EID 16件、司法省3件。収集時点で再生すると従来の先頭8件はCDC 5件とFederal Register 3件だった。開発版の Rehearsal.cycle は標準の原文取得器を使う場合、取得条件を8件上限より先に適用し、検証直前にも同じ条件で照合する。司法省の量刑記事1件を除き起訴関連2件が本文確認の候補に残った。いずれも入稿はしていない。既存の本番 packet.build と収集設定は変更なし。
2. 機能。既存の[米エネルギー情報局RSS](https://www.eia.gov/rss/todayinenergy.xml)を使い、本文取得の対応先を増やした。[利用条件](https://www.eia.gov/about/copyrights_reuse.php)に従いEIAのテキストだけを扱う。verified.py で許可URL・robotsを確認し、energy.py で見出し、日付、執筆者欄、本文領域を照合。グラフ、画像、図注、タグは除く。原文の固有表現に対応した2種類の日本語定型文と税額抽出を使用する。生成AIの一般的な編集能力を測る試験ではない。
3. 障害。見出し・日付の不一致、本文切断、権利表示、異なるホスト、税額の逆転、提案を完成とする改変、RSSからの脱落を test_energy.py で検査。最初の一括試験で司法省の正常ケースが誤って保留になった。正規表現の単語境界を修正し、全件再実行した。完全一致検査はテンプレート外の言い換えも保留する。テンプレート自体の誤訳を自動検出する機能はない。
4. 運用。replay_energy.py では実RSSと実原文を取得し、時計を原文公開の30分後に固定。現在の鮮度制限は変更しない。モデル呼び出し、入稿、実配信は各0。通常CIでは合成データのみを使う。実RSSは更新されるため対象が消えたら rss_case_unavailable で保留。古い記事を実入稿しない。

|実原文|確認した内容|隔離HTML|
|---|---|---|
|[2026年12月8日 アリゾナ州](https://www.eia.gov/todayinenergy/detail.php?id=68604)|稼働中の製油所がなく州外に依存。2024年の州・連邦税合計は1ガロン平均38セント、全米平均58セント。新経路は提案段階|2768バイト|
|[2026年12月9日 アラスカ州](https://www.eia.gov/todayinenergy/detail.php?id=68605)|州内製油所が主な供給源。船便とカナダからの輸入が補完|2683バイト|

[VOAの規定](https://www.voanews.com/p/5338.html)は独自制作物と外部ライセンス素材を区別する。調査時点で米国向けRSSの先頭は2025年3月15日、総合RSSの先頭は2026年12月15日。後者に翻訳記事があり、権利の自動判別は未解決。取得アダプター・定期収集への追加は保留。民間媒体の拡大は未達。

再現は python -m awne.replay_energy で外部取得あり。オフライン試験は第3回のコマンドに awne.test_energy を加える。実時間の長期稼働、異なる媒体の意味的重複、一般ニュースの自動編集は引き続き未検証。初回の承認条件と切り戻し手順を維持する。

---


## 第3回検証　FRB声明からAWPE模擬配信まで

**隔離した定型処理は3件連続で成功。本番移行はHOLD。** 2024年のFRB原文に対して、1プロセスで同じ一時Git・SQLite・AWPE台帳を引き継いだ。実AIを使う一般ニュースのStage 2・3には算入しない。

|原文の日付|仮想JST処理日|HTMLバイト数|累計模擬送信|再実行による追加送信|
|---|---|---:|---:|---:|
|9月18日|9月19日|2688|1|0|
|11月7日|11月8日|2456|2|0|
|12月18日|12月19日|2541|3|0|

1. 設計。新規 awne/replay_fomc.py はテスト用の一時Gitとモックを使う。RSS項目は既知のURLと仮の時刻から合成し、JST日界をまたぐ。既存の feed_items、本文確認、cycle、brief、unpack、stage、AWPE を接続。外部取得はFRBのrobotsと原文だけ。定時収集、Pages、Buffer、Xの実運用は試していない。
2. 機能。記事ごとに編集1回。公開用一時リモートのmainから実際に読み戻した一覧・HTMLを既存の検証関数で照合。配信処理と編集サイクルを再実行し、再送と再編集がないことを確認。
3. 障害。awne/test_replay.py で取得禁止時のキュー登録なし、公開データ不一致時の送信なし、送信結果不明から履歴一致による復旧を確認。実原文の試験開始後に失敗理由を細分化し、変更後のコードを合成データで再検証した。全80件成功。警告は障害注入を含む。
4. 運用。モデル推論と実配信は0回。原文を保存せず、媒体へのアクセス間隔を62秒確保。長時間試験、複数ランナーでの排他、一般ニュースの編集品質、実際の月額費用は未検証。承認条件・切り戻しは初回記録を維持する。

オフライン再現は python -m unittest -v awne.test_awne awne.test_packet awne.test_v2 awne.test_facts awne.test_replay awpe.test_engine を使用。実原文の再取得はリポジトリ直下から python -m awne.replay_fomc で明示的に実行する。通常のCIは合成原文のみを使う（この再生試験の範囲）。過去分は本番に入稿しない。

---


## 第2回検証　編集品質と中断からの再開

初回記録は下記に残した。開発版の最新動作はこの節を優先する。main、運用ブランチ、ワークフローへの変更はない。

### 変更点と検証

1. 設計。既存 build、render、unpack、stage、AWPE の構成を維持した。新規の facts.py で対象原文から決定内容を抽出する。v2.py は抽出結果をプロンプトに加え、出力も同じ基準で検証する。決定文が複数あれば保留し、投票者一覧以降の少数意見を決定に使わない。司法省発表では起訴と有罪判決を区別し、原文に無罪推定があれば本文等で明示を求める。
2. 機能。local_editor.py と .mjs は従来モデルに加え [Qwen3 4B Q4_K_M](https://huggingface.co/Qwen/Qwen3-4B-GGUF) をSHA256で照合する。入力が長すぎる場合は中断。実験用 compare_editors.py は取得した同じ本文で各モデルを順番に試す。出力は媒体、モデル順、照合用ハッシュの先頭12桁、時間、判定に限定する。生成結果は機械検査を通っても要レビュー。
3. 障害。Rehearsal.cycle は新規選定前に保存済み原稿、編集中、未編集を照合する。試行回数と7分以内の実行権をSQLiteに保存してからAIを呼ぶ。AI実行中は書き込みロックを解放する。タイムアウトや強制終了は最大2回まで。再開時の本文が変われば保留。品質未達は初回で保留。HTML失敗後はAIを呼ばず再開。保存済みで期限切れなら原稿を残して保留。受信ファイル等を確認したら二重計上防止のためローカル予約を解除する。HANDOFF_SEEN は送信成功を意味しない。
4. 効率。仮想時計で3日間、毎時1回、計72回の隔離起動。合成原文と模擬編集を使い、JST各日12件、編集36回、受信先36件、パス重複0件。実時間の24/72時間稼働、実AI連続3回、実送信、複数のGitHubランナー間の排他は未検証。追加の有料API、外部推論、定時ジョブは0。既存機材以外での長期費用は未確定。

### 比較試験

原文は[FRB声明](https://www.federalreserve.gov/newsevents/pressreleases/monetary20240918a.htm) 2,407文字と[司法省発表](https://www.justice.gov/opa/pr/dual-us-and-russian-citizen-indicted-conspiring-violate-sanctions) 4,135文字。初回同様、本文・生成原稿はGit管理外。両モデルに同じ抽出規則と日本語の指示、最大480生成トークンを使用した。CPU実験で処理の一部が重なったため、秒数は速度比較の基準にしない。

|モデル|FRB be14397d4cd1|司法省 5c6faf0a9587|
|---|---|---|
|Qwen2.5 1.5B|110.5秒 missing_rate_cut|117.1秒 local_generation_failed。原因の細分化前で詳細不明|
|Qwen3 4B|259.8秒 missing_rate_cut|326.1秒 incomplete_json|

両モデルともFRBの決定を示す金利と幅を見出し・要約に反映できなかった。司法省も有効な原稿は0。4件とも入稿していない。各列のハッシュは一時取得した原文のSHA256先頭12桁。診断用に今回の試験後、入力長超過と不完全なJSONを区別できる比較コマンドを整備した。

### 定型記事の別試験

新規 fomc.py の brief は資料の決定文、目標レンジ、投票部分を直接確認する、生成AIを呼ばない短報用の試作。既存の編集コールバックと同じ引数を持つ。FOMC声明の確認済み本文だけを入力とし、一般記事向けの代替処理には使わない。機械的な編集範囲に限るため本番利用は要承認。通常のニュース原稿の品質基準を満たすかは別途判断が必要。

|過去の声明|変更幅|変更後|本文の確認結果|HTML文字数|
|---|---|---|---|---|
|[9月18日](https://www.federalreserve.gov/newsevents/pressreleases/monetary20240918a.htm)|0.5ポイント利下げ|4.75〜5％|0.25ポイント案を反対意見として区別|1710|
|[11月7日](https://www.federalreserve.gov/newsevents/pressreleases/monetary20241107a.htm)|0.25ポイント利下げ|4.5〜4.75％|当初は補足不足で保留。住宅ローン担保証券の英語表記の改行禁止ハイフンを認識後に成功|1634|
|[12月18日](https://www.federalreserve.gov/newsevents/pressreleases/monetary20241218a.htm)|0.25ポイント利下げ|4.25〜4.5％|据え置きを求める反対票を確認|1667|

試験は個別に原文取得、brief、check_copy、既存renderまで。仮の日付と識別子でメモリ内にHTMLを生成した。過去記事の保存、入稿、公開なし。3件の個別試験は自動運転3回連続の実績に含めない。日付と媒体の確認は verified.original が担当する。規則の対象外の言い回し、据え置き決定等には対応していない。意味的重複と法的な事実関係の全てを検出するものではない。

### 再現と判定

Python 3.12 で以下のオフライン試験を実行。追加15件を含む76件が成功。test_facts.py と test_v2.py の追加検査および既存試験の実行記録を V2-TEST.log 末尾に収録。

```sh
python -m unittest -v awne.test_awne awne.test_packet awne.test_v2 awne.test_facts awpe.test_engine
```

任意の実モデル比較は初回の Node 依存と確認済みGGUFを用意した非公開環境で以下を実行。2媒体へのアクセスが発生する。モデルのファイル名は手元のパスを指定。比較用プログラムは原文の取得と推論のみに限定し、入稿機能を持たない。

```sh
python -m awne.compare_editors /path/to/qwen2.5-1.5b-instruct-q4_k_m.gguf /path/to/Qwen3-4B-Q4_K_M.gguf
```

**判定**　定型短報の隔離検証は継続可。両モデルの無人運用はNO-GO。本番移行はHOLD。初回の切り替え条件と切り戻し手順を維持する。実際の24時間・72時間試験、実投稿は実施していない。

---

## 初回記録


**本番移行 HOLD。現行の定期編集方式と今回の小型モデル単独運用は NO-GO。**
開発版は呼び出し可能な部品と隔離試験。自動起動、実入稿、配信は接続していない。

## 1. 棚卸しと課題

調査基準は main 3f1da8c。各 ref は独立取得で同一トランザクションではない。

|判定|対象|確認結果|
|---|---|---|
|KEEP|公開サイト、既存記事、awpe/articles.py、engine.py、buffer.py、data/awpe 053ad43|台帳 sent 21、held 1。送信前保存、履歴照合、API枠、Pages照合を維持。held の再送はしない|
|REUSE|awne/collector.py、sources.json、test_awne.py、test_packet.py|RSS抽出、3日以内の候補、URL追跡パラメータ除去。16設定中8正常、6アクセス保留、2方針未決|
|REUSE|awne/packet.py、production.py、production.json、awne/packet-requests cfb5250|要求先端と変更ファイル確認、request_id 重複防止、過去8版参照。collect/intake は true。editor_packet_enabled 未設定|
|REUSE|awne/editorial.py、render.py、submission.py、awne/editorial-inbox 3fa423a、awpe/queue 9439d91|軽量JSONを展開。canonical、OGP、Twitter Card、エスケープ、出典と指定注記、検証、キュー一括コミット|
|MODIFY|候補選定、本文確認、編集、復旧|新規モジュールだけで拡張。既存の生成・配信経路は変更していない|
|NEW|verified.py、v2.py、local_editor.py/.mjs、test_v2.py、本書、V2-TEST.log|媒体別抽出、SQLite、ローカル比較、検証記録。全て awne/ 以下|
|REMOVE CANDIDATE|旧編集タスクの重複した台帳確認・HTML作成指示、旧リハーサル専用の中継手順|移行完了後に再評価。削除なし|
|HOLD|.github/workflows/、本番入稿変数、追加媒体|GitHub Actions の AWNE_PACKET_INTAKE_ENABLED 実値は未確認。既存テストで有効時の復旧を確認|

data/awne ba3eafe の候補更新は 12月14日22:15 UTC。22件中 CDC EID 11、Federal Register 10、司法省1。保存パケットは12月13日07:13 UTCに失効。can_edit=true だけでは使えない。要求IDは単発試験と一致。定期収集だけでは更新されない構成で、これ自体は障害の証明ではない。旧方式では編集側が複数の保存先、鮮度、出典、入稿を扱い、処理が途中で切れた際にどこまで完了したか判断しづらい。旧失敗率・原因別件数は未計測。

## 2. 新旧比較と処理契約

従来の最大8件、新着順、URL由来ID、完全一致、3時間未満のストア、2時間またはJST日界までの期限を利用。新方式では8件から順に本文確認し、最初の1件だけをAIに提示する試作。媒体分散とAIによる複数候補比較は未実装。候補不足時に期限を延ばさない。期限前のREADYは予約、未保存で失効した場合は次回に再選定。保存済みの期限切れは原稿を残して保留。新パケットへの自動付け替えはしない。

1. BOT 1 が既存 build で公開、受信、キュー、台帳を統合。追加で処理中のID、英語見出しの単語の類似と数字、当日の予約を確認。本文は同一プロセスと子プロセスの標準入力のみ。URL、出典名、日付、見出し、robots、本文領域と終端を確認。リダイレクト禁止。アクセス間隔は同じDBの同一ホストで60秒。記事本文のハッシュを原稿と対応付ける。
2. BOT 2 は v2.PROMPT に従い title、summary、body のみ返す。出典とIDはPythonが復元。SQLite は非公開作業領域に置く。BEGIN IMMEDIATE で同時処理を直列化。編集失敗は次の呼び出しを含め2回まで。HTML失敗は validate から再開する。
3. BOT 3 が最新入力で候補を再照合し render へ。テストでは隔離 editorial/ → unpack → stage → AWPE → 模擬Pages/Buffer。実運用では awne/editorial-inbox の editorial/ のみを許可する。拡張パケットのIDは再計算するため、将来は同じメタデータ版を受信側も参照できるようにする必要がある。旧形式と併読してから移行する。

## 3. 媒体と編集方式

[FRB](https://www.federalreserve.gov/disclaimer.htm) と[司法省](https://www.justice.gov/legalpolicies) は例外明記分や第三者素材を除き原則パブリックドメイン。開発ではFOMC声明とOPAの起訴関連リリースに限定。画像や添付資料は対象外。robots 404/410 は既存方針を踏襲。利用条件の変更や例外の自動判定はできない。[AP](https://www.ap.org/terms-and-conditions/) は反復自動アクセス、[NPR](https://www.npr.org/about-npr/179876898/terms-of-use) はAI利用の制約で保留。ProPublicaの確認先は404で未判定。除外7媒体は既存判定を使い、新規取得は許可した2ホスト限定。旧監視・特集・再入稿は対象外。

|方式|費用・起動・保守|実測と判定|
|---|---|---|
|ChatGPT短縮版|既契約の範囲なら追加0。タスク起動は独立。GitHubからの起動保証なし。読み書きと有効期限に依存|比較用に保留。新しい定期実行、同一原文テスト未実施|
|[GitHub Models](https://docs.github.com/en/github-models)|公式に2026年7月30日終了。カタログ、推論API、BYOKも終了|認証や日本語比較に進めず NO-GO|
|[Gemini API](https://ai.google.dev/gemini-api/docs/pricing)|[日本は提供地域](https://ai.google.dev/gemini-api/docs/available-regions)。[RPM・TPM・RPDはプロジェクト別](https://ai.google.dev/gemini-api/docs/rate-limits)。Actionsから鍵で呼び出せるが実枠未確認|[業務用途と無償枠の入力利用条件](https://ai.google.dev/gemini-api/terms)を要確認。サービス改善利用等があり第三者本文は送っていない。鍵・地域・契約確認までHOLD|
|[Qwen2.5 1.5B Instruct Q4_K_M](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF)|CPU、Node 24、node-llama-cpp 3.22.4。SHA256照合。約1.12GB。常時PCまたは都度ランナーが必要。Ollama常駐なし|外部推論費0。日本語と重要事実の欠落を下記で検証。単独採用不可|

## 4. 試験結果とFour-pass

- Pass 1 設計。候補ごとのHTML生成や新しい配信機構の導入は不要。既存の5ブランチ、要求処理、AWPEを利用。最初はFRBのみで上位8件すべて保留。司法省の本文照合を追加して同じスナップショットで1件READY。
- Pass 2 機能。既存48件の成功を確認後に13件追加。合計61件成功。模擬RSSから模擬送信まで独立した一時Gitで3回連続成功。各回は保存後のHTML例外、再接続、AWPE再実行を含み、編集と送信は各1回。実AIを含むStage 2・3の合格ではない。
- Pass 3 障害。SVG title 混入を修正。本文差し替え、日付違い、同時書き込み、期限切れ、429、Git競合、配信結果不明、上限到達をテスト。ログの warning は故障注入を含む。入力エラーの本文を記録しないように理由を制限。英文見出しの近似は処理中だけで、媒体横断の同一事象・続報判定には不十分。JST日界の直前に送信処理がまたがる場合など、実配信直前の全状態の原子的な再確認は未保証。
- Pass 4 効率。模擬処理は各0.52〜0.57秒。編集成功時のモデル呼び出しは1件1回。実運用の旧AI利用回数、ツール数、費用差、介入削減率は未測定。既存の内容不変時3時間以内の候補コミット抑制と保存済み原稿を再利用。既存cronはAWNE毎時7分、AWPE毎時13・43分で計72予定枠/日とイベント起動。[遅延・欠落の可能性](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)がある。定時の新規ワークフロー追加は0。将来は候補更新後のイベントと復旧用定期実行を併用。実行数削減は未実証。

### 実モデルの観測

[2024年9月18日FRB声明](https://www.federalreserve.gov/newsevents/pressreleases/monetary20240918a.htm)は抽出2,407文字。品質試験専用で入稿なし。英語キーで52.69秒、invalid_text。日本語限定指示を加えて45.92秒、再度invalid_text。日本語キーの構造化生成で59.59秒、日本語形式は通過したが見出しと要約に利下げ幅がなく不合格。追加検査は同声明と欠落した要旨で missing_rate_cut を確認。これは今回の表現を対象とする回帰防止で、汎用の事実検証ではない。

司法省の候補はストアの checked_at 時点に時計を固定して再生。先頭媒体は方針保留、次候補から4,135文字を取得。ローカル編集89.29秒で見出し・要約に「起訴」がなく missing_charge_status。保存・HTML生成・送信なし。単語検査であり、同義表現による誤保留の余地がある。

### 再現

リポジトリ直下、Python 3.12 と Git で以下を実行。単体試験にモデルやネットワークは不要。

```sh
python -m unittest -v awne.test_awne awne.test_packet awne.test_v2 awpe.test_engine
for i in 1 2 3; do python -m unittest -v awne.test_v2.Trial.test_pipeline || exit 1; done
```

実モデルは隔離した親ディレクトリに node-llama-cpp と @node-llama-cpp/linux-x64 の3.22.4を用意し、local_editor.local_editor に上記モデルのローカルパスを渡す。公開CIでは実行しない。ログは V2-TEST.log 参照。実モデルの原文、プロンプトへの入力、生成原稿はログ対象外。

## 5. 移行条件と復旧

1. 提供条件の確認と同一原文による別モデルの評価を行う。実モデルの忠実性、名誉に関わる発言や疑惑の区別、媒体分散、公開・入稿済みとの意味的重複を確認する。利用枠超過時は停止。開発時の追加課金は0ドル。ローカル電力、保守、長時間実行を含む月額0ドルは未証明。
2. SQLite は同一ホスト限定。実ランナーをまたぐロック、予約の消し込み、期限を過ぎた保存原稿の再検証、エラー後の自動再起動、原稿とパケットの永続化を完成させる。現状はVALIDATEDを自動解放せず、過剰予約の可能性がある。送信状態はAWPE台帳だけで管理。
3. 隔離環境で実AIの1件、連続3回、24時間、72時間を検証。長時間試験と1回2件への拡大は未実施。現状の品質では開始しない。Git競合時は再取得後に既存の入稿済み判定から再開。結果不明なら履歴に一致するまで再送禁止。
4. 責任者の承認後に契約・認証、旧タスク停止、入稿変数、既存キューと台帳を再確認。mainマージ、ワークフロー変更、切り替え、実公開1件とX送信は個別に承認を得る。鍵発行、課金、機密の外部提供、削除、重要方針変更も保留。日次最大12件、当初1回1件。
5. 切り戻しは承認済み手順で新規編集起動を止め、導入差分だけをrevert。旧設定を復元して公開済み、受信済み、キュー、送信中を再照合。台帳の巻き戻し、既存記事削除、旧タスクの自動再開はしない。現段階では開発ブランチを未マージのまま維持すれば本番差分はない。
