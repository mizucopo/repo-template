# 共通ポリシーの信頼境界と導入手順

共通ポリシーは、Copier が生成したワークフロー、CI 補助スクリプト、ツールチェーン、マニフェストの一部の共通キーを検査します。採用先の回答と固定リビジョンから、正本の `main` を使って再生成した結果と新しい変更を比較します。既存の差分は保持され、通常の Copier 更新で生成結果と一致する変更は通過します。

- 検査は言語・Docker・公開の有無に関係なく既定で有効です。無効にしていた採用先では、導入 PR で `use_repo_template_policy=true` を設定し、設定と既存差分をレビューします。
- 製品のソース、依存関係、ロックファイル、バージョン・識別子、テストや公開で使う固有データは採用先で管理します。
- 共通設定に変更が必要な場合は、repo-template 側で共通プロファイルや製品固有フックを追加します。採用先で新しい例外を追加する変更や、回答だけで既存の共通ワークフロー・検査を削除する変更は検査で拒否します。既存の例外は、共通実装への移行が済んだものから削除します。

## 同一リポジトリ内の PR を検査する

`repo-template-policy-pr.yml` は同じリポジトリから既定ブランチに向けた PR の作成・再オープン・更新・ドラフト解除・編集を受け取り、トークン権限を付けずに通知します。既定ブランチの `repo-template-policy.yml` が `workflow_run` を受け、GitHub API で head と base のリポジトリ ID、作業ブランチ、ヘッド SHA を照合します。head と base がリポジトリ自身に一致する PR を検査します。

`repo-template-policy-scheduled.yml` は毎時23分（UTC）に既定ブランチから同じ検査を呼び出します。GitHub API で同じリポジトリ内のオープン中の PR を列挙するため、PR 内で通知定義が変更・削除された場合も検査できます。すぐ検査するには Actions の **Repository Template Policy** で既定ブランチを選び、**Run workflow** を実行します。

検査は `github.sha` が指す既定ブランチの検査コードと正本テンプレートを使います。候補のマージコミットはGitオブジェクトとして取り込み、第1親を既定ブランチのSHA、第2親を選択したPRのヘッドSHAと照合します。PRの特定、候補の取得、照合の失敗は検査の失敗として記録します。複数PRを調べる実行では、失敗があっても別のPRの検査を続けます。API と Git の認証には読み取り権限だけを使います。checkout 後の認証情報は保存せず、通知元の成果物、キャッシュ、実行結果、シークレットは検査に渡しません。

各PRの番号、ヘッドSHA、検査結果は Actions の **Repository Template Policy** または **Scheduled Repository Template Policy** の実行概要に表示されます。PRに表示される **Repository Template Policy PR Event** は通知の実行結果です。定期実行はGitHubの負荷によって遅延・欠落することがあり、公開リポジトリでは活動が60日間ない場合に無効化されます。実行概要に対象PRの結果がまだない場合は、既定ブランチから手動で実行できます。 [GitHubの定期実行の仕様](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)

## 導入・更新後の確認

1. レビュー済みの上流リビジョンから Copier で `repo-template-policy.yml`、`repo-template-policy-pr.yml`、`repo-template-policy-scheduled.yml` を生成・更新します。導入PRでは生成結果と差分を確認します。新しい検査は定義が既定ブランチに入った後に始まります。
2. 代表リポジトリで、同一リポジトリ内のブランチから PR を開き、再オープン、更新、ドラフト解除、編集で通知と検査が開始されることを確認します。Actions の検査結果を対象PRのヘッドSHAと照合し、正規の差分は成功し、管理対象ファイルの未承認差分は失敗することを確認します。通知定義に未承認差分がある検証用PRは、定期または手動の検査からも検出されることを確認します。
3. 代表リポジトリでの確認後、残りの採用先に同じ Copier 更新を行い、既定ブランチへの反映後に各リポジトリの検査結果を確認します。ワークフローは GitHub の既定のイベント許可設定で動作します。

## マージ条件

検査結果は Actions の実行概要で対象 PR のヘッド SHA と照合します。既存の必須チェックは継続し、独立したレビュアーがいる場合はベース側の CODEOWNERS と必須レビューを組み合わせられます。公開リポジトリで共通検査を PR に結び付ける方式は別途検討しています。 [Issue #309](https://github.com/mizucopo/repo-template/issues/309)・[GitHub の workflow_run の仕様](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_run)

## 独立したレビューを必須にする構成例

GitHub Free の個人公開リポジトリでも CODEOWNERS と保護ブランチは利用できます。個人非公開リポジトリは GitHub Pro が必要です。次の例を `.github/CODEOWNERS` に追加する場合、`@trusted-reviewer` は書き込み権限を持つ実在のレビュアーに置き換え、同じパスへの既存ルールと順序を確認します。PR の作成者自身の承認は独立したレビューにならないため、単独管理ではこの要件を追加しても運用できません。

```text
/.github/workflows/ @trusted-reviewer
/.github/scripts/check-template-policy.py @trusted-reviewer
/.github/repo-template-policy.json @trusted-reviewer
/.copier-answers.yml @trusted-reviewer
/.github/CODEOWNERS @trusted-reviewer
```

レビュアーは通常チェックの結論だけでなく、ワークフロー全体、検査コード、ポリシーと既存の例外、Copier の回答を確認します。新しい下流の例外は作らず、必要な変更は repo-template 側に加えます。管理者が対象ブランチに PR 経由・コード所有者の承認を必須化し、変更後の古い承認を無効化する手順は [CODEOWNERS](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/about-code-owners) と [保護ブランチ](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches) を参照してください。実際の許可ユーザーやバイパス設定を確かめ、適切なレビューが期待できない場合は強制されていると見なしません。
