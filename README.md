# メルカリせどり 一元ツールパッケージ（`mercari-tools`）

購入・いいね・コメント等の自動操作は一切行わず、**リサーチ効率化・判定補助・通知専用**でまとめた1フォルダ完結パッケージです。

## 構成
- `open_dashboard.bat` → **`index.html`（一元ツールハブ）** を開く
  - **#2 弱いタイトル検索**：英字・カタカナ・略称・ブランド単体のURL生成、SOLD相場切替、`watchlist.json` 書き出し
  - **#4 おすすめ候補カード**：Chrome拡張からコピーしたJSONを貼って管理（利益自動計算・フィルタ）
  - **#1・#5 導入＆定期実行**：手順チェックリスト
- `chrome-extension\` → **#1 商品ページ判定＆警告パネル（Chrome拡張）**
  - `chrome://extensions` → デベロッパーモードON → 「パッケージ化されていない拡張機能を読み込む」でこのフォルダを選択
  - 利益・目標上限・危険ワード（オークション/着払い/破損/滞留）表示＋「カードJSONコピー」
- `setup_watcher.bat` → **#5 新着通知ボット** の初期導入（Playwright導入＋安全なドライラン）
- `run_watcher_once.bat` → **#5** を1回実行（`.env` を自動で読み込み）
- `register_task.ps1` → Windowsタスクスケジューラに30分間隔で登録／解除
- `config.example.env` → `.env` にコピーして `DISCORD_WEBHOOK_URL` を設定
- `watchlist.json` → 監視リスト（`index.html` から上書き可能）
- `watcher.py` → 監視スクリプト本体（CAPTCHA/403/429検知時は回避せず即停止）

## 最短スタート手順
1. `open_dashboard.bat` をダブルクリック（すぐ使えます）。
2. Chrome拡張を入れる：`chrome://extensions` で `chrome-extension` フォルダを読み込み。
3. 新着通知を使う場合：`setup_watcher.bat` を実行 → `config.example.env` を `.env` にコピーして `DISCORD_WEBHOOK_URL` を記入 → 必要なら `register_task.ps1` で定期実行登録。

```powershell
# タスクスケジューラ登録（30分間隔）
powershell -ExecutionPolicy Bypass -File .\register_task.ps1

# 解除
powershell -ExecutionPolicy Bypass -File .\register_task.ps1 -Unregister
```
