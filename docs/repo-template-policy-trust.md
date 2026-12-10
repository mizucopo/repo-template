# 共通ポリシーの信頼境界と導入手順

共通ポリシーは、Copier が生成したワークフロー、CI 補助スクリプト、ツールチェーン、マニフェストの一部の共通キーを検査します。採用先の回答と固定リビジョンから、正本の `main` を使って再生成した結果と新しい変更を比較します。既存の差分は保持され、通常の Copier 更新で生成結果と一致する変更は通過します。

- 検査は言語・Docker・公開の有無に関係なく既定で有効です。無効にしていた採用先では、導入 PR で `use_repo_template_policy=true` を設定し、設定と既存差分をレビューします。
- 製品のソース、依存関係、ロックファイル、バージョン・識別子、テストや公開で使う固有データは採用先で管理します。
- 共通設定に変更が必要な場合は、repo-template 側で共通プロファイルや製品固有フックを追加します。採用先で新しい例外を追加する変更や、回答だけで既存の共通ワークフロー・検査を削除する変更は検査で拒否します。既存の例外は、共通実装への移行が済んだものから削除します。

## 通常版の検査

既定で生成する通常版では、`repo-template-policy-pr.yml` が `pull_request` の作成・再オープン・更新・ドラフト解除・編集を受け取り、トークン権限を付けずに通知します。通知の完了を受けて、既定ブランチの `repo-template-policy.yml` が `workflow_run` で検査を実行します。通知元ワークフローの成果物、キャッシュ、実行結果への依存はありません。フォークを含め、GitHub APIで実行元のリポジトリID、ブランチ、ヘッドSHAに一致するオープン中のPRを照合します。

`repo-template-policy-scheduled.yml` は毎時23分（UTC）に既定ブランチから同じ検査を呼び出します。GitHub APIで既定ブランチ宛てのオープン中のPRを列挙するため、PR内で通知定義が変更・削除された場合や、フォークからの通知が承認待ちの場合も検査できます。すぐ検査するには Actions の **Repository Template Policy** で既定ブランチを選び、**Run workflow** を実行します。

検査は `github.sha` が指す既定ブランチの検査コードと正本テンプレートを使います。候補のマージコミットはGitオブジェクトとして取り込み、第1親を既定ブランチのSHA、第2親を選択したPRのヘッドSHAと照合します。PRの特定、候補の取得、照合の失敗は検査の失敗として記録します。複数PRを調べる実行では、失敗があっても別のPRの検査を続けます。APIとGitの認証には読み取り権限だけを使います。

各PRの番号、ヘッドSHA、検査結果は Actions の **Repository Template Policy** または **Scheduled Repository Template Policy** の実行概要に表示されます。PRに表示される **Repository Template Policy PR Event** は通知の実行結果です。定期実行はGitHubの負荷によって遅延・欠落することがあり、公開リポジトリでは活動が60日間ない場合に無効化されます。実行概要に対象PRの結果がまだない場合は、既定ブランチから手動で実行できます。 [GitHubの定期実行の仕様](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

## 通常版の移行と確認

1. レビュー済みの上流リビジョンから Copier で `repo-template-policy.yml`、`repo-template-policy-pr.yml`、`repo-template-policy-scheduled.yml` を生成・更新します。導入PRでは生成結果と差分を確認します。新しい検査は定義が既定ブランチに入った後に始まります。
2. 代表リポジトリで、同一リポジトリとフォークからPRを開き、再オープン、更新、ドラフト解除、編集で通知と検査が開始されることを確認します。Actions の検査結果を対象PRのヘッドSHAと照合し、正規の差分は成功し、管理対象ファイルの未承認差分は失敗することを確認します。通知定義に未承認差分がある検証用PRは、定期または手動の検査からも検出されることを確認します。
3. 代表リポジトリでの確認後、残りの採用先に同じ Copier 更新を行い、既定ブランチへの反映後に各リポジトリの検査結果を確認します。通常版の移行のために GitHub のイベント許可設定を追加する必要はありません。

## マージ条件

通常版の実行は、候補コミットに結び付く必須ステータスチェックの代わりにはなりません。チェック名や GitHub Actions App の指定だけでマージを強制できるとは扱わず、以下の構成から選びます。

| 所有形態 | 選べる構成 |
| --- | --- |
| 個人所有 | 組織の必須ワークフローは使えません。通常チェックを残し、独立したレビュアーがいる場合はベース側の CODEOWNERS と必須レビューを組み合わせます。独立したレビューを必須にできない場合は人の差分確認に依存し、自動強制とは扱いません。 |
| 対応する組織／Enterprise | GitHub Team または GitHub Enterprise の対応する組織ルールセットで、対象リポジトリ内のチェック名ではなく、保護されたソースのワークフロー定義を必須にできます。利用可能なルールは管理画面で確認します。 |

GitHub の資料は [workflow_run の実行条件](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)、[チェック名と必須ワークフローの違い](https://docs.github.com/en/enterprise-cloud@latest/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/troubleshooting-rules)、[GitHub Team の組織ルールセット](https://github.blog/changelog/2025-06-16-organization-rulesets-now-available-for-github-team-plans/)を参照してください。

## 個人所有で独立したレビューを必須にする構成例

GitHub Free の個人公開リポジトリでも CODEOWNERS と保護ブランチは利用できます。個人非公開リポジトリは GitHub Pro が必要です。次の例を `.github/CODEOWNERS` に追加する場合、`@trusted-reviewer` は書き込み権限を持つ実在のレビュアーに置き換え、同じパスへの既存ルールと順序を確認します。PR の作成者自身の承認は独立したレビューにならないため、単独管理ではこの要件を追加しても運用できません。

```text
/.github/workflows/ @trusted-reviewer
/.github/scripts/check-template-policy.py @trusted-reviewer
/.github/repo-template-policy.json @trusted-reviewer
/.copier-answers.yml @trusted-reviewer
/.github/CODEOWNERS @trusted-reviewer
```

レビュアーは通常チェックの結論だけでなく、ワークフロー全体、検査コード、ポリシーと既存の例外、Copier の回答を確認します。新しい下流の例外は作らず、必要な変更は repo-template 側に加えます。管理者が対象ブランチに PR 経由・コード所有者の承認を必須化し、変更後の古い承認を無効化する手順は [CODEOWNERS](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners) と [保護ブランチ](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) を参照してください。実際の許可ユーザーやバイパス設定を確かめ、適切なレビューが期待できない場合は強制されていると見なしません。

## Chrome 拡張から Tauri に切り替える

1. Chrome 拡張のプロファイルと既存の検査を有効にしたまま、移行対応のチェッカーを含む repo-template の revision に Copier で更新します。この更新を独立した PR としてレビューし、採用先の `main` にマージします。
2. 更新済みの `main` から移行用ブランチを作ります。`use_chrome_extension` と `use_gh_actions_chrome_extension_release` を `false`、`use_tauri` を `true` にして Copier で更新します。Chrome 拡張を配布していた場合は `use_gh_actions_tauri_build=true` が必要です。Windows・macOS のネイティブ PR 検証を追加する場合は `use_gh_actions_native_pr=true` も指定します。既に有効な任意検査は引き継ぎます。
3. Tauri の品質・配布ワークフローと共通設定を承認済みの revision の生成結果に揃え、Chrome 拡張専用のワークフローと設定を削除します。リリース分類と Template Policy を含む共有設定は引き続き検査されます。移行 PR の検査には `main` に取り込まれたチェッカーが使われます。

## 検証付き Rust CLI 配布から Tauri に切り替える

1. 現在の Rust CLI 配布と検査を有効にしたまま、移行に対応した revision に Copier で更新し、採用先の `main` へマージします。次の PR はこの `main` が信頼するチェッカーで検証されます。
2. 移行ブランチで `copier update --trust --defaults --vcs-ref REVIEWED_UPSTREAM_SHA` を実行します。回答で `use_rust=false`、`use_gh_actions_release=false`、`rust_verified_distribution={}`、`use_tauri=true`、`use_gh_actions_tauri_build=true`、`use_gh_actions_native_pr=true`、`tauri_native_pr_distribution=true` を指定します。`tauri_release_targets` と `tauri_native_pr_targets` の両方に、従来の `rust_release_targets` の全対象を含めます。`tauri_distribution_smoke=true` または製品の `tauri_distribution_smoke_script` を選び、残る共通検査は引き継ぎます。
3. 製品の Rust コアは `src-tauri` の依存クレートとして引き継げます。FFmpeg の準備やライセンス・コア回帰テストが必要なら、製品の `scripts/native-pr-hook.sh` に移し、`use_native_pr_hook=true` と `tauri_release_native_hook=true` を選びます。Copier の競合を解消し、生成された Tauri 品質・配布設定を採用して全対象で検証します。チェッカーは旧 CLI 専用の `release.yml`、`rust-quality-checks.yml`、`rust-verified-distribution.py` の削除と、新しい共通ワークフロー・設定が正規の生成結果に沿うことを確認します。
4. Tauri の `package.json`、`src-tauri/Cargo.toml`、`src-tauri/tauri.conf.json` のバージョンを最後の CLI 採番値に揃えます。初回の Tauri 公開は、既存の SemVer と PR のリリース分類から採番されます。公開済み CLI のタグ、Release、添付ファイルは履歴として保持します。

## 組織で保護された必須ワークフローを使う構成例

1. 採用先に通常版のポリシーを先に導入し、対象のベースブランチに検査コード、回答ファイル、ポリシーが揃っていることをレビューします。
2. レビュー済みの正本コミットから、一時ディレクトリにルールセット用のワークフローを生成します。採用先の回答を変更する作業ではありません。生成物のうち `.github/workflows/repo-template-policy.yml` だけを、同じ組織の管理されたソースリポジトリに設置します。必須版のジョブは `repo-template-policy-required` です。

   ```sh
   output="$(mktemp -d)"
   copier copy --trust --skip-tasks --defaults --vcs-ref REVIEWED_UPSTREAM_SHA \
     -d use_repo_template_policy=true -d repo_template_policy_ruleset_source=true \
     https://github.com/mizucopo/repo-template.git "$output"
   actionlint "$output/.github/workflows/repo-template-policy.yml"
   ```

3. ソースのブランチとワークフロー自体をレビュー・保護し、組織の **Require workflows to pass before merging** で、ソースリポジトリと承認済みブランチまたは固定版、およびワークフローを指定します。対象は採用済みのリポジトリと保護したいブランチだけに絞ります。公開のソースは組織内の公開・非公開に対応しますが、非公開のソースは公開リポジトリに使えません。内部・非公開では対象からソースへの Actions アクセス設定も必要です。
4. Evaluate を利用できる場合はそこで、利用できない場合は本番以外のパイロットで、通常の PR で必須ワークフローが実行されることを確認します。マージキューがある場合は `merge_group` でも確認します。初回導入前の対象は必須版で失敗するため、先に含めないでください。既存の PR に新しいルールを適用する場合はランの再発火が必要です。ルールの有効化は、管理者が影響を確認してから別途実施します。

必須版は GitHub のイベントが示すベースと候補のコミット SHA を照合し、ベース側の検査コードを実行します。候補側のスクリプト、依存関係、アクション、Copier タスクは実行しません。GitHub ホストランナーで `contents: read` のみを使い、チェックアウト後に認証情報を保存せず、シークレットは渡しません。`pull_request_target` は使いません。判定元となる正本テンプレートとベース側検査コードも、承認済み変更だけを入れる運用が前提です。

必須ワークフローを課すルールは対象ブランチへの直接 push に影響します。採番コミットを `main` に直接 push する公開ジョブを含め、既存の公開・復旧・自動化の条件と両立するか確認してください。両立しない場合は有効化を保留し、公開の仕組みや権限をこの導入のために緩めないでください。Copier やこの設定例は管理設定、認証情報、公開条件を変更しません。

参照: [必須ワークフローのルールと対象ブランチ](https://docs.github.com/en/enterprise-cloud@latest/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#require-workflows-to-pass-before-merging)、[組織ルールの作成](https://docs.github.com/en/organizations/managing-organization-settings/creating-rulesets-for-repositories-in-your-organization)。
