# America Watch News Engine

## 判定

| 対象 | 判定 | 効果と根拠 | 代替案 |
|---|---|---|---|
| 政府の公開RSSから候補情報を収集・保存 | GO（開発） | ソースごとに失敗を隔離し、Actionsでメタデータを専用ブランチへ保存できた | 通達や公式ニュースページを編集時に確認し、機関別に正式な配信経路を追加する |
| 指定7媒体の継続自動取得 | HOLD | 3媒体でRSSと記事ページの段落を確認。残る4媒体は規約確認のため直接取得を保留 | 各媒体の公式目次や明示的に許された配信を使う。選定した話題の一次資料・独立報道を探す |
| 記事本文を収集・再配布する基盤 | NO-GO | 本文の取得・内容確認・利用許諾は個別判断が必要。候補DBには本文が不要 | URL、見出し、媒体、日時、分類だけを保存する |
| 原稿の原子的な入稿 | GO（開発） | AWPEと同じバリデータ、競合試験、Actionsによる隔離ブランチ上の2ファイル一括反映を確認 | 日本語原稿を専用ブランチに保持し、検証・転送はGitHub Actionsで実行する |
| ChatGPT定期タスクからの編集・受け渡しと本番切替 | HOLD | 最新の編集タスクで候補本文・キュー・日次上限を照合できず0件。実タスクでの受け渡し未検証 | 先に隔離された編集受け渡しを検証。完全な日本語自動編集の無料経路が得られない間は既存環境を維持する |

## Pass 1　現状と調査結果

組織リポジトリを再取得した調査基準は `main 69703a6`、`awpe/queue 22d709f`、`data/awpe 583540d`。台帳は `sent` 2件、AWPEの使用記録4件、30日枠の残り931件（台帳の過去の観測値）。本調査でBufferとXへのリクエストは実行していない。

AWPEから再利用する資産は `awpe.articles.read_submission` によるJSON・HTML、出典リンク、canonical、OGP、Twitter Cardの検査、`awpe.engine` のGit処理と日次上限。記事索引、キュー、配信台帳は別々に読み、本文の判断は編集工程に残す。公文書監視BOTは組織リポジトリの現行ツリーに含まれていない。既存BOTの公開情報源を選ぶ考え方とソース単位の障害記録を参考にした。本番では記事テーマ・原典URL・既存の公文書監視結果の突合が別途必要。

編集タスクの実行記録 `480dc46e-3e54-832f-a8f2-f790ace91373`（12月4日 12:00 JST枠）は、本文、キュー、当日入稿件数を照合できず、HOLD・0件。タスク内のツールエラーや試行経路は取得できず、根本原因は未確定。

- この開発チャットのコネクタは、ツール定義に表示された `repository_full_name` で `fetch_commit` を呼ぶと、実行時に `repo_full_name` が必要という検証エラーになった。 `repo_full_name` だけで呼ぶと対象コミットを取得できたが、応答にtree SHAはなかった。
- GitHub Git Database RESTの `GET /repos/{owner}/{repo}/git/commits/{sha}` では対象キューの `tree.sha` を取得できた。取得したtree SHAを `base_tree_sha` に指定して `create_tree` に検証用2ファイルを渡すと成功した。このGitオブジェクトは本番参照に接続していない。
- GitHub Actionsの専用 `awne/rehearsal` ブランチで、検証用JSONとHTMLが同一コミットに入り、非強制push後にSHAと両ファイルを読み戻せた。この結果は定期タスク内の書き込み権限を証明しない。 [Actions調査・受け渡し検証](https://github.com/america-watch/America-Watch/actions/runs/47279732365)

### 媒体別の結果

「記事ページの段落」はHTTP取得と簡易抽出の結果。本文の完全性、JavaScript依存、ペイウォールの有無、継続利用の許諾、内容の正確性を一括して証明するものではない。記事本文は保存していない。更新頻度はRSSの日時の幅で観測し、一度の結果から安定性を推定しない。

| 媒体 | Actionsでの結果 | 継続収集の判定・代替 |
|---|---|---|
| Breitbart | `/feed/` は候補。直接取得は保留 | HOLD。サイト側の利用条件を確認。[ポリシー](https://www.breitbart.com/policy-information/) |
| New York Post | `/feed/` は候補。直接取得は保留 | NO-GO（現行規約下でのAI向け本文収集）。同一事実を一次資料で確認。[利用条件](https://nypost.com/terms/) |
| The Daily Wire | `/feeds/rss.xml` 50件、約26時間。サンプル記事の段落あり | HOLD。ニュース向けの許諾と購読記事の区別を確認。[配信候補](https://www.dailywire.com/feeds/rss.xml) |
| Newsmax | 公式RSS案内あり。直接取得は保留 | HOLD。RSSの利用条件を確認。[公式RSS案内](https://www.newsmax.com/rss/) |
| The Federalist | `/feed/` 20件、約30時間。サンプル記事の段落あり | HOLD。利用条件と報道・論説の区別を確認。[配信候補](https://thefederalist.com/feed/) |
| TheBlaze | RSS候補。直接取得は保留 | HOLD。自動利用と利用目的の条件を確認。[利用条件](https://www.theblaze.com/terms) |
| Washington Examiner | `/feed/` 10件、約4時間。サンプル記事の段落あり | HOLD。公式RSSの利用条件、カテゴリ分け、本文閲覧を別途確認。[公式RSS案内](https://www.washingtonexaminer.com/rss-page/) |

| 政府機関 | Actionsで確認した結果 |
|---|---|
| Federal Reserve | RSS20件、記事ページの段落取得。収集対象 |
| Department of Justice | 元のニュースRSSに予定イベントが混在したため、`/opa/pr/` に限定。1件と記事ページの段落取得。収集対象 |
| Bureau of Labor Statistics | `robots.txt` が403。自動取得保留 |
| Bureau of Economic Analysis | 旧URLは別ホストへの転送。公表済みの転送先フィードもrobots制限。自動取得保留 |
| FDA | プレスリリース候補と公式案内のMedWatchフィードはともにActionsで404。別の公式配信を調査する |
| その他の指示書掲載機関 | 今回は未測定。Federal Register/GovInfo、Congress.govなどの正式なAPI・RSSから順次検証する |

2回目の候補保存ジョブで、対象日付とDOJの記事種別を絞った結果、重複除外後の候補は2件だった。編集方針の約6件を安定して確保するには対象追加と反復測定が必要。 [候補ストアの検証結果](https://github.com/america-watch/America-Watch/blob/data/awne-development/candidates.json)

## Pass 2・3　構成と実装

1. GitHub Actionsの収集処理が、公開RSSを媒体単位で取得する。タイムアウトと一時障害に再試行の上限を設け、robots制限、HTTP 403/429、アクセス制限のある経路は記録して後続へ進む。保存するのはURL、日時、見出し、媒体、分類、未検証状態。追跡クエリとフラグメントを除き、直近3日間に絞る。開発用データブランチが前回の候補を保持する。
2. ChatGPTは候補を比較し、本文と一次資料を読み、確認済みの事実を日本語の記事にする。原典名・日付・HTTPS URL、確認日時、安定した話題IDを付け、HTMLとJSONを原稿として保存する。候補メタデータやHTMLの検査だけで出典確認とは扱わない。
3. 入稿処理は公開索引・ファイル履歴・キュー・配信台帳を照合する。出典を含む構文・メタデータをAWPEと同じ関数で検証し、入稿履歴をJSTで数え、1回2件・1日12件までを同一Gitコミットにまとめる。競合した場合は非強制更新が拒否され、元の原稿を保持し、最新のキューから再準備できる。
4. 本番では、原稿の受け渡し用ブランチとActionsによる検証・入稿が第一候補。編集タスクのコンテキストで受け渡し試験に合格することが前提。現行の実験ワークフローは開発ブランチへのpushに限って動き、本番キューを更新するジョブは登録していない。

GitHub公開リポジトリの標準Actions、Python標準ライブラリ、公開配信を使用し、追加有料APIは使わなかった。既存のChatGPT利用とAPI課金は別で、無料のLLM API利用は前提にしていない。Zero-Touchでの編集は本番確認までHOLD。

## Pass 4　検証・未解決事項

- 実ランナーで取得可否、候補の保存、2ファイルの同一コミットを確認。最初の開発実行はテストファイルが揃う前の起動で0件となり失敗。その後テストと合わせて再実行した。 [初回失敗](https://github.com/america-watch/America-Watch/actions/runs/47279407250) · [取得・保存・受け渡し成功](https://github.com/america-watch/America-Watch/actions/runs/47279732365)
- 自動テストでURL重複・期限切れ、媒体のタイムアウト、無効なJSON/OGP、出典なし、入稿上限、同一コミット、二重処理、競合後の復旧を確認する。投稿用Buffer APIの試験は対象外。
- 次は候補の出所を拡張し、実際の定期タスクが隔離した原稿の受け渡しまで完了することを確認する。人間の介入なしの連続3回と、その後7日間の観測は本番承認後に開始する。記事不足による0件と、取得・入稿・配信障害を区別して記録する。

## 追加検証　原稿受信と収集先の拡張

- Actionsの `intake-rehearsal` ジョブを追加した。入力は `awne/editor-rehearsal` の `drafts/<日付-slug>/`、出力は `awne/validated-rehearsal`。開始時に本番のmain・キュー・配信台帳を読み、既出記事と上限を照合する。本番キューは更新せず、合成原稿は公開ルートに入らない。
- 合成原稿のJSON/HTMLを受け取り、AWPE互換の形式で隔離先に1コミットとして反映した。次の実行では同じ原稿が `duplicate_story` となり、再入稿を行わなかった。 [初回入稿の検証](https://github.com/america-watch/America-Watch/actions/runs/47280919754) · [再実行の検証](https://github.com/america-watch/America-Watch/actions/runs/47281057123)
- Federal Registerの公開APIを追加した。Actionsで最終規則25件を取得し、期限切れを除いた全候補は18件（Federal Register 16件、FRBと司法省が各1件）。日付だけの資料は公開時刻不明と記録し、すべて未検証の候補として扱う。Federal Registerの候補は公文書監視BOTとの重複確認を要する。 [候補ストア](https://github.com/america-watch/America-Watch/blob/data/awne-development/candidates.json)
- 国務省、HHS、SEC、労働省の追加経路はこのランナーからのrobots取得で403。GAOは開発時の試験対象とし、恒常収集から外している。アクセス制限を回避せず、公式の別経路を調査する。
- 合成原稿は今回の受け渡し実証用。定期タスクの接続と、日本語の記事作成・出典検証を含む一連の自動運用は別に判定する。

- 既存の編集タスクと分けて、候補取得と隔離ブランチへのマーカー保存だけを試す一回限りのChatGPTタスクを登録した。確認時点では実行記録とマーカーの双方が未確認のため、定期実行環境からの受け渡しはHOLD。

### 定期実行環境からの確認

- 独立したChatGPTタスクで、GitHubコネクタによる候補18件の取得、隔離ブランチへの検証マーカー書き込み、同一内容の読み戻しに成功した。これにより、定期実行環境でのGitHub接続と単一ファイル受け渡しを確認した。 [書き込みコミット](https://github.com/america-watch/America-Watch/commit/f753e5eafbde7f227ed66a4c7f0c79a13ad2e4ad)
- `awne/editor-rehearsal` の `drafts/**` を更新すると、隔離入稿ジョブを起動するようにした。開発ブランチから同ブランチへCI設定を反映したときの実行で、このブランチから入稿ジョブが成功し、収集や本番配信が起動しないことを確認した。 [ブランチ起点の実行結果](https://github.com/america-watch/America-Watch/actions/runs/47281894631)
- 既出の候補を除くため、公開済み独立記事の出典URLと突合する。連邦官報HTMLと公式PDFのURLが違っていても、同一の文書番号なら同じ資料として扱う。未調査のアーカイブ出典や、別資料を使った同一話題の判断は編集工程に残る。
- 次の試験は、定期実行環境が実際に候補と公式原文を読み、検証用の日本語HTMLとJSONを一括で隔離ブランチに保存するところまで。候補はFRBのFedNow最終規則。定期実行の結果とActionsの隔離入稿結果がそろうまで、完全自動化はHOLD。

### 実原稿の隔離テスト

- 定期タスクがFRBのFedNow発表と最終規則を実際に読み、日本語原稿を2ファイルの同一コミットで保存した。Actionsが自動起動し、本番の索引・キュー・台帳を読みながら隔離キューに反映した。 [原稿](https://github.com/america-watch/America-Watch/commit/286394dcff29ff5e25b36920478149248b0ce3ed) · [Actions](https://github.com/america-watch/America-Watch/actions/runs/47282241553)
- 2回目の試験では、`awne/editor-rehearsal:editorial/<slug>.json` に `{"article": {...}, "html": "..."}` を保存する。Actionsが一時ディレクトリで展開し、既存の入力検証へ渡す。編集側は毎回のtree SHA取得・2ファイルの別々の書き込みが不要。保存後に検証が失敗しても元の単一ファイルが残る。
- 最新の原稿なしテストを含む単体試験は9件。壊れた転送ファイルを隔離したうえで他の原稿を展開・入稿できることを含む。本番有効化・本番キューへの書き込みはレビュー承認待ち。

- 第2回では、定期タスクがUSPSの国際郵便マニュアル改定を官報HTMLで確認し、単一JSONを保存・読み戻した。公式PDFは取得できず、確認済みのHTMLのみを出典とした。ActionsはJSONを展開・検証して隔離キューに1件追加し、既存の隔離原稿は重複として除外した。 [原稿](https://github.com/america-watch/America-Watch/commit/cb29bd6f8431b7cd4c03b8f1ff943b31a1eb58ae) · [Actions](https://github.com/america-watch/America-Watch/actions/runs/47283315069)

### 本番切替レビュー

1. 隔離試験3回分の原文、原稿コミット、Actionsの受理結果を照合する。定期試験の予定時刻と実際の開始時刻の差も記録する。
2. 本番向けの編集入力には専用参照を使用し、隔離試験の原稿・参照を入力対象から除外する。書き込み権限は検証・入稿ジョブに限定する。既存公開記事の原典、公文書監視結果、キュー、台帳に重複がないことを確認する。
3. 承認後に、旧入稿経路を停止または切り替えたことを確認してから新経路を有効化する。異常時は新入稿ジョブを停止し、原稿を保持して既存入稿経路に戻す。
4. 承認後の最初の3回は候補取得、原文確認、入稿、サイト公開、X送信をそれぞれ記録する。その後7日間、媒体ごとの取得率、入稿・配信成功率、重複、未確認出典、HOLD理由を確認する。今回の隔離試験は本番3連続成功には含めない。

- 第3回では米司法省の発表と司法長官覚書の1ページ目を照合し、単一JSONの読み戻しと隔離キューへの1件追加に成功した。既存の合成原稿・FedNow・USPSの3件は重複として除外された。3回の隔離成功を確認した。 [原稿](https://github.com/america-watch/America-Watch/commit/ae0095778c0678162009cdc041453ee95d0c0f4f) · [Actions](https://github.com/america-watch/America-Watch/actions/runs/47284657576)

### 本番レビュー用の実装

- `.github/workflows/awne.yml` が本番用。既定の `awne/production.json` では収集・入稿とも `false`。main以外からの本番実行は拒否する。承認による有効化まで、候補や本番キューへの書き込みは発生しない。
- 有効化後、収集は毎時07分に `data/awne` の候補メタデータを更新する。入稿は毎時23分・53分に `awne/editorial-inbox` の単一JSONを読み、最新の公開記事、AWPEキュー、台帳で検査して `awpe/queue` に書く。AWPEは既存スケジュールのまま後続処理を担当する。定期実行はGitHub側で遅延することがある。
- 本番入力は専用ブランチに限定する。隔離用原稿は別ブランチに置き、隔離試験の表示がある原稿は本番経路でも拒否する。旧編集タスクの直接入稿を新しい受け渡し先へ変更してから入稿を有効にする。
- 旧タスクの変更、収集・入稿の有効化は別の承認対象。切替の段取りは、未使用の本番受け渡しブランチの準備、現在の定期タスクのスナップショット保存、収集の有効化、候補の正常取得確認、旧タスクの受け渡し先変更・読み戻し、最後に入稿の有効化。障害時は入稿フラグを戻してから旧プロンプトを復元する。
