# Copier 設定リファレンス

[copier.yml](../../copier.yml) が回答、既定値、質問の表示条件、入力検証の正本です。このページではプロジェクト作成・更新時に指定する回答を変数名で引けます。操作手順は [利用ガイド](usage.md) を参照してください。

`true` / `false` は機能を有効・無効にします。`""` は空文字列、`[]` は空のリスト、`{}` は空のマッピングです。表や節で条件を示した質問は、その条件を満たしたときに表示されます。

- [共通](#共通)
- [Python](#python)
- [Rust](#rust)
- [Chrome 拡張と Tauri](#chrome-拡張と-tauri)
- [CI・セキュリティ・依存更新](#ciセキュリティ依存更新)
- [バージョン管理と公開](#バージョン管理と公開)
- [Docker](#docker)

## 共通

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `project_name` | `test-project` | パッケージや配布物の名前の基準。64 文字以内で、小文字の英字から始まる kebab-case を指定します。 |
| `project_description` | `Test Project` | 生成するパッケージなどの説明文。 |
| `accept_contributions` | `false` | `true` で `CONTRIBUTING.md` と PR テンプレートに外部からの貢献を歓迎する案内を追加します。`false` では募集に関する記載を省略します。バグ報告や機能要望の Issue の受付や開発手順は変わりません。 |
| `author_name` | `みず` | パッケージの作者名、MIT ライセンスの著作権者名、採番コミットの名前に使います。 |
| `author_email` | `mizu.copo@gmail.com` | Python パッケージの作者と採番コミットのメールアドレスに使います。 |
| `use_mit_license` | `false` | `true` で MIT の `LICENSE` を生成します。 |

新規生成で既定値を使う場合と、`accept_contributions` の回答がない既存プロジェクトを通常更新する場合は、`.copier-answers.yml` に `accept_contributions: false` が記録されます。後から募集を始めるプロジェクトでは、`copier update --trust --defaults --vcs-ref=:current: -d accept_contributions=true` で切り替えます。以降の通常更新でも `true` が保持されます。

## Python

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_python` | `false` | `true` で Python アプリケーションのひな形と uv・Ruff・mypy・pytest の設定を生成します。空でない `project_version` が必要です。 |
| `python_version` | `3.14` | `use_python=true` で表示。`.python-version` と共通の実行環境で使う Python バージョン。 |

uv はアプリケーションを editable install します。mypy はリポジトリ直下と `stubs/` を探索し、`__init__.py` でパッケージを識別します。アプリ固有の型スタブは各プロジェクトの開発依存で管理してください。

Python のテスト設定は全プロジェクト共通です。

- pytest は `tests/` 以下の `test_*.py` から `test_*` 関数と `Test*` クラスの `test_*` メソッドを収集し、結果を詳細表示します。
- `unit`、`integration`、`slow` を登録し、未登録のマーカーはエラーにします。
- `src` 全体のカバレッジ下限は 80% です。結果を端末と `htmlcov/index.html` に出力します。
- Ruff は `tests/**/*.py` に限り `ARG` と `SIM117` を除外します。

インストールと品質チェックの手順は生成先の `.codex/languages/python.md` を参照してください。

## Rust

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_rust` | `false` | `true` でルートに Rust CLI のひな形と Cargo の品質チェックを生成します。空でない `project_version` が必要です。Tauri と併用すると、CLI と `src-tauri/` を個別に検査します。 |
| `rust_version` | `stable` | `use_rust` または `use_tauri` が有効なときに表示。`stable`、`beta`、`nightly`、または `1.85` 以上のバージョンを指定します。 |
| `rust_quality_tools` | `[]` | `use_rust=true` で表示。Linux のルート Rust 品質チェックで使う `ffmpeg`（ffprobe を含む）、`imagemagick`、`jq` を複数選択できます。旧 `rust_quality_ffmpeg: true` は更新時に `[ffmpeg]` を引き継ぎます。 |

Tauri を併用しない Rust CLI は、リリース時に Thin LTO と strip を使います。Linux の品質チェックで `cargo build --release --locked` を実行し、ネイティブ PR と公開では[配布ターゲット](#配布ターゲット)全4種類を検証します。製品固有の検証は `tests/release_smoke.py` に置きます。[更新時の移行手順](usage.md#旧版で先に確認すること)

## Chrome 拡張と Tauri

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_chrome_extension` | `false` | `true` で Manifest V3、TypeScript、ビルド・品質チェックのひな形を生成します。空でない `project_version` が必要で、`use_tauri` とは `package.json` と `src/` を共有するため排他です。 |
| `use_tauri` | `false` | `true` で Tauri デスクトップアプリと TypeScript・Rust の品質チェックを生成します。空でない `project_version` が必要で、Chrome 拡張とは排他です。 |

### 共通の Node.js・Vitest 設定

`use_chrome_extension` または `use_tauri` が有効なときに表示されます。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `node_version` | `24` | `.node-version` と共通の実行環境で使う Node.js バージョン。 |

Vitest の設定は共通です。既定の環境は Node で、DOM が必要なテストだけファイルの先頭に `// @vitest-environment jsdom` を指定し、`jsdom` を開発依存に追加します。Tauri 配布を選ぶと専用テストと `jsdom` を生成します。

`tests/setup.ts` があれば自動で読み込みます。V8 カバレッジは `npm run test:coverage` で計測でき、通常の `npm run check` では計測しません。[旧設定からの移行手順](usage.md#旧版で先に確認すること)

### Chrome 拡張の名前とバージョン

説明は `project_description`、バージョンは `project_version` と共通です。各数値は 0〜65535 とし、`0.0.0` は使えません。公開パッケージはリポジトリ直下に置き、リリースノートは `Chrome Extension distribution package for {version}.` を使います。

以下の質問は `use_chrome_extension=true` のときに表示されます。ZIP の公開設定は [バージョン管理と公開](#バージョン管理と公開) にあります。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `chrome_extension_name` | `Test Extension` | Chrome の拡張機能に表示される名前。 |

### Tauri の名前と認証情報

Tauri の npm と Cargo のパッケージ名には `project_name` を使います。ルートの Rust パッケージにも依存する場合は、名前が衝突しないようにルートを `<project_name>-core` などに変更し、依存指定、ロックファイル、起動処理も更新してください。

以下の質問は `use_tauri=true` のときに表示されます。配布形式、更新画面、Homebrew の設定は [Tauri の公開](#tauri-の公開) にあります。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `tauri_product_name` | `Test Tauri App` | アプリの表示名。`/`、`\`、`:`、`*`、`?`、`"`、`<`、`>`、縦棒は使用できません。 |
| `tauri_identifier` | `com.example.test` | アプリの識別子。`com.example.app` のように、英数字で始まり英数字・ハイフンを含められる要素をドットで 2 個以上つなぎます。 |

アイコンは初回生成後にプロジェクトで管理し、変更・削除は Copier 更新時にも保持されます。

Tauri では Cargo の直接依存とテスト登録から認証情報の保管機能を判定します。保管する場合は生成先の `docs/tauri-credentials.md` に従ってテストを登録し、macOS・Linux・Windows の保存処理と偽ストアを接続してください。[Tauri 認証情報の検証ガイドのテンプレート](../../template/docs/%7B%25%20if%20use_tauri%20%25%7Dtauri-credentials.md%7B%25%20endif%20%25%7D.jinja)

## CI・セキュリティ・依存更新

### Linux Runner の手動試験

Python の通常の品質検査は常に `ubuntu-latest` で実行します。`use_python=true` で表示される `linux_runner_trial` は、GitHub Free の非公開リポジトリでも使える手動試験の設定です。Tailscale 参加用と Runner 起動用に別々の GitHub OIDC トークンを使い、両側で事前承認した main のコミット SHA だけを許可します。

| 回答 | 生成内容 |
| --- | --- |
| `disabled`（既定） | 新規作成時も、回答がない旧版からの更新時も、試験用ファイルを追加しません。 |
| `smoke` | `start-runner.yml` と `docs/linux-runner-trial.md` を追加します。起動・疎通・破棄を確認し、製品コードは取得しません。 |
| `python` | 疎通・隔離の確認後に選びます。後続の1ジョブで疎通確認に続けて PR Quality Checks と同じ手順を実行します。 |

初回は `copier update --trust --defaults --vcs-ref HEAD -d linux_runner_trial=smoke` で取り込みます。試験用 Action の更新も Copier で管理します。接続先、ラベル、鍵、リポジトリの識別子は回答に含めません。利用側の設定と停止方法は[試験手順](../../template/docs/%7B%25%20if%20use_python%20and%20linux_runner_trial%20%21%3D%20%27disabled%27%20%25%7Dlinux-runner-trial.md%7B%25%20endif%20%25%7D)を参照してください。

旧 SSH 方式からの更新時は、先に試験を停止し、旧起動口と旧認証を無効化してから `smoke` で再開します。ブランチ保護や専用 Environment は不要です。SSH 秘密鍵は移行しません。

停止時は Tailscale と起動先の承認を失効させ、リポジトリ変数 `LINUX_RUNNER_TRIAL_REPOSITORY_ID` を削除します。導入済みの共通ワークフローを回答だけで削除すると[共通ポリシー](../repo-template-policy-trust.md)に違反します。試験用ファイルの撤去はテンプレート側で廃止した版へ更新するときに行います。

### ネイティブ PR 検証

Rust CLI と Tauri ではネイティブ PR 検証を自動で実行します。Tauri では各対象 OS で配布物を作成し、起動を確認します。併用時は Tauri でネイティブ検証を行い、ルートの Rust の品質チェックも実行します。

各ランナーで `scripts/native-pr-hook.sh` があれば、検証の前後に実行します。Tauri は公開の有無にかかわらず [全4環境](#配布ターゲット) で PR を検証します。Linux の品質ジョブも維持し、フックがあれば事前処理を実行します。

生成先の `docs/native-pr-checks.md` にフックと配布検証の手順があります。 [ネイティブ PR 検証ガイドのテンプレート](../../template/docs/%7B%25%20if%20use_rust%20or%20use_tauri%20%25%7Dnative-pr-checks.md%7B%25%20endif%20%25%7D.jinja)

Windows CI で固定版 FFmpeg を使う製品は、Copier 更新後に生成先のガイドに従い、`before` の Windows 分岐から `.github/scripts/install-native-ffmpeg.py` を呼び出せます。追加の回答は不要です。Linux 用の `rust_quality_tools` とは独立しています。

| 移行例 | `--encoders` に指定する値 | 維持する処理 |
| --- | --- | --- |
| video-trim-merger | `libx264 libx264rgb libx265 aac alac` | 公開用フックによる事前準備、Linux・macOS の固定版と環境変数、`after` の追加テスト |
| video-overlap-merger | `libx264 aac` | 同じステップでの PATH 設定、他 OS のツール準備、公開用フックからの呼び出し |

### セキュリティ検査と共通ポリシー

使用する言語に応じて Security Checks を生成し、main 向け PR・main への push・手動実行・定期実行で検査します。

| 構成 | 自動で実行する検査 | 定期実行 |
| --- | --- | --- |
| `use_python=true` | Bandit で `src/` と `.github/scripts/` を検査 | 毎週月曜 |
| `use_rust=true` | cargo-audit でルートの `Cargo.lock` を検査 | 毎日 |
| `use_tauri=true` | cargo-audit で `src-tauri/Cargo.lock` を検査 | 毎日 |

Rust CLI と Tauri の併用時は両方のロックファイルを検査します。Python も使う場合は Bandit を別ジョブで実行します。

Bandit・cargo-audit の実行手順は生成先の `docs/security-checks.md` にあります。CodeQL は [GitHub の Default setup](usage.md#codeql) で管理します。共通設定の検査には [共通ポリシーの導入手順](../repo-template-policy-trust.md) を参照してください。

### Dependabot

各 `package-ecosystem` に `labels: ["dependencies"]` を出力し、既定の言語・エコシステムラベルを置き換えます。未作成の指定ラベルは無視されるので、適用前に [共通ラベルの同期手順](../../template/docs/agents/triage-labels.md)を確認してください。既存の SemVer ラベルは別途付くことがあります。[GitHub の labels 仕様](https://docs.github.com/en/code-security/reference/supply-chain-security/dependabot-options-reference#labels)

ルート npm の定期更新では、Tauri の `@tauri-apps/*` の minor・patch 更新だけを `tauri` グループにまとめます。ほかの依存と Tauri の major 更新、Chrome 拡張の npm 更新は個別 PR になります。共通の開発ツールは repo-template で更新し、Copier で配布します。

共通ポリシーは全構成で有効です。[共通 Action 一覧](../../includes/action_pins.yml.jinja) の `action_pins` にある依存のバージョン更新は repo-template で行い、Copier で配布します。Dependabot の除外は依存名単位なので、独自ワークフローで同名の Action を使う場合も対象です。独自の参照は Copier 更新時に併せて確認してください。

Python、Rust CLI、Chrome 拡張、Tauri、Docker、通常 Release のいずれかを使うと、Dependabot が GitHub Actions の更新を週次で確認します。テンプレート本体の CI だけで使う Action（`template_only_action_pins`）は、生成先の除外リストに含めません。

Docker と Docker Compose の更新設定は [Docker](#docker) にあります。

## バージョン管理と公開

公開する場合はプロジェクトに合う公開方式を一つ選びます。Docker の設定は [Docker](#docker) を、採番・公開の手順は [リリースガイド](releases.md) を参照してください。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `release_type` | `none` | 公開しない場合は `none`。公開する場合は `standard`、`docker`、`tauri`、`chrome-extension` のいずれかを選びます。公開に必要な言語や Docker も有効にします。 |
| `project_version` | `0.1.0` | 初期版を `MAJOR.MINOR.PATCH` で指定。言語未選択なら空欄でバージョンなしにできます。Tauri 単独ではプレリリースとビルドメタデータも指定できます。 |

### 配布ターゲット

Rust CLI と Tauri は PR と公開で以下の4環境を使います。Tauri の更新画面も同じ4環境に対応します。

| 対象 | Rust ターゲット |
| --- | --- |
| Linux x64 | `x86_64-unknown-linux-gnu` |
| Windows x64 | `x86_64-pc-windows-msvc` |
| Windows ARM64 | `aarch64-pc-windows-msvc` |
| macOS ARM64 | `aarch64-apple-darwin` |

### Tauri の公開

`release_type=tauri` を選ぶと、4環境の ZIP を公開するワークフローと共通の更新画面を生成します。更新画面は公開リポジトリ `mizucopo/<project_name>` の最新安定版を参照します。`project_name` は配布先のリポジトリ名に合わせてください。OS とアーキテクチャごとの ZIP 名は [共通のターゲット定義](../../includes/tauri_platforms.jinja) から決まります。

Homebrew 通知は指定した Tap の `update-casks.yml` を呼び出します。配布物は対象 OS で起動確認し、`tests/gui-smoke.sh` があれば追加実行します。公開専用の前後処理は `scripts/native-release-hook.sh` に置きます。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `homebrew_tap_repository` | `""` | `release_type=tauri` で通知先を `owner/repository` 形式で指定します。空欄なら無効です。通知には macOS ARM64 配布と GitHub App の設定が必要です。 |

Tauri の採番コミットは `main` に保存します。公開する場合は Actions が `main` と正式タグを同時に push できる設定が必要です。

ダウンロード時には GitHub Releases API が返すサイズと SHA-256 を照合します。新規作成時に Tauri Updater の鍵は不要です。旧方式からの移行では [更新差分を確認する](usage.md#更新差分を確認する) を参照してください。

Linux AppImage にも同梱できるよう、ライセンスは `bundle.resources` の `licenses/` に配置します。例えばリポジトリの `licenses/NOTICE.txt` を同梱する設定は次のとおりです。

```json
{ "bundle": { "resources": { "../licenses/NOTICE.txt": "licenses/NOTICE.txt" } } }
```

配布物の検証と製品フックは生成先の `docs/native-distribution-configuration.md` にあります。共通の更新画面と Tap 通知の手順は選択に応じて生成されます。 [Rust・Tauri の共通品質・配布設定のテンプレート](../../template/docs/%7B%25%20if%20use_rust%20or%20use_tauri%20%25%7Dnative-distribution-configuration.md%7B%25%20endif%20%25%7D.jinja)、[リリースガイドの生成先文書一覧](releases.md#生成先で読む文書)

## Docker

Docker は言語構成と独立して選べます。プロジェクト側で `Dockerfile` を用意します。生成先の `docs/docker-build-context.md` にコンテキストの設定、品質チェックと公開前の検証手順があります。 [Docker のビルドコンテキストガイドのテンプレート](../../template/docs/%7B%25%20if%20use_docker%20%25%7Ddocker-build-context.md%7B%25%20endif%20%25%7D.jinja) ルートの Compose ファイルは更新時に検出し、Dependabot の対象に含めます。

### 基本設定と依存更新

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_docker` | `false` | `true` で `.dockerignore` を生成し、Docker 品質チェックや公開を選べます。 |

全構成で同じ `.dockerignore` を配布します。プロジェクトの独自ルールは追加せず、アプリのソースを `src/`、公開可能なテストデータを `tests/fixtures/public/` に配置します。必要な入力が増えたら共通の許可範囲と実ビルドテストを上流で更新します。

### PR 品質チェック

`use_docker=true` で PR のビルドを有効にします。ルートの `Dockerfile` とコンテキスト `.` を使用し、追加のビルド引数は必要ありません。上流タグで採番する場合は `version` と Dockerfile を一緒に更新するため、Dependabot による Dockerfile 単独の更新を生成しません。

Dockerfile の `test` ステージ、`.github/scripts/docker-quality-hook.sh` は自動検出します。起動検査のスクリプトは PR と公開の両方で `--network none` を使ってください。

PR では `linux/amd64` と `linux/arm64` をそれぞれネイティブの Ubuntu ランナーで検査します。両方の成功を `docker-quality-checks` で確認します。検査対象は固定です。

PR と Docker Release は `tests/docker_smoke.sh` を自動検出し、検証するイメージ名を第1引数として渡します。従来のコンテナ起動コマンドはこのファイルに移してコミットしてから更新します。既存の品質フックで同じスクリプトを呼んでいれば重複を解消してください。

```bash
#!/usr/bin/env bash
set -euo pipefail
docker run --rm --network none "${1:?image}" app --version
```

旧版の検査対象と公開対象の回答は更新時に削除されます。単一アーキテクチャのプロジェクトでは、更新前にベースイメージや取得するバイナリの ARM64 対応を確認してください。

### Docker Release

`release_type=docker` では main への push と main からの手動実行に対応します。公開前は `tests/docker_release_checks.sh`、イメージの検証は `tests/docker_smoke.sh` を自動検出します。

GitHub Actions は QEMU と Buildx を使い、PR と同じ `linux/amd64` と `linux/arm64` をまとめて公開します。

### 公開先と共通の採番設定

イメージ名は `project_name` と共通です。Docker の新しい GitHub タグはすべて `v` なしで発行します。既存タグは変更しません。ECR のホストはアカウント ID とリージョンから決めます。`upstream-revision` はルートの `revision` を使い、未作成なら `r0` として扱います。採番実績と明示的な後続 revision がない場合、初回は `r0` から未使用のタグを探します。Docker Hub の認証には GitHub Actions のシークレット `DOCKERHUB_TOKEN` を使用します。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_aws_ecr` | `false` | `use_docker=true` で表示。標準 Docker Release で `true` は Amazon ECR、`false` は Docker Hub を使います。 |
| `aws_account_id` | `000000000000` | `use_aws_ecr=true` で表示。公開先の AWS アカウント ID を12桁の文字列で指定します。 |
| `aws_region` | `us-east-1` | `use_aws_ecr=true` で表示。公開先の AWS リージョン。 |
| `docker_registry` | `docker` | Docker Hub の名前空間とログインユーザー名。Docker を使用し、ECR を使わないときに表示します。 |
| `docker_version_scheme` | `semver` | `release_type=docker` で選びます。`semver` は通常の採番、`upstream-revision` は上流 SemVer と改訂番号、`upstream-revision-python` は Python 版付きの上流タグと改訂番号です。上流タグを使う両方式は Chrome 拡張や Tauri と併用できません。 |

Python バリアント付きの上流タグを保つ標準 Docker Release の例です。公開先と上流版の設定は [リリースガイド](releases.md#採番から公開まで) を参照してください。

```yaml
use_docker: true
release_type: docker
docker_version_scheme: upstream-revision-python
```

### docker-project からの移行

旧方式の検査とビルド引数を次の手順で移します。公開済みのタグ、`version`、`revision`、`docker_version_scheme` は変更しません。

1. ルートの `Dockerfile` にビルド引数の既定値を用意し、ベースイメージとダウンロードする実行ファイルが両方のアーキテクチャに対応することを確認します。
2. 版の整合性や静的検査は `tests/docker_release_checks.sh`、起動検査は `tests/docker_smoke.sh IMAGE` に移します。どちらも PR と公開前に実行します。独自の公開フックを使っている場合は標準の配布先、タグ、リリースノートで要件を満たすか確認します。
3. 移行が済んだ `.github/docker-project-build.json` または `.github/scripts/docker-image-project.sh` を削除します。旧回答に `docker_project_build` や `docker_project_release_paths` があれば、ビルド定義と公開パスの移行を確認してから `.copier-answers.yml` の該当項目も削除し、変更をコミットします。
4. `copier update --trust --defaults --vcs-ref HEAD -d release_type=docker` を実行します。生成されたワークフローへの参照、旧スクリプトを使うテスト、必須ジョブの名前を確認します。

## この一覧の更新

`copier.yml` でユーザー向けの設定を追加・削除したときは、このページの該当節も同じ変更で更新します。`default`、`choices`、`when`、`validator` を変更した場合は、表の値・表示条件・入力制約と設定例を照合します。Copier の制御キーや、生成時だけ記録する内部メタデータは回答表の対象外です。
