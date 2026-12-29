# リリースガイド

[バージョン管理と公開](copier-options.md#バージョン管理と公開)は別々に選べます。公開する場合は、生成先の `CONTRIBUTING.md` で分類基準を、`docs/release.md` で設定と復旧手順を確認してください。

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

通常の品質チェックとレビューを経て `main` に squash merge します。公開は `main` への push または `main` を指定した手動実行で始まります。前回採番以降の最後のマージ済み PR を、`main` の履歴とマージイベントで特定します。証拠が不十分な場合は停止します。

```mermaid
flowchart TD
    pr{"新しい対象 PR の分類"} -->|対象なし・ラベルなし| skip["採番・公開をスキップ"]
    pr -->|未知・複数・理由なし| error["分類エラーで停止"]
    pr -->|有効| number["現在の main 全体を採番<br/>候補 SHA を固定"]
    number --> verify{"候補の検証成功かつ<br/>main と版の競合なし？"}
    verify -->|いいえ| stop["正式タグ発行前に停止"]
    verify -->|はい| protected{"標準 Python 単独で<br/>main 保護あり？"}
    protected -->|はい| tag["注釈付きタグのみ push"]
    protected -->|いいえ| both["main と注釈付きタグを<br/>同時に push"]
    both -->|成功| publish["検証済みの内容を公開"]
    tag -->|成功| publish
```

- 公開には `release:patch`・`release:minor`・`release:major` の一つと PR 本文の分類理由が必要です。過去の分類には戻らず、未公開の変更は次の公開対象に含めます。
- `.github/release.json` の宣言に従って採番コミットでバージョンとロックファイルを同期し、同じ run で必要なビルドと検証を行います。標準 Python 単独では `pyproject.toml` と `uv.lock` が必要です。標準の `GITHUB_TOKEN` に候補 ref と図の push に必要な権限を与えます。拒否された場合は保護を回避せず停止します。
- タグだけを送るのは `release_type=standard` で Python を使い、Rust・Chrome 拡張・Tauri を併用せず、[`GITHUB_REF_PROTECTED`](https://docs.github.com/en/actions/reference/workflows-and-actions/variables) が `true` の場合です。PR 必須以外のルールセットも含み、再実行時も記録済みの採番先を使います。Tauri 配布では必ず `main` に反映します。旧方式の採番タグも次回のために保持してください。

### Docker の公開

`release_type=docker` では、[Docker の検査](copier-options.md#pr-品質チェック)と公開を次の順で行います。

```mermaid
flowchart TD
    sha["採番した候補 SHA"] --> build["QEMU と Buildx で<br/>AMD64・ARM64 をビルド"]
    build --> digest["両環境と digest を照合<br/>候補を取得・必要なら起動"]
    digest -->|検証成功・競合なし| tag["main と正式 Git タグを確定"]
    tag --> image["検証済みダイジェストに<br/>配布用の固定タグを付与"]
    image --> release["イメージと配布案内を照合<br/>GitHub Release を公開"]
    release -->|最新の完成済み安定版| latest["GitHub Latest と<br/>設定済みの latest を更新"]
```

GitHub の Tags で採番コミットを、Releases の個別ページで成果物と固定タグ付きの `docker pull` コマンドを確認します。GitHub の **Latest** は Release の表示、Docker の `:latest` は可変タグです。稼働環境へのデプロイは別工程です。

新しい Docker の Git タグには `v` を付けず、既存タグは維持します。`docker_version_scheme` が `semver` なら分類に従って採番し、上流版を使う両方式では上流版を保って `revision` を進めます。採番履歴も明示した後続番号もない場合は `r0`（上流タグそのもの）から未使用の番号を探します。

`upstream-revision-python` では `3.9.6-python3.14` のように Python 版を含む完全な上流タグを使います。安定版の判定は前半の SemVer に従い、`3.9.6-rc.1-python3.14` はプレリリースです。Python 版だけが上がっても改訂番号を初期化します。新規なら初回コミット前に[採番元](../../includes/release_config_paths.yml.jinja)（言語未選択なら `version`）に完全なタグを記入し、移行時は採番の基準になる履歴も同形式か確認します。

## 失敗した公開を再試行する

元の Actions run の[失敗ジョブを再実行](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)します。実行履歴、成果物、必要なダイジェストが残っていることが前提です。

- **正式タグ発行前**は同じ候補 SHA と版を検証します。`main` の更新や版の競合があれば、後続の push または手動実行で新しい候補を検証します。
- **発行後**は同じタグと検証済み成果物で未完了の工程だけを再開します。公開済みの配布物を上書きせず、最新の安定版を巻き戻しません。
- **Docker** の所有元を示す参照は、公開と必要な Latest 更新が成功し、Release 本文に採番 SHA・固定タグとダイジェストの対応を保存して読み戻してから、SHA が一致するものだけ削除します。復元には記録と公開計画、全イメージの現在のダイジェストの一致が必要です。

## Rust・Tauri の配布対象

[共通の4環境](copier-options.md#配布ターゲット)でビルドし、各ランナーで展開・起動を確認します。

- **Rust CLI** は通常 Release・Docker Release で全アーカイブと SHA-256 を検証して配布します。
- **Tauri** は製品 ZIP 4本を同じ Release に添付します。自動表示の Source code 2件は含めません。Linux では ZIP 内の AppImage を起動します。`tests/gui-smoke.sh` があれば標準検査後に実行します。
- **更新画面** からは、現在の OS とアーキテクチャに合う最新安定版の ZIP を OS 標準の「名前を付けて保存」ダイアログで指定した場所に保存できます。展開と導入は利用者が行います。旧版からの最初の移行では [手動更新の案内](usage.md#旧版で先に確認すること) を用意してください。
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
