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
2. 選んだ構成の品質チェックをローカルで実行します。[使用ツールと実行コマンド](#使用ツールと実行コマンド)
3. 生成ファイルをコミットし、初回導入や更新の PR で検証結果を確認します。[CI と依存更新](#ci-と依存更新)

作業指示は `AGENTS.md`、プロジェクト固有の追記は `.codex/project.md`、言語別の指示は `.codex/languages/` にあります。適用の優先順位は `AGENTS.md` に記載しています。

## 使用ツールと実行コマンド

各構成を有効にすると、次のツール設定やスクリプトが標準で生成されます。コマンドは生成先のプロジェクトルートで実行します。

### Python

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| 依存関係管理 | uv | `uv sync` |
| リンター | Ruff | `uv run ruff check src tests stubs` |
| コード整形 | Ruff | `uv run ruff format --check src tests stubs` |
| 型チェック | mypy | `uv run mypy` |
| テスト | pytest | `uv run python tests/run_pytest.py` |
| 品質チェックをまとめて実行 | Taskipy | `uv run task check` |

### Rust

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| ツールチェーン | rustup | `rustup show active-toolchain` |
| 依存関係管理 | Cargo | `cargo generate-lockfile` |
| リンター | Clippy | `cargo clippy --all-targets --all-features -- -D warnings` |
| コード整形 | rustfmt | `cargo fmt --all --check` |
| テスト | Cargo | `cargo test --all-targets --all-features` |
| ビルド | Cargo | `cargo build --release` |

公開用アーカイブの作成と対象 OS は [Rust・Tauri の配布対象](releases.md#rusttauri-の配布対象)を参照してください。

### Chrome 拡張

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| 依存関係管理 | npm | `npm install` |
| リンター | Oxlint | `npm run lint` |
| コード整形 | Prettier | `npm run format:check` |
| 型チェック | TypeScript | `npm run typecheck` |
| テスト | Vitest | `npm run test:run` |
| 配布用ビルド | TypeScript、Node.js | `npm run build` |
| 品質チェックをまとめて実行 | npm | `npm run check` |

### Tauri

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| 依存関係管理 | 画面側は npm、Rust 側は Cargo | `npm install`、`cargo generate-lockfile --manifest-path src-tauri/Cargo.toml` |
| リンター | 画面側は Oxlint、Rust 側は Clippy | `npm run lint`、`npm run cargo:clippy` |
| コード整形 | 画面側は Prettier、Rust 側は rustfmt | `npm run format:check`、`npm run cargo:fmt` |
| 型チェック（画面側） | TypeScript | `npm run typecheck` |
| テスト | 画面側は Vitest、Rust 側は Cargo | `npm run test:run`、`npm run cargo:test` |
| ビルド | 画面側は TypeScript と Vite、アプリは Tauri CLI | `npm run build`、`npm run tauri -- build` |
| 品質チェックをまとめて実行 | npm | `npm run check` |

PR で配布用 ZIP の作成と起動まで検証する設定は [ネイティブ PR 検証](copier-options.md#ネイティブ-pr-検証) を参照してください。

### Docker

次は、リポジトリ直下の Dockerfile と、`my-app --help` を実行できるイメージを使ったローカルでの実行例です。PR に追加する検証は [標準 PR 品質チェック](copier-options.md#標準-pr-品質チェック) を参照してください。

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| ビルド設定の検証 | Docker Buildx | `docker buildx build --check --file Dockerfile .` |
| イメージのビルド | Docker Buildx | `docker buildx build --load --tag my-app --file Dockerfile .` |
| 起動検証 | Docker | `docker run --rm --entrypoint sh my-app -eu -c 'my-app --help'` |

## CI と依存更新

個人所有リポジトリでは、同じリポジトリ内の作業ブランチから PR を作ります。Dependabot などの自動更新 PR も、head と base が同じリポジトリであれば対象です。PR CI はシークレットを受け取らず、読み取り権限で品質チェックを実行します。checkout の認証情報は取得時だけ使います。

- CodeQL を選んだ場合は、生成先の `docs/codeql.md` に従って GitHub 側の設定を切り替えます。
- Dependabot の更新 PR は、変更内容と CI の結果を確認して承認・マージします。
- 公開を設定する場合は、方式に応じた採番条件とリリース分類を確認します。[リリースガイド](releases.md)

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
