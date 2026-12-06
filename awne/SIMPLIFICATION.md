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
- 次段階では、原稿保存イベントから信頼済みmainワークフローを起動し、受付・公開準備・送信を同じ排他制御下で進める。編集ブランチの任意スクリプトを実行しない。イベント取りこぼしは毎時1回の回復処理で拾い、6配信枠の送信トリガーは維持する。このPRではAWNE定期受付の頻度のみ削減する。AWPEの送信時刻と回復スケジュールは別レビュー。
- 候補収集失敗の6経路には公式の別フィード・API・発表一覧を調査し、安定した経路だけを採用する。保留9経路は媒体ごとの利用条件を再調査し、取得制限を回避しない。新規採用候補はPR #4のActions実測と照合する。
- Git更新の削減は、集計・確認結果などまとめて保存できる更新から行う。送信前のin_flightとAPI使用量の記録を維持し、結果不明の原稿を再送しない。Bufferの共有枠が不明な場合の保留解除は、公式ヘッダーの実測と障害テスト後に判断する。

## Pass 4 — 検証と切替

従来の入稿・公開順・重複・Pages遅延・Buffer異常・API上限・途中停止のテストに、競合時の中断、一時障害の単回再試行、push結果不明でも同一コミットが到達している場合、処理済み原稿の未展開を追加。ActionsではPRの読み取り専用ジョブで検証する。

このPRはレビュー用で、イベント連動・頻度削減・本番切替はHOLD。既存本番ワークフローを変更する場合は、将来の移行PRをrevertし、切替前のスケジュールと編集指示を復元する。公開サイトのコミットや配信台帳を古い時点へ強制的に巻き戻さない。

### 入稿イベントの隔離試験

GitHubコネクタの create_file で隔離ブランチ awne/intake-event-rehearsal に合成マーカーを保存したコミット c340f9a6495ce225278e016e40020c0e5254cb57 が、読み取り専用Actions 47689178978 を push イベントで起動した。別途、一時リポジトリで受付を再実行してもキュー先端が動かず再入稿しないことを検証した。本番ブランチ上でのイベント中継、定期回復スケジュールの変更、実配信は未検証。

回復試験では一時リポジトリの入稿箱に追加原稿を保存し、イベント受付を起動しない状態でキュー先端が変化しないことを確認。その後、定期実行と同じ受付関数を起動し、JSONとHTMLがキューへ追加されることを確認した。GitHub上で前回検証したのは保存イベントの発火までで、本番のイベント中継は引き続き検証対象。

### 保存イベントから本番コードへの受付案

PRのAWNEに workflow_run の受信を追加した。切替時には awne/templates/editorial-inbox-event.yml を入稿箱ブランチの .github/workflows/awne-editorial-inbox.yml として配置し、リポジトリ変数 AWNE_INBOX_EVENTS_ENABLED を true に設定する。信号側は権限なし・チェックアウトなしで、原稿へのアクセスや書き込みを行わない。受信側は同一リポジトリの指定ブランチ・指定ワークフローファイルからの成功したpush実行だけを受け付け、mainをチェックアウトして既存受付経路を使う。送信フローは現行の定期実行で処理する。本番受付を有効にする変数と入稿箱の本番通知は未設定。中継の実測は後述。無効化は変数を false にする。定期受付はその間も維持する。

受信条件の検証ではGitHub APIの実行 47689178978 のデータを採取し、PRの if 条件をローカルで12ケース照合した。想定の本番通知と定期・手動の回復経路を許可し、隔離通知、無効設定、異なるブランチ・ファイル・リポジトリ、失敗、異なる起動方法、非mainの受信側を拒否した。この判定試験ではGitHub Actionsによる workflow_run の配信自体は再現していない。受信ワークフローはデフォルトブランチに存在する必要があるため、本番での通し検証は切替承認後に行う。

同じ公開処理で確定した記事は、従来の1記事1回から、公開バッチ全体で1回の配信台帳更新にまとめた。2記事の隔離試験で、実際の台帳コミット数が2回から1回に減る構成であることと、両記事の状態が保存され、Buffer送信が発生しないことを確認した。送信前のin_flight、API使用量、送信結果の保存は従来どおり。

候補収集の公開日時・記事内容・収集エラー等に差がなく、前回保存から3時間未満なら、checked_at と fetched_at の変化だけを理由にデータブランチを更新しない。観測状況は毎回のActionsログに残し、変更がなくても3時間に達した次の実行で保存する。隔離Gitで、時刻のみ更新は同じ先端、収集エラーの変化・候補の除外・3時間経過は新規コミットになることを確認した。

## 取得保留6経路の代替確認

| 機関 | 別の公式経路と実測 | 判断 |
| --- | --- | --- |
| BLS | [公開データAPI](https://www.bls.gov/developers/)の失業率系列テストは収集器の robots 判定で保留 | 設定変更なし |
| BEA | [公表一覧](https://www.bea.gov/news/current-releases)と[郡別GDP・個人所得](https://www.bea.gov/news/2026/gdp-county-and-personal-income-county-2025)のHTMLを取得。[データAPI](https://apps.bea.gov/API/docs/index.htm)は登録IDが必要 | 公式HTMLを取得候補にする |
| HHS | [公式報道室](https://www.hhs.gov/press-room/index.html)と[司法省との共同発表](https://www.hhs.gov/press-room/doj-hhs-announce-temporary-schedule-i-controls-enhanced-7-oh-related-opioids.html)のHTMLを取得 | 公式HTMLを取得候補にする |
| DOL | [公式ニュース一覧](https://www.dol.gov/newsroom/releases)は403。[Federal Register API](https://www.federalregister.gov/developers/documentation/api/v1)のDOL規則クエリは3件取得 | 既存Federal Register経路を規則情報に活用 |
| 国務省 | 試した広報経路は robots.txt の確認が403 | 保留 |
| SEC | [EDGARデータAPI案内](https://data.sec.gov/)のHTMLを取得。提出書類のデータ経路で、広報フィードの代替としては未確認 | 保留 |

BEAとHHSのHTML取得は開発環境の実測。GitHub Actionsでの定期取得や候補抽出は未検証で、収集設定には追加していない。

追加判断として、BEAのみ公式発表一覧を収集設定に採用。リンクは同じ公式ホスト内の発表に限定し、1回につき先頭4本だけ取得する。公開日は日付精度で記録し、従来の候補の鮮度判定と編集時の原文確認を適用する。HHSの追加試験は終了し、HHSは収集保留のまま。

### 定期受付の変更候補

- AWNEは毎時07分に候補収集と回復受付を起動する。従来の23分・53分の定期受付を削除する。受信イベントと手動受付の入口を維持し、すべての受付を同一の排他グループで実行する。
- 設定上の定期受付は1日72回から24回へ減る。候補収集の定期実行は1日24回のまま。入稿イベントによる追加受付と実際の起動遅延はこの数字に含まない。
- イベントが届かない場合、次の毎時07分の受付が原稿を回収する。GitHubの定期実行は遅延しうるため、入稿から回収まで60分以内を保証しない。
- 本番移行時はイベント経路を有効化し、回復時刻と受付台帳を監視する。イベント経路が利用できない場合は切替を保留する。切戻しでは 23,53 * * * * を復元する。
- この変更はAWPEのスケジュールに触れない。日本時間の6配信枠を厳密に適用する制御はPR #4側でレビューする。本PRのイベント受付後の送信連携は引き続き定期AWPEを使う。

保存から受付の通し試験は、隔離ブランチでGitHubコネクタによる合成原稿の保存から実施した。コミット f633180e1803034449908b8ada815954088e5e8d の push が実行 47693243419 を起動し、ランナー内の一時Gitリモートへ実運用と同じ受付関数で1件を登録した。JSON・HTMLの内容一致と再実行時のキュー先端不変を確認。隔離試験では push から受付を直接呼び出しているため、既定ブランチ上の workflow_run は後述の検証専用ワークフローで別途確認した。

### 本番入稿箱から main への中継実測

検証専用 PR #7 を main に反映し、実際の入稿箱に検証マーカーを保存した。保存コミットは `94a8f5c4b66f18e654192fded67ee3e292a2199a`。[送信側の push 実行](https://github.com/america-watch/America-Watch/actions/runs/47693768874) と [main 側の workflow_run 実行](https://github.com/america-watch/America-Watch/actions/runs/47693785826) はともに成功。main 側で同一コミットのマーカーを読み戻し、本番と同じ受付関数を使う隔離テストで1件の受付を確認した。

中継は GO。実原稿を本番キューへ登録する経路の有効化は切替承認待ち。検証マーカーは editorial/probes 配下にあり、本番受付は editorial 直下の JSON を対象とする。この試験による公開・Buffer送信・X投稿はゼロ。

切替時は、承認後に本PRを反映し、入稿箱へ本番通知のテンプレートを配置してから AWNE_INBOX_EVENTS_ENABLED を true にする。次の通常入稿で通知実行と受付実行を照合し、キューの追加が1回であることを確認する。障害時は変数を false にし、必要に応じて本PRを revert して旧定期受付を復元する。
