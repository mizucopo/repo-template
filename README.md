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

## 文書索引

- [テンプレートの導入・更新](docs/repo-template/usage.md)
  - [Copier の回答と組み合わせ](docs/repo-template/copier-options.md)
  - [共通ポリシーの導入と検査](docs/repo-template-policy-trust.md)
  - [公開方式・採番・再試行](docs/repo-template/releases.md)
- 生成先で使う文書の原本
  - 開発環境を整える
    - [Python のセットアップと検査](template/.codex/languages/%7B%25%20if%20use_python%20%25%7Dpython.md%7B%25%20endif%20%25%7D.jinja)
    - [Rust・Node の共通設定と製品設定](template/docs/%7B%25%20if%20use_rust%20or%20use_chrome_extension%20or%20use_tauri%20%25%7Dlanguage-configuration.md%7B%25%20endif%20%25%7D.jinja)
      - [Rust のセットアップと検査](template/.codex/languages/%7B%25%20if%20use_rust%20or%20use_tauri%20%25%7Drust.md%7B%25%20endif%20%25%7D.jinja)
      - [TypeScript のセットアップと検査](template/.codex/languages/%7B%25%20if%20use_chrome_extension%20or%20use_tauri%20%25%7Dtypescript.md%7B%25%20endif%20%25%7D.jinja)
  - アプリを実装する
    - [Chrome 拡張のコンテンツスクリプト](template/docs/%7B%25%20if%20use_chrome_extension%20%25%7Dchrome-content-scripts.md%7B%25%20endif%20%25%7D)
    - Tauri
      - [GUI 部品](template/docs/%7B%25%20if%20use_tauri%20%25%7Dtauri-gui.md%7B%25%20endif%20%25%7D)
      - [認証情報の保管](template/docs/%7B%25%20if%20use_tauri%20%25%7Dtauri-credentials.md%7B%25%20endif%20%25%7D.jinja)
  - 品質を確認する
    - [Bandit と cargo-audit](template/docs/%7B%25%20if%20use_python%20or%20use_rust%20or%20use_tauri%20%25%7Dsecurity-checks.md%7B%25%20endif%20%25%7D.jinja)
    - [Docker のビルド入力と検査](template/docs/%7B%25%20if%20use_docker%20%25%7Ddocker-build-context.md%7B%25%20endif%20%25%7D.jinja)
    - [Rust・Tauri の品質と配布設定](template/docs/%7B%25%20if%20use_rust%20or%20use_tauri%20%25%7Dnative-distribution-configuration.md%7B%25%20endif%20%25%7D.jinja)
      - [ネイティブ PR 検証とフック](template/docs/%7B%25%20if%20use_rust%20or%20use_tauri%20%25%7Dnative-pr-checks.md%7B%25%20endif%20%25%7D.jinja)
    - [Python 用 Linux Runner の手動試験](template/docs/%7B%25%20if%20use_python%20and%20linux_runner_trial%20%21%3D%20%27disabled%27%20%25%7Dlinux-runner-trial.md%7B%25%20endif%20%25%7D)
  - 変更を管理する
    - [Issue の管理](template/docs/agents/issue-tracker.md)
      - [Issue と PR のラベル](template/docs/agents/triage-labels.md)
    - [用語と設計の参照先](template/docs/agents/domain.md)
    - [README と詳細文書の書き方](template/docs/agents/readme.md)
    - [コミット](template/docs/agents/commits.md)
    - [PR の進め方と公開方針](template/CONTRIBUTING.md.jinja)
      - [既存コミットからの PR 作成](template/docs/agents/create-pr.md)
      - [PR 本文のひな形](template/.github/pull_request_template.md.jinja)
      - [必須 CI と Codex レビュー](template/docs/agents/codex-review.md)
  - [公開の設定と復旧](template/docs/%7B%25%20if%20release_type%20%21%3D%20%27none%27%20%25%7Drelease.md%7B%25%20endif%20%25%7D.jinja)
    - [Tauri の更新画面と ZIP の保存](template/docs/%7B%25%20if%20release_type%20%3D%3D%20%27tauri%27%20%25%7Dtauri-updater.md%7B%25%20endif%20%25%7D.jinja)
    - [Homebrew Tap への通知](template/docs/%7B%25%20if%20release_type%20%3D%3D%20%27tauri%27%20and%20homebrew_tap_repository%20%25%7Dhomebrew-tap-notification.md%7B%25%20endif%20%25%7D.jinja)
  - [MIT ライセンス](template/%7B%25%20if%20use_mit_license%20%25%7DLICENSE%7B%25%20endif%20%25%7D.jinja)
  - [エージェントの作業指針](template/AGENTS.md.jinja)
  - [Codex スキルの選び方](template/docs/agents/skills.md)
    - [Copier のローカル適用](template/.agents/skills/mz-apply-copier-template/SKILL.md)
    - [コミットのみ](template/.agents/skills/mz-commit/SKILL.md)
    - [PR 作成のみ](template/.agents/skills/mz-create-pr/SKILL.md)
    - [PR のリリース分類と完了確認](template/.agents/skills/mz-create-pr/references/release-classification.md)
    - [実装からレビューまで](template/.agents/skills/mzz-finish-pr/SKILL.md)
      - [差分の確認](template/.agents/skills/mzz-finish-pr/references/candidate-review.md)
      - [PR 情報の更新](template/.agents/skills/mzz-finish-pr/references/pr-metadata.md)
      - [レビュー指摘への対応](template/.agents/skills/mzz-finish-pr/references/github-review-cycle.md)
    - [Copier の定例更新](template/.agents/skills/mzz-apply-copier-pr/SKILL.md)
      - [レビュー指摘の Issue 化](template/.agents/skills/mzz-apply-copier-pr/references/review-issue-cycle.md)
- テンプレート自体を開発する
  - [作業の入口](AGENTS.md)
  - [用語と公開方針](CONTEXT.md)
  - [テストと CI](docs/repo-template/testing.md)

生成先の文書は Copier の回答に応じて変わります。原本内の相対リンクは生成後の配置に対応します。
