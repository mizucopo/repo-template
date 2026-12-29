# 利用ガイド

[README](../../README.md) に新規作成と通常更新のコマンドがあります。サポート対象は最新版のテンプレートです。入力する値は [Copier 設定リファレンス](copier-options.md) で確認してください。

導入・更新前に `docs/agents/readme.md` と同じパスに独自の文書がないか確認します。衝突する場合は、内容と参照を保って移す先を決め、強制上書きせずに解消してください。

## 既存プロジェクトへの初回導入

1. 既存プロジェクトのルートで、未コミットの変更がない作業ブランチを用意します。
2. 次のコマンドで作成・上書きされるファイルを確認します。

   ```sh
   copier copy --trust --overwrite --pretend --vcs-ref HEAD git@github.com:mizucopo/repo-template.git .
   ```

3. プレビューで選んだ回答を控え、同じ回答で `--pretend` を外して実行します。既存の製品コードを生成対象から除外する代わりに、製品固有の振る舞いを標準のディレクトリ構成に移します。
4. 差分と製品の動作を確認し、品質チェックを実行して PR でレビューします。

## 回答だけを変更する

導入済みのテンプレートのリビジョンを使うには、`--vcs-ref=:current:` と `-d OPTION=VALUE` を指定します。たとえば Python のバージョンを 3.14 に変更するには、次を実行します。

```sh
copier update --trust --defaults --vcs-ref=:current: -d python_version=3.14
```

`copier update` は前回の生成結果を基点に、テンプレート側とプロジェクト側の変更をマージします。通常はこの更新コマンドを使います。`copier recopy` はテンプレートをコピーし直す操作です。

## 規約を統一した版へ更新する

### 旧版で先に確認すること

共通ポリシーの検査では、更新前の回答でも新しいテンプレートを生成します。次の構成に該当する場合は、まず現行版で `copier update --trust --defaults --vcs-ref=:current: -d OPTION=VALUE` を使い、関連ファイルの移動や修正と合わせて先にマージしてください。

- ECR の `aws_account_id` が旧既定値の 10 桁なら、公開先の 12 桁の ID に直します。`aws_region` も従来のホスト名と照合します。
- Rust CLI の配布検証は `tests/release_smoke.py` に統一します。旧回答に別のパスがあると更新が停止します。先にスクリプトを移動し、ファイル位置に依存するルートディレクトリの計算やドキュメントを修正します。PR 用と公開用が異なる場合は処理を統合します。導入済みの版に合わせて次のどちらかを実行し、検証が通ることを確認してマージしてください。

  ```sh
  # PR と公開を個別に設定する版
  copier update --trust --defaults --vcs-ref=:current: -d rust_native_pr_packaged_smoke=tests/release_smoke.py -d rust_release_verify_existing_script=tests/release_smoke.py

  # PR と公開の設定を統合した版
  copier update --trust --defaults --vcs-ref=:current: -d rust_packaged_smoke_script=tests/release_smoke.py
  ```

- 証跡付き Rust CLI 配布（旧 `rust_verified_distribution`）は廃止しました。独自のライセンス検査や配布時の処理が必要なら更新前に移行先を確認してください。追加ファイルは `.github/release.json` の `publication.rust.stage_command`、アーカイブ検証は `tests/release_smoke.py` で扱えます。
- `scripts/native-pr-hook.sh` があると PR 検証で自動実行されます。使わないファイルは改名し、使う場合は対象 OS ごとに動作を確認します。公開時には `scripts/native-release-hook.sh` があれば実行します。旧版で公開フックを有効にしていた場合は、更新前に公開用のファイルを追加してコミットします。両方で同じ準備が必要なら公開側から PR 側へ引数を渡して呼び出します。
- Tauri は Linux x64、Windows x64・ARM64、macOS ARM64 で PR と配布を検証し、採番コミットを `main` に反映します。旧版で対象外だった環境のビルド依存と `main` への push 権限を確認します。
- 既存の `src-tauri/tauri.conf.json` は初回生成後に製品側で管理します。更新前に [Tauri の公開元と配布ライセンス](copier-options.md#tauri-の公開) を確認してください。
- 旧 Tauri Updater から移る場合は、最初の公開までに製品の README に手動更新の案内を載せます。旧 macOS・Linux 版は新方式の安定版を検出できません。初回は GitHub Releases の Latest から対象の製品 ZIP を取得して導入し、以後は更新画面から ZIP を保存できます。
- Python は Bandit、Rust CLI と Tauri は cargo-audit を自動で実行します。既存の指摘も CI を失敗させるため、更新前に解消してください。Rust CLI と Tauri を併用している場合は、ルートと `src-tauri/` の両方で `Cargo.lock` を確認します。
- Vitest の旧回答が `vitest_environment: jsdom` なら、DOM が必要なテストの先頭に `// @vitest-environment jsdom` を追加し、`copier update --trust --defaults --vcs-ref=:current: -d vitest_environment=node` を実行します。`jsdom` は開発依存に残します。
- `vitest_setup_files` に独自のパスや複数のファイルがある場合、`tests/setup.ts` から必要な順に読み込み、旧版で `copier update --trust --defaults --vcs-ref=:current: -d 'vitest_setup_files=["./tests/setup.ts"]'` を実行します。旧回答が空でも、新版では `tests/setup.ts` があれば自動実行されます。共通初期化に使わないファイルは改名してください。
- Chrome 拡張の `chrome_extension_version` と `project_version` が異なる場合は、有効な拡張バージョンにそろえます。`0.0.0` や各要素が 65535 を超える値は使えません。

### 更新差分を確認する

- 製品固有の README 本文・文書・画像が Copier 更新で失われていないことを確認します。[共通ガイドの初回適用](../../template/docs/agents/readme.md#このガイドを初めて定例更新で適用するとき)では、各採用先で既存の README と `docs/` 全体を確認し、必要な整理と検証を定例更新 Issue に紐づく同じ PR で行います。確認範囲・修正差分（変更不要なら根拠）・検証結果を PR で確認できることが完了条件です。
- Python は `[tool.uv]` の `package = true` を使います。競合した場合は `package = true` と、`constraint-dependencies` などのプロジェクト固有の設定を両方残してください。`python-decouple-stubs` と `types-requests` は必要なプロジェクトだけ開発依存に追加し、`uv lock` で `uv.lock` を更新します。mypy で同じファイルを別名で検出する場合は、パッケージの `__init__.py` を確認してください。
- Python は `tests/` 以下の `test_*.py` を収集し、`src` 全体のカバレッジを 80% 以上とします。`*_test.py` だけに一致するファイルは `test_*.py` に変更してください。`uv run --frozen task check` で検証します。標準 Python Release の採番先は [main の保護状態](releases.md#採番から公開まで) で決まります。
- Docker の標準ビルドはルートの `Dockerfile` と `.` を使用します。公開イメージ名は `project_name` です。Docker Hub では名前空間とログインユーザー名を揃え、ECR ではアカウント ID とリージョンを確認します。
- 最初の更新で旧公開フラグから `release_type` を引き継ぎます。旧設定で採番なしの場合は `project_version` が空欄になります。旧 `tauri_version` と初期版が異なる場合は `-d project_version=<従来のTauri初期版>` を指定し、現行マニフェストのバージョンを維持します。
- Tauri の起動確認は全件で実行します。製品固有の検査は `tests/gui-smoke.sh` に移し、PR と公開で標準検査に続けて実行します。Tap の通知を停止するには `-d homebrew_tap_repository=` を指定します。
- Docker の起動検査は標準コマンドも含めて `tests/docker_smoke.sh` に移し、更新前にコミットします。PR と標準公開が同じスクリプトにイメージ名を渡すため、スクリプト側で `--network none` を指定します。[起動検査の例](copier-options.md#標準-pr-品質チェック)を参照し、品質フックからの二重呼び出しを取り除いてください。
- 旧 `docker_release_unittest` が有効なら、更新前に `tests/docker_release_checks.sh` にテストを移してコミットします。旧テストステージは `test` に統一します。品質フック `.github/scripts/docker-quality-hook.sh` は存在すれば実行します。
- Tauri のパッケージ名は `project_name` に揃います。従来の名前が異なる場合は npm と Cargo のロックファイル、Rust の参照先、実行ファイルの起動手順を確認します。ルートと Tauri の同名パッケージが依存関係で衝突するときは [Tauri の設定](copier-options.md#tauri-の名前と認証情報) を参照してください。
- Docker Hub では `DOCKERHUB_TOKEN` だけを使います。旧名 `DOCKER_TOKEN` のみを登録している場合は、次回の公開までに新名で登録してください。外部の必須チェックと自動化は `release-classification` に合わせます。
- ルートの `compose.yaml`、`compose.yml`、`docker-compose.yaml`、`docker-compose.yml` を追加・削除したら Copier を更新します。`repo_template_compose_detected` は独立した検査環境で設定を再現するための自動記録です。
- ルートの Rust プロジェクトは `Cargo.lock`、Tauri は `package-lock.json` と `src-tauri/Cargo.lock` をコミットし、PR で各対象 OS の検証を確認します。Rust CLI 単独の配布は全4対象に固定し、`[profile.release]` は `lto = "thin"` と `strip = true` に統一します。旧 `distribution-targets`・`native-distribution` ジョブを必須にしている場合は、新しい `native-pr-checks` のチェック名を確認してください。
- Chrome 拡張と Tauri では、旧 `vitest_coverage` の値にかかわらず `@vitest/coverage-v8` を使います。`package.json` が競合した場合は製品の依存を残し、`@vitest/coverage-v8` を `vitest` と同じバージョン指定で1件だけ残します。`npm install` で `package-lock.json` を更新し、`npm run test:run` と `npm run test:coverage` を確認します。
- `release_type=tauri` では、生成先の `docs/tauri-updater.md` に従って全 OS に共通の更新画面を組み込み、旧プラグインとアプリ独自の更新処理を外します。Linux でも `tests/gui-smoke.sh` の第 3 引数は ZIP のパスになります。
- 旧ポリシーが公開鍵を必須とする場合は、移行 PR に限り `src-tauri/tauri.conf.json` の既存の `plugins.updater` を保持します。PR の検査は移行前の main のスクリプトを使うためです。マージ後の次の PR でこの未使用設定を削除します。
- Tauri の認証情報保管テストは、Cargo の直接依存とテスト登録から適用を判定します。保存するアプリは更新時に `src-tauri/Cargo.toml` で `credential_store_contract` を `tests/credential_contract/contract.rs` に登録し、アダプターを3 OS の保存処理に接続してください。独自実装を含む登録手順は生成先の `docs/tauri-credentials.md` を参照してください。
- Chrome 拡張はルートの `package.json` と `src/manifest.json` のバージョン・説明を照合し、Homebrew 通知を使う場合は Tap の `update-casks.yml` を確認します。

## 生成後に確認する

1. プロジェクト固有の依存やビルド設定を用意します。Docker を選んだ場合は `Dockerfile` も用意します。
2. 選んだ構成の品質チェックをローカルで実行します。[使用ツールと実行コマンド](#使用ツールと実行コマンド)
3. 生成ファイルをコミットし、初回導入や更新の PR で検証結果を確認します。[CI と依存更新](#ci-と依存更新)

生成先の `AGENTS.md` から、作業に関係する構成のセットアップと検証手順を参照します。プロジェクト固有の起動コマンドや注意点は、初期状態では空の `.codex/project.md` に追記します。指示が重なる場合は、プロジェクト固有の指示、`.codex/languages/` の言語別ガイド、`AGENTS.md` の共通ルールの順に優先します。

[Issue・PR の共通8ラベルと段階的な移行](../../template/docs/agents/triage-labels.md)を確認します。Copier は実ラベルを同期しません。[Issue の使い方](../../template/docs/agents/issue-tracker.md)に保留・解除の手順とコメント例があります。

`AGENTS.md` と `CONTRIBUTING.md` から、生成先の `docs/agents/` にある[コミットの手順](../../template/docs/agents/commits.md)、[既存コミットからの PR 作成](../../template/docs/agents/create-pr.md)、[必須 CI と Codex レビューの確認手順](../../template/docs/agents/codex-review.md)を参照できます。公開方針は取得した PR の base 側の `CONTRIBUTING.md` で確認します。

全構成で [Codex の共通開発スキル](../../template/docs/agents/skills.md) を `.agents/skills/` に生成します。変更は repo-template の `template/.agents/skills/` で行い、Copier で一式を更新します。初回導入前に同じパスにある独自ファイルを確認し、衝突する場合は内容を保ったまま移す先を決めてから更新します。同名の個人版を整理する前に [Cloud とローカルの隔離検証](testing.md#共通開発スキルの隔離検証) を行ってください。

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

次は、リポジトリ直下の Dockerfile と、`my-app --help` を実行できるイメージを使ったローカルでの実行例です。PR で自動実行する検証は [標準 PR 品質チェック](copier-options.md#標準-pr-品質チェック) を参照してください。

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

選択した機能に応じて、対応する文書が生成されます。

| 知りたいこと | 生成されたプロジェクト内のファイル |
| --- | --- |
| Python の構成・品質チェック・更新 | `.codex/languages/python.md` |
| Rust・Node のツールとプロジェクト固有設定 | `docs/language-configuration.md` |
| Chrome 拡張のコンテンツスクリプトをまとめる例 | `docs/chrome-content-scripts.md` |
| Docker ビルドコンテキストと品質チェック | `docs/docker-build-context.md` |
| ネイティブ PR 検証の対象・フック・移行 | `docs/native-pr-checks.md` |
| Rust・Tauri の品質チェックと配布 | `docs/native-distribution-configuration.md` |
| Tauri の認証情報保管テスト | `docs/tauri-credentials.md` |
| Bandit・cargo-audit の設定と結果の確認 | `docs/security-checks.md` |
