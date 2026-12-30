# テンプレートの導入・更新

[README](../../README.md) に新規作成と通常更新のコマンドがあります。サポート対象は最新版のテンプレートです。導入前に回答の既定値を確認し、PR の検査や自動公開に必要な設定を選びます。

- [Copier の回答と組み合わせ](copier-options.md)
- [共通ポリシーの導入と検査](../repo-template-policy-trust.md)
- [公開方式・採番・再試行](releases.md)

初回導入・更新前に `docs/agents/readme.md` と `.agents/skills/` にある独自ファイルを確認します。同じパスを使う場合は内容と参照を保って移し、強制上書きしないでください。

## 既存プロジェクトへの初回導入

1. 既存プロジェクトのルートで、未コミットの変更がない作業ブランチを用意します。
2. 次のコマンドで作成・上書きされるファイルを確認します。

   ```sh
   copier copy --trust --overwrite --pretend --vcs-ref HEAD git@github.com:mizucopo/repo-template.git .
   ```

3. 上書き対象の独自変更を退避し、プレビューと同じ回答で `--pretend` を外して実行します。既存コードは生成対象から除外せず、製品固有の振る舞いを標準のディレクトリ構成に移します。
4. 差分と製品の動作を確認し、品質チェックを実行して PR でレビューします。

## 回答だけを変更する

導入済みのテンプレートのリビジョンを使うには、`--vcs-ref=:current:` と `-d OPTION=VALUE` を指定します。たとえば Python が有効な場合にバージョンを 3.14 に変更するには、次を実行します。

```sh
copier update --trust --defaults --vcs-ref=:current: -d python_version=3.14
```

`copier update` は前回の生成結果を基点に、テンプレート側とプロジェクト側の変更をマージします。コピーし直す `copier recopy` とは異なります。

## 規約を統一した版へ更新する

### 旧版で先に確認すること

共通ポリシーは更新前の回答でも新版を生成します。旧回答の修正は[導入済みの版](#回答だけを変更する)で行い、必要なファイル移動と合わせて検証・マージしてから新版へ進みます。

- Python は Bandit、Rust CLI と Tauri は cargo-audit を自動で実行します。既存の指摘も CI を失敗させるため、更新前に解消してください。Rust CLI と Tauri を併用している場合は、ルートと `src-tauri/` の両方で `Cargo.lock` を確認します。 [検査対象](copier-options.md#セキュリティ検査と共通ポリシー)

#### Docker

- [docker-project からの移行](#docker-project-からの移行)と [両アーキテクチャのビルド・起動検査](copier-options.md#pr-品質チェック)を確認します。旧起動コマンドは `tests/docker_smoke.sh` に移し、品質フックからの二重呼び出しを外します。
- 旧 `docker_release_unittest` のテストは `tests/docker_release_checks.sh` に移し、テストステージ名と旧回答 `docker_quality_test_target` を `test` に揃えます。品質フックを有効にしていた場合は `.github/scripts/docker-quality-hook.sh` を用意します。
- ECR の `aws_account_id` が旧既定値の 10 桁なら、公開先の 12 桁の ID に直します。`aws_region` も従来のホスト名と照合します。

##### docker-project からの移行

旧方式の検査とビルド引数を次の手順で移します。公開済みのタグ、`version`、`revision`、`docker_version_scheme` は変更しません。

1. ルートの `Dockerfile` にビルド引数の既定値を用意し、ベースイメージとダウンロードする実行ファイルが両方のアーキテクチャに対応することを確認します。
2. 版の整合性や静的検査は `tests/docker_release_checks.sh`、起動検査は `tests/docker_smoke.sh IMAGE` に移します。どちらも PR と公開前に実行します。独自の公開フックを使っている場合は標準の配布先、タグ、リリースノートで要件を満たすか確認します。
3. 移行が済んだ `.github/docker-project-build.json` または `.github/scripts/docker-image-project.sh` を削除します。旧回答に `docker_project_build` や `docker_project_release_paths` があれば、ビルド定義と公開パスの移行を確認してから `.copier-answers.yml` の該当項目も削除し、変更をコミットします。
4. `copier update --trust --defaults --vcs-ref HEAD -d release_type=docker` を実行します。生成されたワークフローへの参照、旧スクリプトを使うテスト、必須ジョブの名前を確認します。

#### Rust CLI と Tauri

- `scripts/native-pr-hook.sh` があると PR 検証で自動実行されます。使わないファイルは改名し、使う場合は対象 OS ごとに動作を確認します。公開時には `scripts/native-release-hook.sh` があれば実行します。旧版で公開フックを有効にしていた場合は、更新前に公開用のファイルを追加してコミットします。両方で同じ準備が必要なら公開側から PR 側へ引数を渡して呼び出します。
- Rust CLI 単独の配布検証を `tests/release_smoke.py` に移し、ルートの計算や文書を修正します。PR と公開で別の検査を使っていた場合は統合し、旧版に応じて次のどちらかで回答を揃えます。

  ```sh
  # PR と公開を個別に設定する版
  copier update --trust --defaults --vcs-ref=:current: -d rust_native_pr_packaged_smoke=tests/release_smoke.py -d rust_release_verify_existing_script=tests/release_smoke.py

  # PR と公開の設定を統合した版
  copier update --trust --defaults --vcs-ref=:current: -d rust_packaged_smoke_script=tests/release_smoke.py
  ```

- 証跡付き Rust CLI 配布（旧 `rust_verified_distribution`）は廃止しました。独自のライセンス検査や配布時の処理が必要なら更新前に移行先を確認してください。追加ファイルは `.github/release.json` の `publication.rust.stage_command`、アーカイブ検証は `tests/release_smoke.py` で扱えます。
- Tauri は[配布ターゲット](copier-options.md#配布ターゲット)すべてのビルド依存を確認します。Tauri 配布では `main` への push 権限が必要です。既存の起動検査は `tests/gui-smoke.sh` に移し、コミットします。標準の起動確認後に実行されます。
- 既存の `src-tauri/tauri.conf.json` は初回生成後に製品側で管理します。更新前に [Tauri の公開元と配布ライセンス](copier-options.md#tauri-の公開) を確認してください。
- 旧 Tauri Updater から移る場合は、最初の公開までに製品の README に手動更新の案内を載せます。旧 macOS・Linux 版は新方式の安定版を検出できません。初回は GitHub Releases の Latest から対象の製品 ZIP を取得して導入し、以後は更新画面から ZIP を保存できます。

#### Chrome 拡張と Tauri のテスト

- Vitest の旧回答が `vitest_environment: jsdom` なら、DOM が必要なテストの先頭に `// @vitest-environment jsdom` を追加し、`copier update --trust --defaults --vcs-ref=:current: -d vitest_environment=node` を実行します。`jsdom` は開発依存に残します。
- `vitest_setup_files` に独自のパスや複数のファイルがある場合、`tests/setup.ts` から必要な順に読み込み、旧版で `copier update --trust --defaults --vcs-ref=:current: -d 'vitest_setup_files=["./tests/setup.ts"]'` を実行します。旧回答が空でも、新版では `tests/setup.ts` があれば自動実行されます。共通初期化に使わないファイルは改名してください。
- Chrome 拡張の `chrome_extension_version` と `project_version` が異なる場合は、有効な拡張バージョンにそろえます。`0.0.0` や各要素が 65535 を超える値は使えません。

### 更新差分を確認する

- `resolve-policy-prs`（PR 選択）、`release-classification`、`bandit` は [ubuntu-slim](https://docs.github.com/en/actions/reference/runners/github-hosted-runners#single-cpu-runners) で実行します。テンプレートのマージ後、構成の異なる少数のプロジェクトから Copier で更新し、検査結果とジョブごとの所要時間を確認してから展開します。上限は順に 3 分、15 分、10 分です。問題があれば展開を止め、共通テンプレートで該当ジョブの `runs-on` だけを `ubuntu-latest` に戻し、適用済みのプロジェクトを再度更新します。
- 製品固有の設定・文書・画像の保持を確認します。段階的な文書索引を初めて取り込むときは、[共通ガイド](../../template/docs/agents/readme.md)に沿って README と親文書を定例更新と同じ PR で整理します。
- 最初の更新で旧公開フラグから `release_type` を引き継ぎます。旧設定で採番なしの場合は `project_version` が空欄になります。旧 `tauri_version` と初期版が異なる場合は `-d project_version=<従来のTauri初期版>` を指定し、現行マニフェストのバージョンを維持します。 旧公開方式が重複していた場合は一つ選びます。外部の必須チェックと自動化は `release-classification` に合わせます。
- ルートの `compose.yaml`、`compose.yml`、`docker-compose.yaml`、`docker-compose.yml` を追加・削除したら Copier を更新します。`repo_template_compose_detected` は独立した検査環境で設定を再現するための自動記録です。

#### Python と Docker

- Python は `[tool.uv]` の `package = true` を使います。競合した場合は `package = true` と、`constraint-dependencies` などのプロジェクト固有の設定を両方残してください。`python-decouple-stubs` と `types-requests` は必要なプロジェクトだけ開発依存に追加し、`uv lock` で `uv.lock` を更新します。mypy で同じファイルを別名で検出する場合は、パッケージの `__init__.py` を確認してください。
- `*_test.py` だけに一致するテストは `test_*.py` に変更し、[収集とカバレッジの条件](copier-options.md#python)を `uv run --frozen task check` で確認します。標準 Python Release の採番先は [main の保護状態](releases.md#採番から公開まで)で決まります。
- Docker は[公開先](copier-options.md#公開先と共通の採番設定)とイメージ名を照合します。Docker Hub で旧 `DOCKER_TOKEN` のみを登録している場合は次回公開までに `DOCKERHUB_TOKEN` で登録します。

#### Rust CLI・Chrome 拡張・Tauri

- ルートの Rust プロジェクトは `Cargo.lock`、Tauri は `package-lock.json` と `src-tauri/Cargo.lock` をコミットし、PR で各対象 OS の検証を確認します。Rust CLI 単独の配布は全4対象に固定し、`[profile.release]` は `lto = "thin"` と `strip = true` に統一します。旧 `distribution-targets`・`native-distribution` ジョブを必須にしている場合は、新しい `native-pr-checks` のチェック名を確認してください。
- Chrome 拡張と Tauri では、旧 `vitest_coverage` の値にかかわらず `@vitest/coverage-v8` を使います。`package.json` が競合した場合は製品の依存を残し、`@vitest/coverage-v8` を `vitest` と同じバージョン指定で1件だけ残します。`npm install` で `package-lock.json` を更新し、`npm run test:run` と `npm run test:coverage` を確認します。
- Chrome 拡張はルートの `package.json` と `src/manifest.json` のバージョン・説明を照合します。

#### Tauri 配布と認証情報

- Tauri のパッケージ名は `project_name` に揃います。従来の名前が異なる場合は npm と Cargo のロックファイル、Rust の参照先、実行ファイルの起動手順を確認します。ルートと Tauri の同名パッケージが依存関係で衝突するときは [Tauri の設定](copier-options.md#tauri-の名前と認証情報) を参照してください。
- `release_type=tauri` では、生成先の `docs/tauri-updater.md` に従って全 OS に共通の更新画面を組み込み、旧プラグインとアプリ独自の更新処理を外します。Linux でも `tests/gui-smoke.sh` の第 3 引数は ZIP のパスになります。
- 旧ポリシーが公開鍵を必須とする場合は、移行 PR に限り `src-tauri/tauri.conf.json` の既存の `plugins.updater` を保持します。PR の検査は移行前の main のスクリプトを使うためです。マージ後の次の PR でこの未使用設定を削除します。
- Tauri の認証情報保管テストは、Cargo の直接依存とテスト登録から適用を判定します。保存するアプリは更新時に `src-tauri/Cargo.toml` で `credential_store_contract` を `tests/credential_contract/contract.rs` に登録し、アダプターを3 OS の保存処理に接続してください。独自実装を含む登録手順は生成先の `docs/tauri-credentials.md` を参照してください。
- Homebrew 通知を使う場合は Tap の `update-casks.yml` を確認します。停止するには `-d homebrew_tap_repository=` を指定します。

## 生成後に確認する

1. プロジェクト固有の依存やビルド設定を用意します。Docker を選んだ場合は `Dockerfile` も用意します。
2. 選んだ構成の品質チェックをローカルで実行します。[使用ツールと実行コマンド](#使用ツールと実行コマンド)
3. 生成ファイルをコミットし、初回導入や更新の PR で検証結果を確認します。[CI と依存更新](#ci-と依存更新)

生成先の `AGENTS.md` から、作業に関係する構成のセットアップと検証手順を参照します。プロジェクト固有の起動コマンドや注意点は、初期状態では空の `.codex/project.md` に追記します。指示が重なる場合は、プロジェクト固有の指示、`.codex/languages/` の言語別ガイド、`AGENTS.md` の共通ルールの順に優先します。

[Issue・PR の共通8ラベルと段階的な移行](../../template/docs/agents/triage-labels.md)を確認します。Copier は実ラベルを同期しません。[Issue の使い方](../../template/docs/agents/issue-tracker.md)に保留・解除の手順とコメント例があります。

`AGENTS.md` と `CONTRIBUTING.md` から、生成先の `docs/agents/` にある[コミットの手順](../../template/docs/agents/commits.md)、[既存コミットからの PR 作成](../../template/docs/agents/create-pr.md)、[必須 CI と Codex レビューの確認手順](../../template/docs/agents/codex-review.md)を参照できます。公開方針は取得した PR の base 側の `CONTRIBUTING.md` で確認します。

全構成で [Codex の共通開発スキル](../../template/docs/agents/skills.md)を生成します。変更は上流の `template/.agents/skills/` で行い、Copier で一式を更新します。同名の個人版を整理する前に[隔離検証](testing.md#共通開発スキルの隔離検証)を行ってください。

## 使用ツールと実行コマンド

各構成を有効にすると、次のツール設定やスクリプトが標準で生成されます。コマンドは生成先のプロジェクトルートで実行します。

### Python

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| 依存関係管理 | uv | `uv sync` |
| リンター | Ruff | `uv run ruff check src tests stubs` |
| コード整形 | Ruff | `uv run ruff format --check src tests stubs` |
| 型チェック | mypy | `uv run mypy` |
| テスト・カバレッジ | pytest・pytest-cov | `uv run python tests/run_pytest.py` |
| 品質チェックをまとめて実行 | Taskipy | `uv run task check` |

生成直後の空のひな形ではテストをスキップします。`src/` に Python ファイルを追加すると、テストが 1 件も収集されない場合は品質チェックが失敗します。個別のテストを実行するときは `uv run pytest --no-cov -k test_name` で全体のカバレッジ判定を省けます。

### Rust

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| ツールチェーン | rustup | `rustup show active-toolchain` |
| 依存関係管理 | Cargo | `cargo generate-lockfile` |
| リンター | Clippy | `cargo clippy --locked --all-targets --all-features -- -D warnings` |
| コード整形 | rustfmt | `cargo fmt --all --check` |
| テスト | Cargo | `cargo test --locked --all-targets --all-features` |
| ビルド | Cargo | `cargo build --release --locked` |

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
| 認証情報の保管テスト | Python と Cargo | `python3 .github/scripts/check-credential-contract.py` |
| ビルド | 画面側は TypeScript と Vite、アプリは Tauri CLI | `npm run build`、`npm run tauri -- build` |
| 品質チェックをまとめて実行 | npm | `npm run check` |

PR では配布 ZIP を自動で作成し、展開したアプリの起動を検証します。対象 OS とフックは [ネイティブ PR 検証](copier-options.md#ネイティブ-pr-検証) を参照してください。

### Docker

ルートの `Dockerfile` から `my-app` をビルドする例です。自動検査と起動スクリプトの例は [PR 品質チェック](copier-options.md#pr-品質チェック)を参照してください。

| 役割 | ツール | 代表コマンド |
| --- | --- | --- |
| ビルド設定の検証 | Docker Buildx | `docker buildx build --check --file Dockerfile .` |
| イメージのビルド | Docker Buildx | `docker buildx build --load --tag my-app --file Dockerfile .` |
| 起動検証 | Docker | `bash tests/docker_smoke.sh my-app`（スクリプトがある場合） |

## CI と依存更新

個人所有リポジトリでは、同じリポジトリ内の作業ブランチから PR を作ります。Dependabot などの自動更新 PR も、head と base が同じリポジトリであれば対象です。PR CI はシークレットを受け取らず、読み取り権限で品質チェックを実行します。checkout の認証情報は取得時だけ使います。

- Dependabot の更新 PR は、変更内容と CI の結果を確認して承認・マージします。
- 公開を設定する場合は、方式に応じた採番条件とリリース分類を確認します。[リリースガイド](releases.md)

### CodeQL

CodeQL を使う場合は、GitHub の [Default setup](https://docs.github.com/en/code-security/how-tos/find-and-fix-code-vulnerabilities/configure-code-scanning/configure-code-scanning) を利用します。生成先の **Settings → Advanced Security → CodeQL analysis → Set up → Default** で解析対象の言語を確認し、有効化後に初回の解析結果を確認してください。

Copier は CodeQL のワークフローや言語設定を生成せず、GitHub 側の設定も変更しません。すでに Default setup を使っている場合は、追加の操作は不要です。旧版で生成した `.github/workflows/codeql.yml` と `docs/codeql.md` は更新時に削除対象となるため、独自の変更があれば更新差分を確認してください。

## 生成先で読む文書

[生成先で使う文書の原本](generated-docs.md)を、生成後は選択した機能に応じて次のファイルで読めます。

| 知りたいこと | 生成されたプロジェクト内のファイル |
| --- | --- |
| Python の構成・品質チェック・更新 | `.codex/languages/python.md` |
| Rust のセットアップ・品質チェック | `.codex/languages/rust.md` |
| Chrome 拡張・Tauri のセットアップと品質チェック | `.codex/languages/typescript.md` |
| Rust・Node のツールとプロジェクト固有設定 | `docs/language-configuration.md` |
| Chrome 拡張のコンテンツスクリプトをまとめる例 | `docs/chrome-content-scripts.md` |
| Docker ビルドコンテキストと品質チェック | `docs/docker-build-context.md` |
| ネイティブ PR 検証の対象・フック・移行 | `docs/native-pr-checks.md` |
| Rust・Tauri の品質チェックと配布 | `docs/native-distribution-configuration.md` |
| Tauri の画面部品・操作見本 | `docs/tauri-gui.md` |
| Tauri の認証情報保管テスト | `docs/tauri-credentials.md` |
| Bandit・cargo-audit の設定と結果の確認 | `docs/security-checks.md` |
| 公開条件、リリース分類とラベル、投稿者とメンテナーの手順 | `CONTRIBUTING.md` |
| 公開設定、採番、再実行と復旧、配布フック、Copier 更新 | `docs/release.md` |
| Tap の通知先、資格情報、失敗時の対応 | `docs/homebrew-tap-notification.md` |
| 更新画面の組み込み、旧版からの移行、配布 ZIP の選択と保存の確認 | `docs/tauri-updater.md` |
