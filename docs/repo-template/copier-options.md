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
| `author_name` | `みず` | パッケージの作者名、MIT ライセンスの著作権者名、採番コミットの名前に使います。 |
| `author_email` | `mizu.copo@gmail.com` | Python パッケージの作者と採番コミットのメールアドレスに使います。 |
| `use_mit_license` | `false` | `true` で MIT の `LICENSE` を生成します。 |

## Python

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_python` | `false` | `true` で Python アプリケーションのひな形と uv・Ruff・mypy・pytest の設定を生成します。`use_version_management=true` が必要です。 |

以下の質問は `use_python=true` のときに表示されます。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `python_version` | `3.14` | `.python-version` と共通の実行環境で使う Python バージョン。 |
| `python_mypy_import_root` | `src` | `src` は `src/` 直下を起点に探索する平坦な import 向け、`repository` はリポジトリを起点に探索する `src.*` import 向けです。 |
| `python_mypy_explicit_package_bases` | `true` | mypy で明示的な package bases を使います。既存の `src` パッケージを通常の方法で探索する構成では `false` を選べます。 |
| `python_application_editable` | `false` | `false` なら uv で依存だけをインストールします。既存アプリが自身の editable install を必要とする場合は `true` を選び、ビルド設定はプロジェクトで管理します。 |
| `python_pytest_coverage_minimum` | `0` | `1`〜`100` の整数で `src` のカバレッジ下限を指定します。`0` ではカバレッジ検査を追加しません。 |
| `python_pytest_verbose` | `false` | `true` で pytest に `-v` を追加します。 |
| `python_pytest_strict_markers` | `false` | `true` で未登録の pytest マーカーをエラーにします。 |
| `python_pytest_test_prefix_only` | `false` | `true` で収集対象ファイルを `test_*.py` に限定します。`false` では pytest 標準のパターンを使います。 |
| `python_pytest_markers` | `[]` | pytest のマーカー宣言を文字列リストで指定します。名前は英字か `_` で始まり、以降は英数字と `_` を使えます。名前は重複不可で、任意の説明は `: ` に続く 1 行です。 |
| `python_ruff_extra_test_ignores` | `[]` | 互換性維持のため `tests/**/*.py` にだけ追加する Ruff の除外。`ARG`、`SIM117` を複数選択できます。 |
| `python_include_legacy_stub_dependencies` | `true` | decouple と requests の型スタブを開発依存に含めます。不要なプロジェクトでは `false` を選びます。 |

マーカーを登録し、登録漏れを検出する例です。

```yaml
use_python: true
python_pytest_strict_markers: true
python_pytest_markers: ["integration: Integration tests"]
```

インストールと品質チェックの手順は生成先の `.codex/languages/python.md` を参照してください。

## Rust

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_rust` | `false` | `true` でルートに Rust CLI のひな形と Cargo の品質チェックを生成します。`use_version_management=true` が必要です。Tauri と併用すると、CLI と `src-tauri/` を個別に検査します。 |
| `rust_version` | `stable` | `use_rust` または `use_tauri` が有効なときに表示。`stable`、`beta`、`nightly`、または `1.85` 以上のバージョンを指定します。 |
| `rust_cli_release_profile` | `default` | `use_rust=true` で表示。`default` は Cargo 標準の release profile、`thin-lto-strip` は薄い LTO と strip を追加します。 |
| `rust_quality_ffmpeg` | `false` | `use_rust=true` で表示。`true` で Linux の Rust 品質チェックに FFmpeg と ffprobe を用意します。 |
| `rust_quality_unittest` | `false` | `use_rust=true` で表示。`true` で `tests/` の Python 標準 `unittest` を追加します。アプリ向け Python 設定は不要です。 |
| `rust_quality_locked` | `false` | `use_rust=true` で表示。`true` で `rust_quality_gate=cargo` の Clippy と Cargo test に `--locked` を付けます。コミット済みの `Cargo.lock` が必要です。 |
| `rust_quality_build_release` | `false` | `use_rust=true` で表示。`true` で Linux の共通品質チェックに `cargo build --release --locked` を追加します。 |
| `rust_quality_gate` | `cargo` | `use_rust=true` で表示。`cargo` は共通の fmt・Clippy・test、`project` は製品側の `sh tests/check.sh` を使います。 |
| `rust_release_targets` | `[x86_64-unknown-linux-gnu]` | 通常 Release・Docker Release・Rust CLI のネイティブ PR で使う [配布ターゲット](#配布ターゲット)。`use_rust=true` に加え、通常 Release、Docker Release、または Tauri を併用しないネイティブ PR が有効なときに表示。1 件以上を重複なしで選びます。 |
| `rust_release_verify_existing_script` | `""` | `use_rust=true` かつ通常 Release または Docker Release が有効なときに表示。公開前に作成済みアーカイブを検証する、リポジトリ相対の `.py` パス。空なら共通検証のみ。絶対パス、`.`・`..`・`.git` のパス要素は指定できません。 |
| `rust_native_pr_packaged_smoke` | `""` | `use_rust=true`、`use_tauri=false`、`use_gh_actions_native_pr=true` で表示。`tests/` または `.github/scripts/` 配下の `.py` ファイルを指定すると、PR で既存バージョンの配布アーカイブを作って製品スモークを実行します。`use_native_pr_hook` とは併用できません。 |
| `rust_verified_distribution` | `{}` | `use_rust=true` で通常 Release が有効かつ Docker Release が無効なときに表示。空なら通常の Rust 配布、空でないマッピングなら PR と Release で配布物と証跡を検証します。有効化できるのは Rust CLI 単独構成で、`use_gh_actions_native_pr=false` が必要です。 |

検証付き Rust CLI 配布の最小例です。

```yaml
use_rust: true
use_gh_actions_release: true
rust_verified_distribution:
  compatibility: standard
```

`compatibility` は `standard` または `linux-glibc-2.35-macos-14-static-msvc` です。`license_check`、`setup_posix`、`stage`、`smoke_archive` は `scripts/` 配下の `.sh`、`setup_windows` は `.ps1`、`verify_artifacts` は `.py` を指定します。`windows_test` は Cargo のテストターゲット名、`windows_arm_repeat` は `target` と `name` を持つマッピングです。引数や証跡の検査手順は生成先の `docs/native-distribution-configuration.md` にあります。 [Rust・Tauri の共通品質・配布設定のテンプレート](../%7B%25%20if%20use_rust%20or%20%28use_tauri%20and%20%28use_gh_actions_tauri_build%20or%20tauri_native_pr_distribution%29%29%20%25%7Dnative-distribution-configuration.md%7B%25%20endif%20%25%7D.jinja)

## Chrome 拡張と Tauri

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_chrome_extension` | `false` | `true` で Manifest V3、TypeScript、ビルド・品質チェックのひな形を生成します。`use_version_management=true` が必要で、`use_tauri` とは `package.json` と `src/` を共有するため排他です。 |
| `use_tauri` | `false` | `true` で Tauri デスクトップアプリと TypeScript・Rust の品質チェックを生成します。`use_version_management=true` が必要で、Chrome 拡張とは排他です。 |

### 共通の Node.js・Vitest 設定

以下の質問は `use_chrome_extension` または `use_tauri` が有効なときに表示されます。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `node_version` | `24` | `.node-version` と共通の実行環境で使う Node.js バージョン。 |
| `vitest_environment` | `node` | `node` は Node.js 上で実行し、`jsdom` は DOM が必要なテスト向けです。 |
| `vitest_setup_files` | `[]` | Vitest の初期化ファイルを相対パスのリストで指定します。例は `["./tests/setup.ts"]` です。JS・TS ファイルに対応し、拡張子に `c` または `m` の接頭辞も使えます。 |
| `vitest_coverage` | `false` | `true` で V8 カバレッジと `npm run test:coverage` を追加します。 |

### Chrome 拡張の名前とバージョン

以下の質問は `use_chrome_extension=true` のときに表示されます。ZIP の公開設定は [バージョン管理と公開](#バージョン管理と公開) にあります。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `chrome_extension_name` | `Test Extension` | Chrome の拡張機能に表示される名前。 |
| `chrome_extension_description` | `Test Chrome Extension` | 拡張機能の説明。 |
| `chrome_extension_version` | `project_version` の値 | Manifest V3 のバージョン。`0`〜`65535` の整数 1〜4 個をドットで区切ります。各要素の先頭ゼロと全要素がゼロの値は不可です。 |

### Tauri の名前と認証情報

以下の質問は `use_tauri=true` のときに表示されます。表に条件がある項目はその条件も必要です。ZIP、Updater、Homebrew の設定は [Tauri の公開](#tauri-の公開) にあります。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `tauri_package_name` | `project_name` の値 | Tauri の Cargo パッケージ名。64 文字以内で、小文字の英字から始まる kebab-case を指定します。 |
| `tauri_product_name` | `Test Tauri App` | アプリの表示名。`/`、`\`、`:`、`*`、`?`、`"`、`<`、`>`、縦棒は使用できません。 |
| `tauri_identifier` | `com.example.test` | アプリの識別子。`com.example.app` のように、英数字で始まり英数字・ハイフンを含められる要素をドットで 2 個以上つなぎます。 |
| `tauri_version` | `project_version` の値 | Tauri アプリの初期バージョン。SemVer 形式でプレリリースとビルドメタデータも指定できます。 |
| `tauri_credential_contract` | `false` | `true` で永続認証情報の保管を偽ストアで検証する OS 別テストを必須にします。 |
| `tauri_credential_legacy_migration` | `false` | `tauri_credential_contract=true` で表示。`true` で対象アプリ・OS ごとに承認された旧資格情報の移行を検証します。 |
| `tauri_credential_allow_legacy_race` | `false` | 認証情報の検証と旧資格情報の移行が有効なときに表示。旧版との同時更新で値が失われる挙動を明示承認済みの場合に限り `true` を選びます。 |
| `tauri_credential_retired_cleanup` | `false` | `tauri_credential_contract=true` で表示。`true` で完全に廃止した資格情報を猶予期間後に整理するテストを必須にします。 |

アイコンは初回生成後にプロジェクトで管理し、変更・削除は Copier 更新時にも保持されます。認証情報のテスト手順は生成先の `docs/tauri-credentials.md` にあります。 [Tauri 認証情報の検証ガイドのテンプレート](../%7B%25%20if%20use_tauri%20and%20tauri_credential_contract%20%25%7Dtauri-credentials.md%7B%25%20endif%20%25%7D.jinja)

## CI・セキュリティ・依存更新

### ネイティブ PR 検証

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_gh_actions_native_pr` | `false` | `use_rust` または `use_tauri` が有効なときに表示。`true` で通常の品質チェックに OS 別の検証を追加します。Rust CLI と Tauri の併用時は Tauri のネイティブ検証が加わり、ルートの Rust チェックも実行します。 |
| `use_native_pr_hook` | `false` | `use_gh_actions_native_pr=true` で表示。`true` で各ネイティブ PR ランナーから製品側の `scripts/native-pr-hook.sh` を前後に実行します。 |
| `tauri_native_pr_targets` | `[x86_64-pc-windows-msvc, aarch64-pc-windows-msvc, aarch64-apple-darwin]` | `use_tauri=true` かつネイティブ PR が有効なときに表示。[配布ターゲット](#配布ターゲット)から 1 件以上を重複なしで選びます。既存の Linux 品質チェックも実行します。 |
| `tauri_native_pr_distribution` | `false` | `use_tauri=true` かつネイティブ PR が有効なときに表示。`true` で対象ランナー上の Tauri ZIP 作成・展開・起動検証を追加します。 |

Rust CLI では `rust_release_targets` で対象を選びます。生成先の `docs/native-pr-checks.md` にフックと配布検証の手順があります。 [ネイティブ PR 検証ガイドのテンプレート](../%7B%25%20if%20use_gh_actions_native_pr%20%7C%20default%28false%29%20%25%7Dnative-pr-checks.md%7B%25%20endif%20%25%7D.jinja)

### セキュリティ検査と共通ポリシー

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_gh_actions_bandit` | `false` | `true` で Python の `src/` と `.github/scripts/` を PR・main への push・手動実行・週次で静的に検査します。有効化には `use_python=true` が必要です。 |
| `use_gh_actions_cargo_audit` | `false` | `true` でコミット済み `Cargo.lock` を PR・main への push・手動実行・日次で RustSec と照合します。有効化には Rust CLI または Tauri のどちらか一方が必要です。Bandit と同時に選ぶと、同じ Security Checks ワークフローで別ジョブとして実行します。 |
| `use_gh_actions_codeql` | `false` | `true` で CodeQL の Advanced setup 用ワークフローと導入手順を生成し、PR・main への push・週次で解析します。 |
| `codeql_languages` | `[actions]` | CodeQL が有効なときに表示。`actions`、`javascript-typescript`、`python`、`ruby`、`rust` から 1 件以上を選びます。製品と補助スクリプトの解析対象を指定します。 |
| `use_repo_template_policy` | `true` | `true` で Copier 管理ファイルや独自ワークフローの差分を PR で検査する共通ポリシーを生成します。 |
| `repo_template_policy_ruleset_source` | `false` | `use_repo_template_policy=true` で表示。`true` は組織の保護済み Ruleset の必須ワークフローを供給するリポジトリ向けで、初回導入が未完了なら検査が失敗します。`false` は採用先で検査を起動する通常構成です。 |

生成先の `docs/security-checks.md` と `docs/codeql.md` に実行・結果確認の手順があります。共通ポリシーの方式の選び方は [共通ポリシーの導入手順](../repo-template-policy-trust.md) を参照してください。

### Dependabot

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_dependabot_github_actions` | 下記の条件で決定 | `true` で GitHub Actions の依存を週次で更新する設定を追加します。 |
| `dependabot_root_npm_group_exclude_patterns` | `[]` | Chrome 拡張または Tauri で表示。ルート npm の `minor-and-patch` グループから外す依存名・パターンを文字列リストで指定します。例は `["pdfmake"]` です。空文字列や前後に空白がある値は使えません。 |

`use_dependabot_github_actions` は、次のいずれかが有効なら既定で `true`、それ以外は `false` です。

- Python、Rust CLI、Chrome 拡張、Tauri のいずれか
- 標準 Docker 品質チェック、標準 Docker Release、プロジェクト Docker パイプライン、通常 Release、Chrome 拡張 Release のいずれか
- CodeQL、Bandit、cargo-audit のいずれか

Docker と Docker Compose の更新設定は [Docker](#docker) にあります。

## バージョン管理と公開

公開する場合はプロジェクトに合う公開方式を一つ選びます。標準 Docker Release とプロジェクト Docker パイプラインは [Docker](#docker) を、採番・公開の手順は [リリースガイド](releases.md) を参照してください。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_version_management` | `true` | プロジェクトのバージョンを管理します。Python、Rust CLI、Chrome 拡張、Tauri では必須です。バージョンを持たない文書・設定のリポジトリでは `false` を選べます。公開は各公開ワークフローの回答で有効にします。 |
| `project_version` | `0.1.0` | `use_version_management=true` で表示。プロジェクトの初期バージョン。先頭ゼロやプレリリース・ビルドメタデータを含まない `MAJOR.MINOR.PATCH` 形式で指定します。 |
| `use_gh_actions_release` | `false` | バージョン管理が有効で標準 Docker Release が無効なときに表示。`true` で Git タグと GitHub Release を公開します。Rust CLI と Tauri の併用構成では使えません。 |
| `python_release_commit` | `main` | Python の通常 Release が有効で、Rust CLI・Chrome 拡張・Tauri を併用しないときに表示。`main` は採番コミットを main に保存し、`tag` は公開タグが指すコミットに保存します。main への変更に PR が必須なら `tag` を選びます。 |
| `use_gh_actions_chrome_extension_release` | `false` | Chrome 拡張とバージョン管理が有効なときに表示。`true` で配布用 ZIP を公開します。通常 Release・標準 Docker Release・プロジェクト Docker パイプラインとは排他です。 |
| `chrome_extension_release_package_root_directory` | `.` | Chrome 拡張 Release が有効なときに表示。ZIP にするパッケージのルート。空欄、絶対パス、`..` のパス要素は指定できません。 |
| `chrome_extension_release_notes` | `Chrome Extension distribution package for {version}.` | Chrome 拡張 Release が有効なときに表示。空でない公開ノートを指定し、`{version}` は公開するバージョンに置き換わります。 |

### 配布ターゲット

`rust_release_targets`、`tauri_native_pr_targets`、`tauri_release_targets` で選べる値です。Updater はこのうち Windows x64 と macOS ARM64 に対応します。

| 対象 | 選択肢 |
| --- | --- |
| Linux x64 | `x86_64-unknown-linux-gnu` |
| Windows x64 | `x86_64-pc-windows-msvc` |
| Windows ARM64 | `aarch64-pc-windows-msvc` |
| macOS ARM64 | `aarch64-apple-darwin` |

### Tauri の公開

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_gh_actions_tauri_build` | `false` | `use_tauri=true` で表示。`true` で Tauri 配布 ZIP を GitHub Release に公開します。通常 Release・標準 Docker Release・プロジェクト Docker パイプラインとは排他です。 |
| `tauri_release_commit` | `main` | Tauri と Tauri 公開が有効なときに表示。`main` は採番コミットを main に保存し、`tag` は公開タグが指すコミットに保存します。main への変更に PR が必須なら `tag` を選びます。 |
| `tauri_release_targets` | `[x86_64-pc-windows-msvc, aarch64-pc-windows-msvc, aarch64-apple-darwin]` | Tauri と Tauri 公開が有効なときに表示。[配布ターゲット](#配布ターゲット)から 1 件以上を重複なしで選びます。 |
| `tauri_release_native_hook` | `false` | Tauri 公開・ネイティブ PR・`use_native_pr_hook` が有効な Tauri で表示。`true` で公開前のビルドでも `scripts/native-pr-hook.sh` を実行します。 |
| `tauri_distribution_smoke` | `false` | Tauri と Tauri 公開が有効なときに表示。`true` で公開前に各ランナーで ZIP を展開し、プロセスが起動することを検証します。 |
| `tauri_distribution_smoke_script` | `""` | Tauri で公開または `tauri_native_pr_distribution` が有効なときに表示。`scripts/` または `tests/` 配下の `.sh` を指定すると、ZIP の展開後に製品固有の起動検証を実行します。 |
| `tauri_distribution_licenses` | `[]` | Tauri で公開または `tauri_native_pr_distribution` が有効なときに表示。ZIP や macOS バンドルに同梱するライセンス・NOTICE のリポジトリ相対 `.txt` / `.md` パスのリスト。同じファイル名は大文字・小文字の違いだけでも指定できません。 |
| `tauri_updater_targets` | `[]` | Tauri と Tauri 公開が有効なときに表示。署名付き安定版を配布する OS を `x86_64-pc-windows-msvc` と `aarch64-apple-darwin` から選びます。重複不可で、対象は `tauri_release_targets` にも必要です。空なら無効です。 |
| `tauri_updater_repository` | `""` | Tauri 公開で Updater 対象を選ぶと表示。安定版を公開する GitHub リポジトリを `owner/repository` 形式で指定します。 |
| `tauri_updater_public_key` | `""` | Tauri 公開で Updater 対象を選ぶと表示。Tauri の signer が生成した Base64 の公開鍵（`.pub` の内容）を指定します。 |
| `use_gh_actions_tauri_homebrew_notify` | `false` | Tauri と Tauri 公開が有効なときに表示。`true` で安定版公開後に別リポジトリの Tap を通知するジョブを追加します。`tauri_release_targets` に macOS ARM64 が必要で、通知の実行には GitHub の変数 `HOMEBREW_TAP_NOTIFY_ENABLED=true` も必要です。 |
| `homebrew_tap_repository` | `""` | Tauri で公開と Homebrew 通知が有効なときに表示。通知先を前後に空白のない `owner/repository` 形式で指定します。 |
| `homebrew_tap_workflow` | `update-casks.yml` | Tauri で公開と Homebrew 通知が有効なときに表示。通知先の main にあるワークフローを、ディレクトリを含まない `.yml` / `.yaml` ファイル名で指定します。 |

配布 ZIP にライセンスを添え、公開前に起動確認を行う例です。

```yaml
use_tauri: true
use_gh_actions_tauri_build: true
tauri_distribution_smoke: true
tauri_distribution_licenses: ["licenses/NOTICE.txt"]
```

ZIP の検証と製品フックは生成先の `docs/native-distribution-configuration.md` にあります。Updater の署名と Tap の通知の手順も、配布機能を選ぶと生成されます。 [Rust・Tauri の共通品質・配布設定のテンプレート](../%7B%25%20if%20use_rust%20or%20%28use_tauri%20and%20%28use_gh_actions_tauri_build%20or%20tauri_native_pr_distribution%29%29%20%25%7Dnative-distribution-configuration.md%7B%25%20endif%20%25%7D.jinja)、[リリースガイドの生成先文書一覧](releases.md#生成先で読む文書)

## Docker

Docker は言語構成と独立して選べます。標準構成ではプロジェクト側で `Dockerfile` を用意します。生成先の `docs/docker-build-context.md` にコンテキストの設定、品質チェックと公開前の検証手順があります。 [Docker のビルドコンテキストガイドのテンプレート](../%7B%25%20if%20use_docker%20%25%7Ddocker-build-context.md%7B%25%20endif%20%25%7D.jinja)

### 基本設定と依存更新

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_docker` | `false` | `true` で `.dockerignore` を生成し、Docker 品質チェックや公開を選べます。 |
| `use_dependabot_docker` | `true` | `use_docker=true` で表示。Dockerfile のベースイメージを Dependabot で監視します。 |
| `use_dependabot_docker_compose` | `false` | `true` で Docker Compose の参照イメージを Dependabot で監視します。`use_docker` の設定にかかわらず指定できます。 |
| `docker_build_context_rules` | `[]` | `use_docker=true` で表示。既定の `.dockerignore` に追加する単行パターンのリスト。リポジトリの各ビルドコンテキストから相対で、先頭 `!` は許可、通常のパターンは除外です。絶対パスや `.`・`..`・`.git` のパス要素は不可で、既定の秘密情報除外は上書きできません。 |

ルートのコンテキストに `build.rs` を含める例です。

```yaml
use_docker: true
docker_build_context_rules: ["!build.rs"]
```

### 標準 PR 品質チェック

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_gh_actions_docker_quality` | `false` | `use_docker=true` で表示。`true` で Docker の PR ビルドと任意の起動検証を追加します。プロジェクト Docker パイプラインとは排他です。 |

以下の質問は `use_gh_actions_docker_quality=true` のときに表示されます。表に条件がある項目はその条件も必要です。

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `dockerfile_path` | `Dockerfile` | PR でビルドする Dockerfile のリポジトリルートからの相対パス。空欄、絶対パス、`..` のパス要素は不可です。 |
| `docker_build_context` | `.` | PR ビルドのローカルディレクトリ。リポジトリルートからの相対パスで、空欄、絶対パス、`..` や `.git` のパス要素、URL、Git リモート、標準入力の `-` は不可です。サブディレクトリを選ぶと直下にも `.dockerignore` を生成します。 |
| `docker_smoke_command` | `""` | ビルド後のコンテナで実行するコマンド。空なら実行を省略します。標準 Docker Release でも設定値を使います。 |
| `docker_quality_platforms` | `[]` | `linux/amd64`、`linux/arm64` を複数選択できます。空なら Ubuntu の単一ジョブです。 |
| `docker_quality_arm_mode` | `native` | `docker_quality_platforms` に `linux/arm64` があるときに表示。`native` は ARM64 ランナー、`qemu` は AMD64 ランナー上の QEMU を使います。 |
| `docker_quality_test_target` | `""` | runtime イメージより先にビルドするテスト用ステージ。空なら省略します。名前は英字で始まり、以降に英数字・`_`・`.`・`-` を使えます。 |
| `docker_quality_smoke_offline` | `false` | `true` で標準コンテナ内スモークの `docker run` に `--network none` を追加します。 |
| `use_docker_quality_hook` | `false` | `true` で製品側の `.github/scripts/docker-quality-hook.sh` を `before`、`after`、`cleanup` で呼び出します。 |

### 標準 Docker Release

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_gh_actions_docker_release` | `false` | Docker とバージョン管理が有効なときに表示。`true` で Docker Hub または Amazon ECR にイメージを公開し、GitHub Release を作成します。Rust CLI と Tauri の併用構成では使えません。 |
| `docker_release_platforms` | `[]` | Docker・バージョン管理・標準 Docker Release が有効なときに表示。`linux/amd64`、`linux/arm64` から選びます。空ならランナーのネイティブアーキテクチャです。 |
| `docker_release_smoke_offline` | `false` | Docker・バージョン管理・標準 Docker Release が有効なときに表示。`true` で標準スモークと追加の argv スモークの `docker run` に `--network none` を追加します。 |
| `docker_release_push_only` | `false` | 標準 Docker Release が有効なときに表示。`true` で main への push に限定し、手動起動を外します。 |
| `docker_release_unittest` | `false` | 標準 Docker Release が有効なときに表示。`true` で公開前に `tests/` の Python 標準 `unittest` を実行します。アプリ向け Python 設定は不要です。 |
| `docker_release_rust_locked_quality` | `false` | 標準 Docker Release と Rust CLI が有効なときに表示。`true` で公開前の Clippy とテストを既存の `Cargo.lock` に固定します。 |
| `docker_release_additional_smokes` | `[]` | 標準 Docker Release が有効なときに表示。標準スモークに続けて検証用イメージで実行するコマンドの argv リスト。各コマンドに空でない単行文字列の引数を 1 件以上指定します。例は `[[my-app, --help]]` です。 |
| `docker_release_smoke_script` | `""` | 標準 Docker Release が有効なときに表示。検証用イメージ `release-check` を受け取るリポジトリ相対の `.sh` パス。空なら省略します。絶対パス、`.`・`..`・`.git` のパス要素は指定できません。 |

### 公開先と共通の採番設定

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_aws_ecr` | `false` | `use_docker=true` で表示。標準 Docker Release で `true` は Amazon ECR、`false` は Docker Hub を使います。プロジェクト Docker パイプラインは Docker Hub 専用です。 |
| `aws_account_id` | `0000000000` | `use_aws_ecr=true` で表示。公開先の AWS アカウント ID を文字列で指定します。 |
| `aws_region` | `us-east-1` | `use_aws_ecr=true` で表示。公開先の AWS リージョン。 |
| `docker_registry` | `docker` | `use_docker=true` で表示。Docker Hub の名前空間、または ECR のレジストリホストを指定します。 |
| `docker_image_name` | `test` | `use_docker=true` で表示。公開する Docker イメージ名。 |
| `docker_login_username` | `docker_registry` の値 | 標準 Docker Release が有効かつ ECR が無効なときに表示。Docker Hub のログインユーザー名。名前空間と異なるときに上書きします。 |
| `use_dockerhub_legacy_token` | `false` | 標準 Docker Release またはプロジェクト Docker パイプラインが有効で、ECR が無効なときに表示。`true` で `DOCKERHUB_TOKEN` が未設定の場合に旧 `DOCKER_TOKEN` を使います。移行期間向けです。 |
| `docker_release_tag_prefix` | `""` | 標準 Docker Release またはプロジェクト Docker パイプラインが有効なときに表示。GitHub の公開タグの接頭辞を空文字列または `v` から選びます。Docker イメージのタグには付きません。 |
| `docker_release_classification_job` | `release-classification` | 標準 Docker Release またはプロジェクト Docker パイプラインが有効なときに表示。分類ワークフローの既存チェック名に合わせて `release-classification` または `check` を選びます。 |
| `docker_project_version_scheme` | `semver` | 標準 Docker Release またはプロジェクト Docker パイプラインが有効なときに表示。`semver` はプロジェクトの SemVer を採番し、`upstream-revision` は上流版を保って revision を管理します。`upstream-revision` は Chrome 拡張や Tauri と併用できません。 |
| `docker_skip_classify` | `false` | 両 Docker 公開方式の `upstream-revision` で表示。`true` で分類ワークフロー自体の生成を省きます。 |
| `docker_project_revision_path` | `revision` | 両 Docker 公開方式の `upstream-revision` で表示。リポジトリ相対の `revision` ファイルで、サブディレクトリ名には英数字・`_`・`-` を使えます。通常はファイルがなければ `r0` として扱います。`docker_project_authored_revision=true` で `docker_project_build` を指定する構成では、ファイルがなければサフィックスなし、明示した `r0` はサフィックスに残ります。 |
| `docker_project_upstream_version_format` | `semver` | 両 Docker 公開方式の、自動採番する `upstream-revision` で表示。`semver` は通常の上流 SemVer、`semver-python` は `3.9.6-python3.14` のような Python バリアント付き上流タグを扱います。 |
| `docker_project_initial_revision_zero` | `false` | 両 Docker 公開方式の、自動採番する `upstream-revision` で表示。`true` で自動採番済みの履歴や明示的な後続 revision がなければ、初回の候補を `r0`（無サフィックス）にします。タグが使用済みなら次の未使用 revision を選びます。 |

Python バリアント付きの上流タグを保つ標準 Docker Release の例です。公開先と上流版の設定は [リリースガイド](releases.md#採番から公開まで) を参照してください。

```yaml
use_docker: true
use_gh_actions_docker_release: true
docker_project_version_scheme: upstream-revision
docker_project_upstream_version_format: semver-python
```

### プロジェクト Docker パイプライン

| 変数名 | 既定値 | 何が変わるか・選び方 |
| --- | --- | --- |
| `use_gh_actions_docker_project_pipeline` | `false` | Docker とバージョン管理が有効なときに表示。`true` で製品側の宣言やフックを使って検証し、一つ以上のイメージを Docker Hub に公開します。他の公開ワークフロー、標準 Docker 品質チェック、ECR とは排他で、Rust CLI と Tauri の併用構成でも使えません。 |
| `docker_project_login_username` | `docker_registry` の値 | プロジェクト Docker パイプラインが有効なときに表示。Docker Hub のログインユーザー名。名前空間と異なる場合は空でないユーザー名を指定します。 |
| `docker_project_release_layout` | `single` | プロジェクト Docker パイプラインの `upstream-revision` で表示。`single` は単一イメージ、`base-process` は base → process の順で公開する既存構成向けです。 |
| `docker_project_authored_revision` | `false` | プロジェクト Docker パイプラインの `upstream-revision` で `base-process` を選んだときに表示。`true` で `version` と `revision` を製品側で編集し、自動増分を止めます。`docker_project_filter_release_push=true` が必要です。 |
| `docker_project_build` | `{}` | プロジェクト Docker パイプラインの `upstream-revision` で `single` または製品側で revision を編集する構成に表示。イメージごとの Dockerfile・ビルド引数・スモークなどをマッピングで宣言します。空でない設定には、Python・Rust CLI・Chrome 拡張・Tauri を有効にせず、`version` ファイルを使う構成が必要です。 |
| `docker_project_release_paths` | `[]` | プロジェクト Docker パイプラインが有効なときに表示。公開計画に含める追加ファイルのリポジトリ相対パスのリスト。glob、`.`・`..`・`.git` のパス要素は使えません。 |
| `docker_project_filter_release_push` | `false` | プロジェクト Docker パイプラインが有効なときに表示。`true` で main への push による起動を公開計画の入力パスに絞ります。`docker_project_authored_revision=true` で `docker_project_build` を指定する構成以外では、`.github/release.json`、`.github/workflows/**`、`.github/scripts/**` の変更も起動対象になります。手動起動は利用できます。 |

単一イメージのビルドを宣言する例です。Dockerfile の配置、`images` のキー、引数、スモーク、フックの契約は生成先の `docs/docker-project-pipeline.md` にあります。 [プロジェクト Docker パイプラインのガイドのテンプレート](../%7B%25%20if%20use_gh_actions_docker_project_pipeline%20%25%7Ddocker-project-pipeline.md%7B%25%20endif%20%25%7D.jinja)

```yaml
use_docker: true
use_gh_actions_docker_project_pipeline: true
docker_project_version_scheme: upstream-revision
docker_project_release_paths: [Dockerfile]
docker_project_build:
  images:
    extended:
      dockerfile: Dockerfile
```

## この一覧の更新

`copier.yml` でユーザー向けの設定を追加・削除したときは、このページの該当節も同じ変更で更新します。`default`、`choices`、`when`、`validator` を変更した場合は、表の値・表示条件・入力制約と設定例を照合します。Copier の制御キーや、生成時だけ記録する内部メタデータは回答表の対象外です。
