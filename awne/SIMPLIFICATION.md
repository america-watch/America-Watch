# America Watch 簡素化 v1

## Pass 1 — 現状と保存

監査基準は 2026-12-06 の main 497dac175607af26cd75bd40fcfd1bf97eceadf7。新規ブランチ作成直前のリモートは19本。ローカルに全参照のGit bundleを作り、git bundle verifyで完全履歴として検証した。設定・資格情報は成果物に含めない。

| 分類 | ブランチ |
| --- | --- |
| 本番依存 | main、awne/editorial-inbox、awpe/queue、data/awne、data/awpe |
| 別レビュー | awne/source-first-rollout（PR #4） |
| 停止・保存後の整理候補 | awne-development、awne/editor-rehearsal、awne/next-slot-stock、awne/production-review、awne/rehearsal、awne/source-stock-rehearsal、awne/trend-first、awne/validated-rehearsal、awpe/publishing-engine、data/awne-development、dot/awpe-pages-propagation-retry、dot/awpe-trigger-on-awne-completion、fix/awne-intake-on-collection-schedule |

開発ワークフロー3件は AWNE development、AWNE Trend First rehearsal、AWNE public-source rehearsal。停止前に、ブランチ先端と試験記録の保存、未処理原稿の有無、他タスクからの参照を確認する。特に next-slot-stock は予備原稿を含む。削除・停止はこのPRの対象外。

AWNEは候補収集が毎時1回、入稿は収集時刻を含め毎時最大3回。AWPEは定刻毎時2回に加えてAWNE完了でも起動する。latest candidate store は18経路中3経路成功、28候補。民間7媒体とFDA・GAOは方針保留。BLS、BEA、State、HHS、SEC、DOLの6経路は取得制限が記録された。

## Pass 2 — 障害と今回の修正

送信台帳7件は sent 6件、unknown 1件。First Bancorpは初回送信試行後に一致する履歴がなく、BufferのAmerica Watch Xチャネルを読み取り専用で照合しても該当なし。同じ照合でFDAの缶入り野菜回収は 2026-12-06 12:48:56 JST の sent を確認。First Bancorpは再送や台帳変更を行わない。

AWPE実行 47602796452 の git_push_failed には根本原因を区別できるstderrがなかった。新コードは生のstderrやURLを出さず、競合、認証、リモートポリシー、一時障害、未分類の固定コードだけを出す。台帳pushが失敗した場合は、リモート上に同じコミットがあれば成功扱い。一時障害かつリモートが直前の親のままの場合に限り、非強制pushを1回再試行する。リモートの状態が不明か他の更新が入った場合は中断し、次回に最新状態から復旧する。外部送信の前の台帳保存は維持する。

## Pass 3 — 簡素化と移行設計

- キューまたは台帳に既に存在する原稿を、入稿箱から再展開する前に除外する。未処理の不正原稿は引き続きエラーとして記録する。
- 個別の受付要求向けに、AWNEの手動ディスパッチに intake モードを追加。収集を同時に行わない入口であり、ChatGPTの原稿保存イベントからの起動は別途検証する。
- 次段階では、原稿保存イベントから信頼済みmainワークフローを起動し、受付・公開準備・送信を同じ排他制御下で進める。編集ブランチの任意スクリプトを実行しない。イベント取りこぼしは毎時1回の回復処理で拾い、6配信枠の送信トリガーは維持する。現行定期頻度はこのPRでは変更しない。
- 候補収集失敗の6経路には公式の別フィード・API・発表一覧を調査し、安定した経路だけを採用する。保留9経路は媒体ごとの利用条件を再調査し、取得制限を回避しない。新規採用候補はPR #4のActions実測と照合する。
- Git更新の削減は、集計・確認結果などまとめて保存できる更新から行う。送信前のin_flightとAPI使用量の記録を維持し、結果不明の原稿を再送しない。Bufferの共有枠が不明な場合の保留解除は、公式ヘッダーの実測と障害テスト後に判断する。

## Pass 4 — 検証と切替

従来の入稿・公開順・重複・Pages遅延・Buffer異常・API上限・途中停止のテストに、競合時の中断、一時障害の単回再試行、push結果不明でも同一コミットが到達している場合、処理済み原稿の未展開を追加。ActionsではPRの読み取り専用ジョブで検証する。

このPRはレビュー用で、イベント連動・頻度削減・本番切替はHOLD。既存本番ワークフローを変更する場合は、将来の移行PRをrevertし、切替前のスケジュールと編集指示を復元する。公開サイトのコミットや配信台帳を古い時点へ強制的に巻き戻さない。

### 入稿イベントの隔離試験

GitHubコネクタの create_file で隔離ブランチ awne/intake-event-rehearsal に合成マーカーを保存したコミット c340f9a6495ce225278e016e40020c0e5254cb57 が、読み取り専用Actions 47689178978 を push イベントで起動した。別途、一時リポジトリで受付を再実行してもキュー先端が動かず再入稿しないことを検証した。本番ブランチ上でのイベント中継、定期回復スケジュールの変更、実配信は未検証。

回復試験では一時リポジトリの入稿箱に追加原稿を保存し、イベント受付を起動しない状態でキュー先端が変化しないことを確認。その後、定期実行と同じ受付関数を起動し、JSONとHTMLがキューへ追加されることを確認した。GitHub上で前回検証したのは保存イベントの発火までで、本番のイベント中継は引き続き検証対象。

### 保存イベントから本番コードへの受付案

PRのAWNEに workflow_run の受信を追加した。切替時には awne/templates/editorial-inbox-event.yml を入稿箱ブランチの .github/workflows/awne-editorial-inbox.yml として配置し、リポジトリ変数 AWNE_INBOX_EVENTS_ENABLED を true に設定する。信号側は権限なし・チェックアウトなしで、原稿へのアクセスや書き込みを行わない。受信側は同一リポジトリの指定ブランチ・指定ワークフローファイルからの成功したpush実行だけを受け付け、mainをチェックアウトして既存受付経路を使う。送信フローは現行の定期実行で処理する。本番の変数・入稿箱・mainへの変更は未実施で、イベントの実接続は未確認。無効化は変数を false にする。定期受付はその間も維持する。

受信条件の検証ではGitHub APIの実行 47689178978 のデータを採取し、PRの if 条件をローカルで12ケース照合した。想定の本番通知と定期・手動の回復経路を許可し、隔離通知、無効設定、異なるブランチ・ファイル・リポジトリ、失敗、異なる起動方法、非mainの受信側を拒否した。この判定試験ではGitHub Actionsによる workflow_run の配信自体は再現していない。受信ワークフローはデフォルトブランチに存在する必要があるため、本番での通し検証は切替承認後に行う。

同じ公開処理で確定した記事は、従来の1記事1回から、公開バッチ全体で1回の配信台帳更新にまとめた。2記事の隔離試験で、実際の台帳コミット数が2回から1回に減る構成であることと、両記事の状態が保存され、Buffer送信が発生しないことを確認した。送信前のin_flight、API使用量、送信結果の保存は従来どおり。
