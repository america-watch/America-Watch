# America Watch V2 開発監査・隔離試験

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
