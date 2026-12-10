# リポジトリテンプレート

Python、Rust、Chrome 拡張、Tauri、Docker 向けのスターターコードと共通設定を生成・更新する Copier テンプレートです。個人所有リポジトリの同一リポジトリ内 PR を対象に、使う技術に合わせて品質チェックや自動公開を設定できます。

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

| 用途 | Copier の回答 | ひな形・基本設定 | 品質チェック | 配布用ビルド |
| --- | --- | --- | --- | --- |
| Python | `use_python` | ソースのひな形、依存関係管理 | リンター、コード整形、型チェック、テスト | — |
| Rust | `use_rust` | Rust プロジェクトのひな形、ツールチェーン、依存関係管理 | リンター、コード整形、テスト | 実行ファイル |
| Chrome 拡張 | `use_chrome_extension` | 拡張機能のひな形とマニフェスト、依存関係管理 | リンター、コード整形、型チェック、テスト | 拡張機能の配布用ファイル |
| Tauri | `use_tauri` | デスクトップアプリのひな形、画面側・Rust 側の依存関係管理 | リンター、コード整形、型チェック（画面側）、テスト | デスクトップアプリ |

[使用ツールと実行コマンド](docs/repo-template/usage.md#使用ツールと実行コマンド)

### Docker を併用する

`use_docker=true` で、ビルド対象から除外するファイルを定める `.dockerignore` を生成します。PR でのビルド検証と起動検証は任意で追加できます。Dockerfile は手動で用意します。

## 詳しい手順

- 初回導入と回答の変更は [利用ガイド](docs/repo-template/usage.md)
- 回答の意味、既定値、組み合わせの条件は [Copier 設定リファレンス](docs/repo-template/copier-options.md)
- バージョン管理、配布先、公開条件は [リリースガイド](docs/repo-template/releases.md)
- 共通設定の検査と構成の移行は [共通ポリシーの導入手順](docs/repo-template-policy-trust.md)
- 公開リポジトリ向けの [GitHub App パイロット](policy_app/README.md) では、PRの Webhook を受け、テスト用マージコミットに検査結果を記録します。
- テンプレートを変更する際のテストと CI は [テンプレートの検証](docs/repo-template/testing.md)
