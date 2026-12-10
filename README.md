# リポジトリテンプレート

Python、Rust、Chrome 拡張、Tauri、Docker 向けのスターターコードと共通設定を生成・更新する Copier テンプレートです。使う技術に合わせて、PR の品質チェックや自動公開を設定できます。

## 導入と更新

### 新しく作る

Copier を用意し、GitHub に SSH 接続できる環境で実行します。表示される質問に答えて、プロジェクト名と必要な機能を選びます。

```sh
copier copy --vcs-ref HEAD git@github.com:mizucopo/repo-template.git ./my-project
```

生成後は Git リポジトリを初期化し、`.copier-answers.yml` を含む生成ファイルをコミットします。

### 導入済みのプロジェクトを更新する

プロジェクトのルートで、未コミットの変更がない作業ブランチから実行します。生成された差分を確認し、競合を解消してからテストと PR レビューに進みます。

```sh
copier update --trust --defaults --vcs-ref HEAD
```

Copier を初めて既存プロジェクトに導入する場合は、[既存プロジェクトへの初回導入](docs/repo-template/usage.md#既存プロジェクトへの初回導入)を参照してください。

## 選べる構成

| 用途 | Copier の回答 | 主な生成内容 |
| --- | --- | --- |
| Python | `use_python` | ソースのひな形、uv、pytest、Ruff、mypy |
| Rust | `use_rust` | Cargo、Rust ツールチェーン、整形・lint・テスト |
| Chrome 拡張 | `use_chrome_extension` | Manifest V3、TypeScript、Vitest、配布用ビルド |
| Tauri | `use_tauri` | デスクトップアプリのひな形、フロントエンドと Rust の品質チェック |
| Docker | `use_docker` | `.dockerignore`、任意のビルド・起動検証 |

## 詳しい手順

- 初回導入と回答の変更は [利用ガイド](docs/repo-template/usage.md)
- 回答の意味、既定値、組み合わせの条件は [Copier 設定リファレンス](docs/repo-template/copier-options.md)
- バージョン管理、配布先、公開条件は [リリースガイド](docs/repo-template/releases.md)
- 共通設定の検査と構成の移行は [共通ポリシーの導入手順](docs/repo-template-policy-trust.md)
- テンプレートを変更する際のテストと CI は [テンプレートの検証](docs/repo-template/testing.md)
