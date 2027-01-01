# せどり帳（メルカリの仕入れ判断ツール）

メルカリで「安く買って、相場で売る」候補を探すための道具一式です。
**見るだけ**の道具で、購入・いいね・コメントなどの操作は一切しません。

- アプリ: https://sedori-lab.github.io/mercari-tools/
- ウィジェット用の小さい画面: https://sedori-lab.github.io/mercari-tools/widget.html

## 基準

```
利益 = 見込み売値 × 0.85 − 仕入価格 − 送料（750円 か 850円）
```

- 利益が **3,000円以上** のものだけを「基準クリア」とします。この基準は下げません。
- 仕入れは 4,999円以下、オークション形式と売り切れは対象外です。
- 小数は切り捨てて計算します（アプリ・拡張・チェックの3つとも同じ式）。

## 入っているもの

| もの | 何ができるか | どこで使う |
|---|---|---|
| アプリ（`index.html`） | 候補の一覧、検索リンクづくり、利益計算、新着チェックの結果 | スマホ・PC |
| ウィジェット（`widget.html` / `widget/scriptable.js`） | 基準クリアの件数・値下げ待ちの一番手・確認時刻 | スマホのホーム画面 |
| 新着チェック（`watcher.py`） | 見張る検索を定期的に見て、条件に合う新着を通知 | 家のPC（おすすめ）か GitHub |
| Chrome 拡張（`chrome-extension/`） | 商品ページに利益・必要な売値・注意点を表示 | PC の Chrome |

## スマホで使う

1. 上のアプリの URL を Safari（iPhone）か Chrome（Android）で開く
2. 共有ボタン →「ホーム画面に追加」。アプリのように全画面で開けます

画面は4つです。

- **候補**: 調べた商品と「あと何円安ければ基準クリアか」。自分で見つけた商品も追加できます（その端末だけに保存）
- **検索**: ブランドと品目を選ぶと、英字・カタカナ・略し方ごとの検索リンクを作ります。除外ワードは「キッズ」などを結果から外す専用の欄を使います（キーワード欄に `-キッズ` と入れると結果が0件になるため）
- **計算**: 仕入価格と売値から利益、仕入れの上限、必要な売値を出します
- **通知**: 新着チェックの結果。最後の確認から8時間以上たつと「要確認」の印が出ます

## ホーム画面のウィジェット

### iPhone

1. App Store で「Scriptable」（無料）を入れる
2. Scriptable で新しいスクリプトを作り、[`widget/scriptable.js`](widget/scriptable.js) の中身を全部貼り付ける
3. ホーム画面を長押し →「＋」→ Scriptable → 大きさを選んで置く
4. 置いたウィジェットを長押し →「ウィジェットを編集」→ Script に貼り付けたスクリプトを選ぶ

小・中・大とロック画面（長方形）に対応しています。電波がないときは前回の内容を出します。

### Android

- まずはアプリを「ホーム画面に追加」して、アイコンから開く方法が確実です
- Web ページをそのまま表示するウィジェットのアプリを使う場合は、`widget.html` の URL を指定してください。高さ200px未満では数字だけ、幅200px未満では文字を小さくして表示します
- 数字だけを自分で並べたいときは、ウィジェット作成アプリ **KWGT** の「テキスト」に次の式を書くと `widget.json` の値を表示できます（式の書き方は [KWGT の公式説明](https://docs.kustom.rocks/docs/reference/functions/wg/) のとおり。実機では未確認です）

| 表示したいもの | KWGT の式 |
|---|---|
| 基準クリアの件数 | `$wg("https://sedori-lab.github.io/mercari-tools/widget.json", json, ".candidates.qualified")$` |
| 値下げ待ちの件数 | `$wg("https://sedori-lab.github.io/mercari-tools/widget.json", json, ".candidates.waiting")$` |
| チェックの状態（正常 など） | `$wg("https://sedori-lab.github.io/mercari-tools/widget.json", json, ".check_message")$` |
| 1件目の商品名 | `$wg("https://sedori-lab.github.io/mercari-tools/widget.json", json, ".candidates.top[0].title")$` |
| 1件目の価格 | `$wg("https://sedori-lab.github.io/mercari-tools/widget.json", json, ".candidates.top[0].price")$` |

KWGT は取得した内容をしばらく保存するため、更新がすぐに反映されないことがあります。

## 新着チェック

検索ごとに「最初の回は今ある出品を覚えるだけ」で、2回目以降に増えた出品だけを調べます。
商品名に検索した言葉（ブランド名など）が入っていない出品は外します。メルカリの検索はゆるく一致した別の商品（別ブランドのTシャツなど）も返すためです。
商品名に子どものサイズ（80〜150）が書かれた出品も外します（「90s」「綿100%」などは外しません）。子ども服も扱う検索では `watchlist.json` に `"exclude_kids_sizes": false` と書きます。

あわせて、`cards.json` の **値下げ待ちの候補** の商品ページも毎回見に行き（見るだけ）、

- 価格が「仕入れの上限」まで下がったら、その時だけ通知します（同じ価格で何度も通知しません）
- 売り切れ・削除・オークションになった候補は、ウィジェットから外します
- アプリの候補には「調べた時 ○円 → 今 ○円」と最新の価格を出します

さらに1日1回、検索ごとに **売り切れた出品の価格**（売り切れ相場）を調べ、アプリの「見張り」画面に「売り切れ相場 ○円（○件・安い方〜高い方）」と出します。
相場（中央値）が見込み売値の85%より低いときは「想定売値が相場より高めです」と注意を出します。見込み売値を手で決めているので、それが高すぎないかを実際の数字で確かめるためです。

### 家のPCで動かす（おすすめ）

1. `setup_watcher.bat` をダブルクリック（必要なものを入れて、サイトに接続せずに動作を確かめます）
2. 通知を受け取るなら `config.example.env` を `.env` という名前でコピーし、`DISCORD_WEBHOOK_URL` を書く
3. 30分おきに自動で動かす: PowerShell で `powershell -ExecutionPolicy Bypass -File .\register_task.ps1`
4. スマホのアプリとウィジェットにも結果を出したいときは、`.env` に `PUSH_RESULTS=1` と書く（結果を GitHub に送ります）

Windows では標準の Microsoft Edge を使うので、ブラウザの追加ダウンロードは不要です。
止めるときは `register_task.ps1 -Unregister` です。

### GitHub で動かす

`.github/workflows/mercari_watcher.yml` は、今は **手動で動かすときだけ** 使います（30分おきの予約は止めてあります）。理由は次の2点です。

- **海外のサーバーからだと価格がドル表示になる**: GitHub のサーバーは米国にあり、メルカリは価格を US$ で表示します。チェックは円の価格が読めないときに「ドルで表示されています」と失敗を知らせ、誤った計算はしません（詳しくは [docs/改善ログ.md](docs/改善ログ.md)）
- **予約どおりには動かない**: GitHub の定期実行は混雑時に遅れたり飛ばされたりします（実際に 1/1 は約18時間で3回だけでした）

このため、見張りは家のPCで動かしてください。予約を戻すときは、ファイル内の `schedule:` のコメントを外します。

### 通知の設定

- Discord: サーバー設定 → 連携サービス → ウェブフック で URL を作り、`.env`（家のPC）か GitHub の Settings → Secrets and variables → Actions の `DISCORD_WEBHOOK_URL`（GitHub）に入れる
- LINE: Messaging API の `LINE_CHANNEL_ACCESS_TOKEN` と `LINE_USER_ID` を同じように入れる（LINE Notify は 2025年3月に終了）

### 見張る検索を変える

`watchlist.json` を編集します（GitHub の画面から直接編集できます）。

| 項目 | 意味 |
|---|---|
| `name` | 表示名。これごとに「見た出品」を覚えるので、変えると初回扱いに戻ります |
| `url` | メルカリの検索 URL。アプリの「検索」画面で作ってコピーするのが確実です |
| `target_resale` | 見込み売値。利益の計算に使います |
| `shipping_cost` | 750 か 850 |
| `min_profit` | 3000（下げない） |
| `exclude_keywords` | 商品名にあれば外す言葉 |
| `require` | 商品名に必ず入っているべき言葉。`[["STUSSY", "ステューシー"], ["コーチ"]]` なら「STUSSY か ステューシー」かつ「コーチ」。書かなければ検索キーワードの単語を使います |
| `enabled` | `false` で一時停止 |

アクセス制限や確認画面（CAPTCHA）が出たら、回避せずにその回は止まります。検索の間は最低5秒（初期値12秒）あけます。

## Chrome 拡張

1. Chrome で `chrome://extensions` を開き、右上の「デベロッパー モード」をオン
2. 「パッケージ化されていない拡張機能を読み込む」→ `chrome-extension` フォルダを選ぶ

商品ページの右下に、仕入価格・必要な売値・注意点（売り切れ、オークション、着払い、状態、説明文の「破れ」「シミ」など）が出ます。
「シミなし」のような否定の書き方や、ページ下の関連商品の文字では警告しません。
見込み売値を入れて「候補にコピー」を押し、アプリの「自分で追加」の URL 欄に貼ると、そのまま候補に入ります。

## 開発する人へ

```
python -m unittest discover -s tests -v          # テスト（サイトには接続しない）
python watcher.py --mock-file mock_items.json --dry-run
python -m http.server 8765                       # http://localhost:8765/ でアプリを確認
```

- `tests/extension_fixture.html` は拡張の表示確認用のページです（商品ページの骨組みだけを再現）
- push すると「動作確認」ワークフローがテスト・JSON・JavaScript の文法を確かめます
- 変更の理由と根拠は [docs/改善ログ.md](docs/改善ログ.md) にまとめています
