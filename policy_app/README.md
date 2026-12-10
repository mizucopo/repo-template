# Repository Template Policy の GitHub App

公開リポジトリのPRを、PR内の通知ワークフローに依存せず検査するパイロットです。AppはPRのイベントを受信し、信頼済みベースの既存チェッカーで検査した結果を、GitHubが作成したテスト用マージコミットに記録します。設計と試行の完了条件は [Issue #309](https://github.com/mizucopo/repo-template/issues/309) を参照してください。

## ローカルで代表PRを確認する

Python 3.14、Git、Docker を使います。リポジトリのルートで実行してください。

```sh
docker build -t repo-template-policy-worker:local policy_app
python -m unittest discover -s template_tests -p 'test_policy_app.py'
python -m policy_app verify-public mizucopo/stockvalue-exporter 151 --image repo-template-policy-worker:local
python -m policy_app verify-public mizucopo/stockvalue-exporter 152 --image repo-template-policy-worker:local
```

`verify-public` は公開情報を読み取り、PR番号とベース・ヘッド・マージ候補のSHAを表示します。終了コードはポリシー通過が `0`、拒否が `1`、候補の取得や検査が完了しなかった場合が `2` です。#151 は通過、通知定義を削除した #152 は拒否が期待値です。

## 代表リポジトリでサービスを試行する

1. 実行ホストに Python 3.14、Git、OpenSSL、ローカルDockerを用意します。監視できるプロセス管理下でコントローラを動かし、永続ディスクにSQLiteを置きます。HTTPSのリバースプロキシから `POST /webhook` をサービスのループバックポートに転送します。プロキシの受信サイズは2 MiBまでとし、接続数とリクエスト時間を制限します。
2. 専用GitHub Appを登録し、`Contents: Read-only`、`Pull requests: Read-only`、`Checks: Read and write` を付与します。Webhook URL にHTTPSの受信先を設定し、Pull request と Push のイベントを選択します。インストール先は `stockvalue-exporter` のみに絞ります。App秘密鍵とWebhookシークレットは実行ホストのシークレット管理から、サービスの実行ユーザーだけが読めるファイルとして渡します。[GitHub Appの登録](https://docs.github.com/en/apps/creating-github-apps/registering-a-github-app/registering-a-github-app)
3. 対象のJSONファイルに `repository`、`repository_id`、`installation_id` を持つオブジェクトを配列で記載します。試行先では `repository` は `mizucopo/stockvalue-exporter`、`repository_id` は `763882393` です。`installation_id` には GitHub のインストールID（App IDとは別）を指定します。

   ```sh
   python -m policy_app serve \
     --app-id "$POLICY_APP_ID" \
     --private-key "$POLICY_APP_KEY_FILE" \
     --webhook-secret "$POLICY_APP_SECRET_FILE" \
     --targets "$POLICY_APP_TARGETS_FILE" \
     --database "$POLICY_APP_STATE_DIR/queue.sqlite" \
     --image repo-template-policy-worker:local
   ```

4. GitHubのWebhook配信履歴と、PR画面に表示される `Repository Template Policy (App)` の送信元、対象SHA、結果を照合します。代表の試行は結果表示までです。フォークの実配信と必須チェック化は [Issue #309](https://github.com/mizucopo/repo-template/issues/309) の手順で確認します。

コントローラは公開Gitオブジェクトを取得し、Appの認証と結果投稿を担当します。検査は読み取り専用のマウントを使う非rootコンテナ内で行います。コンテナのネットワークは無効で、Appの認証情報はコントローラだけが保持します。署名済み本文と配信IDを使って配信を重複排除します。起動時と既定で5分ごとに、オープンPRを照合します。サービスログのキュー件数・再試行件数・最終照合時刻を監視し、GitHubに未達の配信が記録されていれば必要に応じて再送します。
