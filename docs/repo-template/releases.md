# リリースガイド

バージョン管理と公開は別々に選べます。`use_version_management` は Python・Rust・Chrome 拡張・Tauri で必須です。バージョンを持たない文書や設定のリポジトリでは無効にできます。

## 公開方式を選ぶ

公開する場合は、構成に合うワークフローを一つ選びます。

| Copier の回答 | 公開内容 |
| --- | --- |
| `use_gh_actions_release` | Git タグと GitHub Release |
| `use_gh_actions_docker_release` | Docker Hub または Amazon ECR のイメージと GitHub Release |
| `use_gh_actions_docker_project_pipeline` | プロジェクトの宣言やフックに従う単一の Docker Hub イメージと GitHub Release |
| `use_gh_actions_chrome_extension_release` | Chrome 拡張の配布用 ZIP |
| `use_gh_actions_tauri_build` | Tauri アプリの配布用 ZIP |

Rust CLI と Tauri を併用する構成で公開する場合は `use_gh_actions_tauri_build` を選びます。公開時は両方の Cargo プロジェクトのバージョンを揃え、ZIP には Tauri アプリを収録します。

## 採番から公開まで

1. PR の品質チェックを実行し、squash merge します。
2. ワークフローが最新の `main` を読み、対象のマージ済み PR を選んで採番します。
3. 採番コミットを指すタグを作成し、同じ Actions 実行内で成果物をビルド、検証、公開します。

SemVer と Chrome 拡張は最後にマージされた対象 PR の分類を使います。upstream-revision の標準構成では、新しい squash merge があれば文書だけの変更でも現在の `main` 全体を分類ラベルなしで公開します。公開入力を限定する構成や手動実行は、生成先の `docs/docker-project-pipeline.md` を参照してください。

Docker の自動採番の upstream-revision で、上流タグが `3.9.6-python3.14` のように Python バリアントを含む場合は `docker_project_upstream_version_format: semver-python` を指定します。公開タグにはバリアントを含めます。安定版かどうかはバリアントの前の SemVer で判定し、同じ SemVer 内で Python のバージョンが上がった場合も revision を初期化します。`3.9.6-rc.1-python3.14` はプレリリースとして扱います。

新規プロジェクトでこの形式を使う場合は、最初のコミット前に `version` に完全な上流タグを書きます。既存プロジェクトで有効にする場合は、採番の基準になる履歴上の上流タグも同じ形式であることを確認します。

公開には、標準の `GITHUB_TOKEN` で公開タグを作成できる設定が必要です。採番コミットを `main` に保存する既定方式では、`main` とタグを同時に push できる必要があります。GitHub が必要な push を拒否した場合は公開を停止します。

`main` への変更に PR が必須の場合、標準 Python Release では `python_release_commit=tag`、Tauri 配布では `tauri_release_commit=tag` を選べます。採番済みのマニフェストとロックファイルは公開タグが指すコミットから取得します。既存の利用先を `main` から切り替える手順は、生成先の `docs/release.md` を参照してください。

## Rust・Tauri の配布対象

- **Rust CLI** の通常 Release・Docker Release では `rust_release_targets` で Linux x64（既定）、Windows x64・ARM64、macOS ARM64 を選べます。公開前に対象ランナーでアーカイブの展開・起動と SHA-256 を検証します。
- **Tauri** の配布対象は `tauri_release_targets` で選びます。既定は Windows x64・ARM64、macOS ARM64 で、Linux x64 も選べます。`tauri_distribution_smoke=true` で、対象ランナー上で ZIP を展開し起動を検証します。製品固有の WebView 起動確認は `tauri_distribution_smoke_script` で指定します。
- **Tauri 公式 Updater** の署名付き安定版配布は `tauri_updater_targets` で Windows x64・macOS ARM64 を選べます。既定では無効です。
- **Homebrew Tap** への通知は `use_gh_actions_tauri_homebrew_notify` で追加できます。安定版公開後に別リポジトリの Tap が通知を受け、配布物を検証して Cask を更新します。

## 生成先で読む文書

選択した機能に応じて、対応する文書が生成されます。

| 知りたいこと | 生成されたプロジェクト内のファイル |
| --- | --- |
| 公開条件、リリース分類とラベル、投稿者とメンテナーの手順 | `CONTRIBUTING.md` |
| 公開設定、採番、再実行と復旧、配布フック、Copier 更新 | `docs/release.md` |
| Docker イメージの宣言とフック | `docs/docker-project-pipeline.md` |
| Tap の通知先、資格情報、失敗時の対応 | `docs/homebrew-tap-notification.md` |
| Updater の鍵、公開手順、共通ダイアログ | `docs/tauri-updater.md` |
