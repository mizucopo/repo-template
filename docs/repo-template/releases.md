# リリースガイド

バージョン管理と公開は別々に選べます。空でない `project_version` は Python・Rust・Chrome 拡張・Tauri で必須です。バージョンを持たない文書や設定のリポジトリでは空欄を指定します。

## 公開方式を選ぶ

`release_type` は既定で `none`（公開なし）です。公開する場合は以下の方式を一つ選びます。

| Copier の回答 | 公開内容 |
| --- | --- |
| `release_type=standard` | Git タグと GitHub Release |
| `release_type=docker` | Docker Hub または Amazon ECR のイメージと GitHub Release |
| `release_type=chrome-extension` | Chrome 拡張の配布用 ZIP |
| `release_type=tauri` | Windows・macOS・Linux の配布用 ZIP |

Rust CLI と Tauri を併用する構成で公開する場合は `release_type=tauri` を選びます。公開時は両方の Cargo プロジェクトのバージョンを揃え、Tauri アプリを配布します。

## 採番から公開まで

### 図1 標準（Docker なし）

```mermaid
flowchart TD
    review["PR の変更内容を確認"] --> ci["PR の品質チェック（CI）"]
    ci -->|成功| merge["main に squash merge"]
    ci -->|失敗| fix["PR を修正して CI を再実行"]
    fix --> ci
    merge --> start["main への push で Release ワークフローが起動"]
    start --> history["対象 PR と前回の採番記録を確認"]
    history --> eligible{"対象 PR と release:* ラベルがある？"}
    eligible -->|いいえ| skip["採番・公開をスキップ"]
    eligible -->|はい| number["採番し、バージョンファイルと該当するロックファイルを同期"]
    number --> build["同じ候補 SHA で必要なビルド・検証"]
    build -->|失敗・中断| stop["正式 Git タグを発行せず停止"]
    build -->|全件成功| confirm["main と版の競合を再確認"]
    confirm -->|競合あり| stop
    confirm -->|競合なし| tag["検証済み SHA に正式 Git タグを発行"]
    tag --> release["検証済み成果物を添付して GitHub Release を公開"]
    release --> pages["Releases 一覧と個別の Release ページに掲載"]
```

SemVer と Chrome 拡張は、最後に squash merge された対象 PR の `release:patch`、`release:minor`、`release:major` のいずれかで採番します。分類ラベルがない場合は採番・公開をスキップします。未定義の `release:*` ラベル、複数の分類ラベル、PR 本文の分類理由の欠落はエラーになります。分類の基準は生成先の `CONTRIBUTING.md` を参照してください。Chrome 拡張と Tauri では、それぞれの公開ワークフローが同じ流れで配布物を検証します。

たとえば [prefect-flows の設定](https://github.com/mizucopo/prefect-flows/blob/main/.github/release.json)で、前回の採番が `1.2.3`、今回の PR が `release:patch` なら、採番元の `pyproject.toml` にある `[project].version` を `1.2.4` に更新し、`uv.lock` 内の `prefect-flows` のバージョン欄を同じ値に同期します。そのコミットを検証し、成功後に同じ SHA へ `1.2.4` タグを付けて GitHub Release に掲載します。

通常は検証後に標準の `GITHUB_TOKEN` で採番コミットと正式タグを同時に push し、採番結果を `main` に反映します。標準 Python Release では、候補作成時に [`GITHUB_REF_PROTECTED`](https://docs.github.com/en/actions/reference/workflows-and-actions/variables) が `true` なら、採番コミットを指すタグだけを push します。PR 必須以外の保護やルールセットも対象です。`false` なら通常どおり `main` にも反映します。再実行では候補に記録した採番先を維持します。

Tauri 配布では `main` に採番コミットを保存し、正式タグと同時に push します。以前のタグによる採番記録は次回の採番に使うため保持してください。GitHub が必要な push を拒否すると公開は停止します。設定・移行・失敗時の再実行は、[生成先の `docs/release.md`](#生成先で読む文書) を参照してください。

### 図2 Docker の単一イメージ公開

```mermaid
flowchart TD
    merge["PR の変更内容を確認し、CI 成功後に main へ squash merge"]
    merge --> start["main への push で Docker の公開ワークフローが起動"]
    start --> eligible{"対象 PR に分類ラベルがある？"}
    eligible -->|いいえ| skip["採番・公開をスキップ"]
    eligible -->|はい| classification{"ラベルと分類理由の検証に成功？"}
    classification -->|いいえ| invalid["分類エラーで停止"]
    classification -->|はい| number["設定で宣言したバージョンファイルを読み、採番・同期"]
    number --> build["同じ候補 SHA でイメージをビルド・検証"]
    build -->|失敗・中断| stop["正式 Git タグと配布用イメージタグを発行せず停止"]
    build -->|全件成功| confirm["main と版の競合を再確認"]
    confirm -->|競合あり| stop
    confirm -->|競合なし| tag["検証済み SHA に正式 Git タグを発行"]
    tag --> image["検証済みダイジェストを配布用の固定タグで公開"]
    image --> release["GitHub Release を公開し、イメージの取得方法を掲載"]
```

Docker Release は main への push と main からの手動実行に対応します。分類と採番の条件を満たす場合、ルートの `Dockerfile` から `linux/amd64` と `linux/arm64` をビルドし、同じタグで公開します。

- n8n-extended と prefect-worker のような upstream-revision 構成でも、最新の対象 PR に分類ラベルがあれば、`version` の上流版を維持して `revision` を自動採番します。[n8n-extended の公開設定](https://github.com/mizucopo/n8n-extended/blob/main/.github/release.json)・[prefect-worker の公開設定](https://github.com/mizucopo/prefect-worker/blob/main/.github/release.json)
- 独自の SemVer を使う [samba-client](https://github.com/mizucopo/samba-client/blob/main/.github/release.json) は、図1と同様に対象 PR の分類ラベルに従い、採番結果を `version` に書き込みます。

Docker の `:latest` は、設定で有効にした場合に安定版のイメージを指すよう更新する可変タグです。GitHub の Releases 一覧の **Latest** は GitHub Release に付く表示です。稼働環境へのデプロイが必要な場合は別工程です。

Docker の自動採番の upstream-revision で、上流タグが `3.9.6-python3.14` のように Python バリアントを含む場合は `docker_version_scheme: upstream-revision-python` を指定します。公開タグにはバリアントを含めます。安定版かどうかはバリアントの前の SemVer で判定し、同じ SemVer 内で Python のバージョンが上がった場合も revision を初期化します。`3.9.6-rc.1-python3.14` はプレリリースとして扱います。

新規プロジェクトでこの形式を使う場合は、最初のコミット前に `version` に完全な上流タグを書きます。既存プロジェクトで有効にする場合は、採番の基準になる履歴上の上流タグも同じ形式であることを確認します。

### 公開結果を確認する

| 確認先 | 確認できるもの |
| --- | --- |
| [prefect-worker の Tags 一覧](https://github.com/mizucopo/prefect-worker/tags) | Git タグと、タグが指す採番済みコミット |
| [prefect-worker の Releases 一覧](https://github.com/mizucopo/prefect-worker/releases) | 公開済みの GitHub Release の一覧 |
| [prefect-worker の個別 Release ページ](https://github.com/mizucopo/prefect-worker/releases/tag/3.9.6-python3.14-r1) | その版のリリースノートとイメージの取得方法。ZIP などを配布する構成では、その版の配布物も個別ページに掲載されます。 |

例の Git タグは `3.9.6-python3.14-r1` です。同じ文字列を固定タグに使った Python 3.14 バリアントの単一イメージは、次のコマンドで取得できます。

```sh
docker pull mizucopo/prefect-worker:3.9.6-python3.14-r1
```

## 失敗した公開を再試行する

- 正式タグ発行前に失敗した場合は、元の Actions run の失敗ジョブを再実行します。同じ候補 SHA と版を使います。確定前に `main` の更新や版の競合が見つかった場合は停止します。後続の main push で起動した run、または対象 workflow が許す場合は main の手動実行で、新しい候補を作成・検証します。
- 正式タグ発行後にアップロードや公開が失敗した場合は、元の run の失敗ジョブを再実行します。同じタグ、SHA、検証済み成果物を使い、不足した公開工程を続けます。Git タグ、GitHub Release、Docker の `:latest` はそれぞれ別の工程です。

操作は [GitHub Actions の再実行手順](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs) と [生成先の `docs/release.md`](#生成先で読む文書) を参照してください。

## Rust・Tauri の配布対象

- **Rust CLI** の通常 Release・Docker Release では Linux x64、Windows x64・ARM64、macOS ARM64 の全4種類を配布します。公開前に対象ランナーでアーカイブの展開・起動と SHA-256 を検証します。
- **Tauri** は Linux x64、Windows x64・ARM64、macOS ARM64 の製品 ZIP 4本を同じ Release に添付します。GitHub が自動表示する Source code 2件は製品 ZIP に含めません。各ランナーが ZIP を展開してアプリを起動し、`tests/gui-smoke.sh` があれば続けて実行します。Linux の ZIP には AppImage が入ります。
- **更新画面** からは、現在の OS とアーキテクチャに合う最新安定版の ZIP をOS 標準の「名前を付けて保存」ダイアログで指定した場所に保存できます。展開と導入は利用者が行います。旧版からの最初の移行では [手動更新の案内](usage.md#旧版で先に確認すること) を用意してください。
- **Homebrew Tap** への通知は `homebrew_tap_repository` に通知先を指定して追加します。安定版公開後に通知を受けた Tap が、アプリと同じ macOS ARM64 用 ZIP を検証して Cask を更新します。

## 生成先で読む文書

選択した機能に応じて、対応する文書が生成されます。

| 知りたいこと | 生成されたプロジェクト内のファイル |
| --- | --- |
| 公開条件、リリース分類とラベル、投稿者とメンテナーの手順 | `CONTRIBUTING.md` |
| 公開設定、採番、再実行と復旧、配布フック、Copier 更新 | `docs/release.md` |
| Docker のビルド入力と検査 | `docs/docker-build-context.md` |
| Tap の通知先、資格情報、失敗時の対応 | `docs/homebrew-tap-notification.md` |
| 更新画面の組み込み、旧版からの移行、配布 ZIP の選択と保存の確認 | `docs/tauri-updater.md` |
