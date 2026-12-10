# 利用ガイド

[README](../../README.md) に新規作成と通常更新のコマンドがあります。サポート対象は最新版のテンプレートです。入力する値は [Copier 設定リファレンス](copier-options.md) で確認してください。

## 既存プロジェクトへの初回導入

1. 既存プロジェクトのルートで、未コミットの変更がない作業ブランチを用意します。
2. 次のコマンドで作成・上書きされるファイルを確認します。

   ```sh
   copier copy --trust --overwrite --pretend --vcs-ref HEAD git@github.com:mizucopo/repo-template.git .
   ```

3. プレビューで選んだ回答を控え、同じ回答で `--pretend` を外して実行します。既存の製品コードを生成対象から除外する代わりに、製品固有の振る舞いを標準のディレクトリ構成に移します。
4. 差分と製品の動作を確認し、品質チェックを実行して PR でレビューします。

## 回答だけを変更する

導入済みのテンプレートのリビジョンを使うには、`--vcs-ref=:current:` と `-d OPTION=VALUE` を指定します。たとえば Python プロジェクトで Bandit を有効にするには、次を実行します。

```sh
copier update --trust --defaults --vcs-ref=:current: -d use_gh_actions_bandit=true
```

`copier update` は前回の生成結果を基点に、テンプレート側とプロジェクト側の変更をマージします。通常はこの更新コマンドを使います。`copier recopy` はテンプレートをコピーし直す操作です。

## 生成後に確認する

1. プロジェクト固有の依存やビルド設定を用意します。Docker を選んだ場合は `Dockerfile` も用意します。
2. 選んだ構成の品質チェックをローカルで実行します。Python は `uv run task check`、Chrome 拡張と Tauri は `npm run check` を使います。Rust のコマンドは生成先の `.codex/languages/rust.md` にあります。
3. 生成ファイルをコミットし、初回導入や更新の PR で CI の結果を確認します。CodeQL を選んだ場合は生成先の `docs/codeql.md` に従って GitHub 側の設定を切り替えます。公開を設定する場合は [リリースガイド](releases.md) を参照してください。

作業指示は `AGENTS.md`、プロジェクト固有の追記は `.codex/project.md`、言語別の指示は `.codex/languages/` にあります。適用の優先順位は `AGENTS.md` に記載しています。

## 生成先で読む文書

選択した機能に応じて、対応する文書が生成されます。

| 知りたいこと | 生成されたプロジェクト内のファイル |
| --- | --- |
| Python の構成・品質チェック・更新 | `.codex/languages/python.md` |
| Rust・Node のツールとプロジェクト固有設定 | `docs/language-configuration.md` |
| Docker ビルドコンテキストと品質チェック | `docs/docker-build-context.md` |
| ネイティブ PR 検証の対象・フック・移行 | `docs/native-pr-checks.md` |
| Rust・Tauri の品質チェックと配布 | `docs/native-distribution-configuration.md` |
| Tauri の認証情報保管・移行テスト | `docs/tauri-credentials.md` |
| Bandit・cargo-audit の設定と結果の確認 | `docs/security-checks.md` |
| CodeQL の言語設定と Default setup からの移行 | `docs/codeql.md` |
