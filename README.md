# リポジトリテンプレート

個人で GitHub リポジトリを管理する人向けの Copier テンプレートです。Python、Rust、Chrome 拡張、Tauri、Docker の構成に合わせて、ひな形や同一リポジトリ内の PR 用 CI を生成・更新できます。自動公開は任意です。

## 新しく作る

Git と [Copier](https://copier.readthedocs.io/en/stable/#installation)（[CI](.github/workflows/template-quality-checks.yml) では 9.17.1）を用意し、GitHub に SSH 接続できる環境で実行します。uv があれば `uv tool install copier` で導入できます。

```sh
copier copy --vcs-ref HEAD git@github.com:mizucopo/repo-template.git ./my-project
cd my-project
git init -b main
git status --short
```

質問で `project_name` と必要な構成を選びます。生成先に回答と更新元を記録した `.copier-answers.yml`、`AGENTS.md`、`.github/workflows/` があることを確認し、[構成別の品質チェック](docs/repo-template/usage.md#使用ツールと実行コマンド)を実行して回答を含む生成ファイルをコミットします。

| 構成 | 有効にする回答 | 主な生成物 |
| --- | --- | --- |
| Python | `use_python` | `pyproject.toml`、uv・Ruff・mypy・pytest の設定 |
| Rust CLI | `use_rust` | `Cargo.toml`、ツールチェーン、実行ファイルのひな形 |
| Chrome 拡張 | `use_chrome_extension` | Manifest V3 と TypeScript のひな形 |
| Tauri | `use_tauri` | 画面側と `src-tauri/` のアプリのひな形 |
| Docker | `use_docker` | 共通の `.dockerignore` と AMD64・ARM64 のビルド検査。ルートの `Dockerfile` は自分で用意 |

Chrome 拡張と Tauri は併用できません。[回答の既定値と組み合わせ](docs/repo-template/copier-options.md)を確認してください。既存のプロジェクトには[初回導入の手順](docs/repo-template/usage.md#既存プロジェクトへの初回導入)があります。

## 導入済みのプロジェクトを更新する

[旧版で先に確認すること](docs/repo-template/usage.md#旧版で先に確認すること)と更新元を確認し、未コミットの変更がない作業ブランチでプロジェクトのルートから実行します。`--trust` は信頼できるテンプレートに限って使います。

```sh
copier update --trust --defaults --vcs-ref HEAD
git status --short
git diff
```

[更新差分](docs/repo-template/usage.md#更新差分を確認する)を確認し、競合を解消して品質チェックと PR レビューに進みます。公開リポジトリでは導入・更新のマージ前に、`repo-template-policy-target.yml` で `pull_request_target` を実行できるよう[共通ポリシーの起動条件](docs/repo-template-policy-trust.md#導入更新後の確認)を確認してください。

## 詳しい手順

- [利用ガイド](docs/repo-template/usage.md) — 回答の変更、移行、生成後の操作
- [リリースガイド](docs/repo-template/releases.md) — 採番、配布、失敗時の再試行
- [テンプレートの検証](docs/repo-template/testing.md) — テンプレート自体の編集先、テスト、CI
