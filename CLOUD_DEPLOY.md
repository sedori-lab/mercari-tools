# スマホ閲覧＆クラウド実行ガイド（GitHub Pages + GitHub Actions）

PCを起動しっぱなしにせず、**無料枠でスマホ閲覧＆クラウド定期監視**する構成です。

## 1. GitHub リポジトリにアップロード（初回だけ）
1. GitHub で新しいリポジトリを作成します（監視リストや通知履歴を他人に見せないため、**Private** 推奨。Pagesを無料公開したい場合は **Public** を選ぶか、ローカル画像・秘密情報が入っていないことを確認してください）。
2. **`mercari-tools` フォルダの中身** をそのままリポジトリのルートに配置してプッシュします。
   - `.gitignore` が入っているため、`.env`（秘密情報）は自動で除外されます。

## 2. スマホから閲覧する（GitHub Pages）
1. リポジトリの **Settings → Pages** を開く。
2. Source を **Deploy from a branch** → Branch を `main` / `/ (root)` に設定して **Save**。
3. 数十秒〜数分で公開URL（`https://<ユーザー名>.github.io/<リポジトリ名>/`）が発行されます。
4. スマホの Safari（iPhone）または Chrome（Android）で開き、**「ホーム画面に追加」** するとアプリのように使えます（`manifest.webmanifest` 対応済み）。

## 3. クラウドで自動監視する（GitHub Actions）
1. リポジトリの **Settings → Secrets and variables → Actions** を開く。
2. **New repository secret** から以下を登録します：
   - `DISCORD_WEBHOOK_URL`（DiscordのウェブフックURL）
   - （LINEを使う場合のみ）`LINE_CHANNEL_ACCESS_TOKEN` / `LINE_USER_ID`
3. **Actions** タブ → **Mercari Sedori Watcher** を有効化し、**Run workflow** で初回テスト実行します。
4. 以後は30分間隔で自動実行され、通知済みの商品IDは `seen_items.json` に自動保存されます。

## 注意点（クラウドIPの制限について）
- GitHub Actions などのデータセンターIPからメルカリへアクセスすると、環境によっては **403 / CAPTCHA / アクセス制限** が発生することがあります。
- その場合、`watcher.py` は回避せずに **安全停止（exit code 2）** します。クラウド側でブロックされる場合は、ローカルの **`run_watcher_once.bat` ＋ `register_task.ps1`**（自宅回線IP）に切り替えてください。
