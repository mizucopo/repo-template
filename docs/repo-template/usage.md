# 利用ガイド

[README](../../README.md) に新規作成と通常更新のコマンドがあります。サポート対象は最新版のテンプレートです。回答・既定値・組み合わせの条件は [copier.yml](../../copier.yml) で確認できます。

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

## プロジェクトの構成

| 構成 | 設定と使い方 |
| --- | --- |
| Python | 既定では依存関係だけをインストールし、`src/` 直下のモジュールを直接実行します。既存プロジェクトで editable install を使う場合は `python_application_editable=true` を設定します。Docker でもプロジェクトのインストール方針に合わせます。 |
| Rust | 生成先の `.codex/languages/rust.md` に品質チェックの実行手順があります。 |
| Chrome 拡張・Tauri | 両方が `package.json` と `src/` を使うため、どちらか一方を選びます。 |
| Rust CLI と Tauri | `use_rust=true` と `use_tauri=true` で併用できます。ルートの CLI と `src-tauri/` のアプリに、それぞれ品質チェックと Dependabot の設定を生成します。公開は [Tauri ZIP](releases.md#公開方式を選ぶ)に対応します。 |
| Docker | ルートと、Docker 品質チェックで指定したビルドコンテキストの直下に `.dockerignore` を生成します。Rust・Python の通常のビルド入力を許可し、追加のテストデータやビルドスクリプトは使用するコンテキストの設定で明示します。Dockerfile はプロジェクトで用意します。 |

mypy の探索範囲、uv の editable install、pytest のカバレッジ下限・マーカー・収集方法、テスト限定の Ruff 除外は Copier の回答で設定します。不要になった旧 dev stub 依存は `python_include_legacy_stub_dependencies=false` で外せます。実行時の依存、公開版、ビルドバックエンド、ロックファイルはプロジェクトで管理します。

Tauri の表示名は `tauri_product_name`、パッケージ名は `tauri_package_name` で設定します。パッケージ名の既定値は `project_name` です。アイコンは初回生成後にプロジェクトが管理し、変更・削除は Copier 更新時にも保持されます。

永続認証情報を扱う Tauri アプリでは、`tauri_credential_contract=true` を選ぶと、偽ストアを使った OS 別の検証を PR CI に追加できます。旧形式の移行や廃止済み項目の整理は、必要なアプリで個別に有効にします。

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

任意で `python_pytest_coverage_minimum` に 1〜100 の値を指定すると、テストに pytest-cov によるカバレッジ計測を追加できます。

### Rust

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| ツールチェーン | rustup | `rustup show active-toolchain` |
| 依存関係管理 | Cargo | `cargo generate-lockfile` |
| リンター | Clippy | `cargo clippy --all-targets --all-features -- -D warnings` |
| コード整形 | rustfmt | `cargo fmt --all --check` |
| テスト | Cargo | `cargo test --all-targets --all-features` |
| ビルド | Cargo | `cargo build --release` |

任意で `rust_quality_build_release=true` を設定すると、Linux の品質チェックに `cargo build --release --locked` を追加できます。GitHub Release 向けの配布アーカイブを作成するには `use_gh_actions_release=true` を選びます。対象 OS は [Rust・Tauri の配布対象](releases.md#rusttauri-の配布対象)を参照してください。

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

任意で `vitest_coverage=true` を設定すると、`npm run test:coverage` を追加できます。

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

任意で `vitest_coverage=true` を設定すると、画面側の `npm run test:coverage` を追加できます。PR で配布用 ZIP の作成と起動まで検証する設定は [CI と依存更新](#ci-と依存更新) を参照してください。

### Docker

標準で生成される `.dockerignore` は、ビルドコンテキストから除外するファイルを Docker に伝えます。Dockerfile はプロジェクトで用意します。

PR のビルド検証は `use_gh_actions_docker_quality=true` で追加できます。起動検証も行う場合は `docker_smoke_command` を設定します。次は、リポジトリ直下の Dockerfile と、`my-app --help` を実行できるイメージを使ったローカルでの実行例です。

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| ビルド設定の検証 | Docker Buildx | `docker buildx build --check --file Dockerfile .` |
| イメージのビルド | Docker Buildx | `docker buildx build --load --tag my-app --file Dockerfile .` |
| 起動検証 | Docker | `docker run --rm --entrypoint sh my-app -eu -c 'my-app --help'` |

## CI と依存更新

- 通常の PR CI は読み取り権限で動作し、シークレットを受け取らずに品質チェックを実行します。公開を有効にした構成ではリリース分類も検証します。upstream-revision 方式では分類ラベルが不要です。
- Rust CLI・Tauri のネイティブ PR 検証は `use_gh_actions_native_pr=true` で追加します。CLI と Tauri を併用する場合は、Tauri 側にネイティブマトリクスを追加し、ルートの Rust チェックも実行します。Tauri で `tauri_native_pr_distribution=true` を選ぶと、配布用 ZIP の作成・展開・起動まで検証します。
- Docker PR 品質チェックの既定は Ubuntu の単一ジョブです。必要に応じてプラットフォームマトリクス、テストステージ、オフライン起動検証、製品固有フックを設定できます。
- Dependabot は設定した言語、Docker、GitHub Actions の依存を週次で更新します。Chrome 拡張と Tauri のルート npm では、`dependabot_root_npm_group_exclude_patterns` で指定した依存の PR を `minor-and-patch` グループから分けられます。指定例は `-d 'dependabot_root_npm_group_exclude_patterns=["pdfmake"]'` です。依存更新 PR の分類・承認・マージはレビューで行います。
- 作業指示は `AGENTS.md`、プロジェクト固有の追記は `.codex/project.md`、言語別の指示は `.codex/languages/` にあります。適用の優先順位は `AGENTS.md` に記載しています。

## 任意のセキュリティ検査

いずれも既定では無効です。Bandit と cargo-audit を両方選ぶと、同じ **Security Checks** ワークフローの別ジョブとして動きます。

| 検査 | 有効化 | 対象と実行タイミング |
| --- | --- | --- |
| Bandit | `use_gh_actions_bandit=true` | Python の `src/` と `.github/scripts/` を静的に検査。PR・main への push・手動実行・週次。 |
| cargo-audit | `use_gh_actions_cargo_audit=true` | Rust または Tauri のコミット済み `Cargo.lock` を RustSec と照合。PR・main への push・手動実行・日次。Rust CLI と Tauri の併用構成では対象外。 |
| CodeQL | `use_gh_actions_codeql=true` | `codeql_languages` で指定した製品と補助スクリプトの言語を Advanced setup で解析。PR・main への push・週次。 |

Bandit はコードを実行せず、構文エラーや読み取り失敗も検査失敗として扱います。cargo-audit は PR で検出した項目をベースと比較し、日次監査の指摘を Issue に通知します。CodeQL は解析ジョブに `security-events: write` を付与して結果を送信します。GitHub 側の CodeQL 設定は生成先の手順に沿って切り替えます。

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
