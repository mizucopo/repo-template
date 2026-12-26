# リポジトリテンプレート

Python、Rust、Chrome 拡張、Tauri、Docker 向けのスターターコードと共通設定を生成・更新する Copier テンプレートです。個人所有リポジトリの同一リポジトリ内 PR を対象に、使う技術に合わせて品質チェックや自動公開を設定できます。

## 導入と更新

### 新しく作る

Copier を用意し、GitHub に SSH 接続できる環境で実行します。表示される質問に答えて、プロジェクト名と必要な機能を選びます。

```sh
copier copy --vcs-ref HEAD git@github.com:mizucopo/repo-template.git ./my-project
```

生成後は Git リポジトリを初期化し、`.copier-answers.yml` を含む生成ファイルをコミットします。

公開リポジトリでは、導入・更新のマージ前に [Actions の起動条件](docs/repo-template-policy-trust.md#導入更新後の確認) を確認してください。`repo-template-policy-target.yml` で `pull_request_target` を実行できる必要があります。

### 導入済みのプロジェクトを更新する

プロジェクトのルートで、未コミットの変更がない作業ブランチから実行します。生成された差分を確認し、競合を解消してからテストと PR レビューに進みます。

```sh
copier update --trust --defaults --vcs-ref HEAD
```

Copier を初めて既存プロジェクトに導入する場合は、[既存プロジェクトへの初回導入](docs/repo-template/usage.md#既存プロジェクトへの初回導入)を参照してください。

## 選べる構成

| 用途 | Copier の回答 | ひな形・基本設定 | 品質チェック | 配布用ビルド |
| --- | --- | --- | --- | --- |
| Python | `use_python` | ソースのひな形、依存関係管理 | リンター、コード整形、型チェック、テスト | — |
| Rust | `use_rust` | Rust プロジェクトのひな形、ツールチェーン、依存関係管理 | リンター、コード整形、テスト | 実行ファイル |
| Chrome 拡張 | `use_chrome_extension` | 拡張機能のひな形とマニフェスト、依存関係管理 | リンター、コード整形、型チェック、テスト | 拡張機能の配布用ファイル |
| Tauri | `use_tauri` | デスクトップアプリのひな形、画面側・Rust 側の依存関係管理 | リンター、コード整形、型チェック（画面側）、テスト | デスクトップアプリ |

[使用ツールと実行コマンド](docs/repo-template/usage.md#使用ツールと実行コマンド)

### Docker を併用する

`use_docker=true` で、全プロジェクト共通の `.dockerignore` を生成し、更新後も共通ポリシーで一致を検査します。リポジトリ直下に `Dockerfile` を用意してください。PR は AMD64 と ARM64 のネイティブランナーでビルドし、`release_type=docker` で公開するときは両方を同じタグにまとめます。旧構成は [移行手順](docs/repo-template/copier-options.md#docker-project-からの移行) を参照してください。

## テンプレートを変更する

| 変更したいもの | 編集先 |
| --- | --- |
| 質問、既定値、入力の検証 | [copier.yml](copier.yml) |
| 生成先のファイルと CI | [template/](template/) 以下の対応するパス |
| 複数のファイルで使う Jinja 部品 | [includes/](includes/) |
| テンプレート自体のテストと CI | [template_tests/](template_tests/) と [template-quality-checks.yml](.github/workflows/template-quality-checks.yml) |

Copier は `template/` 以下だけを生成先に展開します。共通部品や開発用ドキュメントを追加しても、除外リストの更新は不要です。

## 詳しい手順

- 初回導入と回答の変更は [利用ガイド](docs/repo-template/usage.md)
- 回答の意味、既定値、組み合わせの条件は [Copier 設定リファレンス](docs/repo-template/copier-options.md)
- GitHub Free の非公開リポジトリで通常の Python CI を保ったまま試すには [Linux Runner の手動試験](docs/repo-template/copier-options.md#linux-runner-の手動試験)
- Tauri の設定画面、API キーの疎通、確認・通知ダイアログ、プレビュー音量の見本と組み込み方は [Tauri GUI ガイド](template/docs/%7B%25%20if%20use_tauri%20%25%7Dtauri-gui.md%7B%25%20endif%20%25%7D)
- バージョン管理、配布先、公開条件は [リリースガイド](docs/repo-template/releases.md)
- 共通設定の検査と構成の移行は [共通ポリシーの導入手順](docs/repo-template-policy-trust.md)
- テンプレートを変更する際のテストと CI は [テンプレートの検証](docs/repo-template/testing.md)
