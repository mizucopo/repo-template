# 共通ポリシーの信頼境界と導入手順

共通ポリシーは、Copier が生成したワークフロー、CI 補助スクリプト、ツールチェーン、マニフェストの一部の共通キーを検査します。採用先の回答と固定リビジョンから、正本の `main` を使って再生成した結果と新しい変更を比較します。既存の差分は保持され、通常の Copier 更新で生成結果と一致する変更は通過します。

- 検査はすべての構成で有効です。旧版からの初回更新では、既定ブランチの旧チェッカーが必要とする `use_repo_template_policy: true` を互換用に残します。次の更新で自動的に消えます。
- [共通開発スキル](../template/docs/agents/skills.md)は一式で検査します。更新前後の正本が生成するパスだけを対象に、変更のないファイルも更新後の内容と照合し、欠落・旧版の混在・廃止済みファイルの残存を検出します。
- 製品のソース、依存関係、ロックファイル、バージョン・識別子、テストや公開で使う固有データは採用先で管理します。
- 共通設定に変更が必要な場合は、repo-template 側で共通プロファイルや製品固有フックを追加します。採用先で新しい例外を追加する変更や、回答だけで既存の共通ワークフロー・検査を削除する変更は検査で拒否します。既存の例外は、共通実装への移行が済んだものから削除します。

## 同一リポジトリ内の PR を検査する

既定ブランチの `repo-template-policy-target.yml` は [`pull_request_target`](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#pull_request_target) で起動します。同一リポジトリから既定ブランチへの PR の作成・再オープン・更新・ドラフト解除・編集が対象です。PR 側で検査定義を変更・削除しても起動元は変わりません。

```mermaid
flowchart TD
    event["自動実行<br/>PR 番号・head SHA"] --> policy["既定ブランチの<br/>repo-template-policy.yml"]
    manual["手動実行<br/>同じ条件の open PR を API で列挙"] --> policy
    policy --> parents{"候補の親は順に<br/>base と head？"}
    parents -->|確認不能| unknown["Not checked"]
    parents -->|一致| read["base の検査コードで<br/>候補の内容を読む"]
    canonical["正本 main の履歴から<br/>固定リビジョンで再生成"] --> read
    read --> verify{"検査完了後も<br/>両 SHA は同じ？"}
    verify -->|いいえ| unknown
    verify -->|はい| result["Passed または<br/>Policy violation"]
```

手動では既定ブランチで **Repository Template Policy** を実行します。base は `github.sha` に固定し、候補はチェックアウトしません。両 SHA が変わらない限り、候補の取得・照合は 1 秒、2 秒と待って計 3 回まで試します。API と Git は読み取り専用で、checkout 後に認証情報を残しません。

## PR ごとに検査結果を照合する

[生成先のレビュー手順](../template/docs/agents/codex-review.md#repository-template-policy-の判定)に沿って、取得した既定ブランチの `.github/scripts/verify-template-policy.py` にリポジトリと PR 番号を渡します。Python 3 の標準ライブラリで動作し、`GH_TOKEN` または認証済みの GitHub CLI で Actions、Contents、Pull requests を読み取ります。

自動の **Repository Template Policy PR** と手動の **Repository Template Policy** のうち最新の試行を調べ、`repo-template-policy` ジョブログの判定行を対象 PR の最新の差分と照合します。候補の両親を照合できなかった場合は `merge=-` です。取得中に試行や差分が変わった場合も終了コードは非ゼロになります。

| 表示 | 確認すること |
| --- | --- |
| `Passed` | 検査後も両方の SHA が一致しました。PR 番号、最新の head・base・マージ候補の SHA とその両親を照合します。 |
| `Passed (batch failed)` | 対象 PR は通過しても一括検査は失敗しています。失敗原因を解消し、再検査します。 |
| `Not checked` | マージ候補が古い、途中で SHA が変わった、取得や検査に失敗したなどの理由を確認し、最新の既定ブランチから再実行します。 |
| `Policy violation` | ログにある管理対象の変更を確認し、必要な共通変更を上流で行ってから Copier で取り込みます。 |
| `startup_failure` でジョブが 0 件 | 検査開始前の失敗です。実行の注記と、実際に起動したワークフローのパス・イベントに適用される Actions ポリシーを確認します。 |

一括検査では未検査や違反があっても残りの PR を検査し、最後にジョブを失敗させます。

## 導入・更新後の確認

共通スキルを初めて取り込む際、既定ブランチの旧チェッカーはスキルの欠落を検出できません。既存の必須検査に加えて、信頼できる正本の対象リビジョンをチェックアウトしたルートで、実際のマージ候補を次のように確認します。Python と Copier は[テンプレートの検証](repo-template/testing.md)に合わせます。

```sh
python3 -I template/.github/scripts/check-template-policy.py \
  --template . --base "$BASE_CHECKOUT" --head "$CANDIDATE_REPO" --head-commit "$MERGE_SHA"
```

`BASE_CHECKOUT` は採用先の最新 base をチェックアウトした場所、`CANDIDATE_REPO` はマージ候補を取得した Git リポジトリ、`MERGE_SHA` は両親を照合したマージ候補の完全な SHA です。初回導入などで base にポリシーや回答がない場合は、同じ回答で正本から別途生成し、共通スキルの各ファイルと候補の Git 上の内容を照合します。

公開リポジトリでは手順 2 までを導入・更新 PR のマージ前に確認します。旧構成の `repo-template-policy.yml` と現行の起動用ファイルはパスが異なります。

1. レビュー済みの上流リビジョンから Copier で `repo-template-policy-target.yml` と `repo-template-policy.yml` を生成・更新します。移行時は旧通知の `repo-template-policy-pr.yml` と定期実行の `repo-template-policy-scheduled.yml` が削除されることを確認します。新しい検査は定義が既定ブランチに入った後に始まります。
2. 公開リポジトリで GitHub の既定ポリシーが起動を制限する場合は、**Settings → Actions → Policies** で **Active** なポリシーを作成し、ワークフローパスを `.github/workflows/repo-template-policy-target.yml`、**Restrict events** の許可イベントを `pull_request_target` に設定します。非公開リポジトリは公開向けの既定制限の対象外です。両方で、別の既存ポリシーが該当する場合は有効なルールを確認します。[GitHub の既定ポリシー](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target#default-policy-for-pull_request_target)・[実行イベントの制御](https://docs.github.com/en/actions/how-tos/administer/control-workflow-execution)
3. 公開・非公開の代表リポジトリで、同じワークフローとチェッカーが生成されていることを確かめます。同一リポジトリ内のブランチから PR を作成・更新して、Actions の検査結果をヘッド SHA と照合します。正規の差分は通過し、共通ファイルや検査定義の未承認変更は失敗することを確認します。

## マージ条件

対象 PR の照合が成功（終了コード 0）したことを確認します。結果を特定できない場合は不足している情報を報告し、レビュー依頼と完了判断を保留します。既存の必須チェックは継続し、独立したレビュアーがいる場合はベース側の CODEOWNERS と必須レビューを組み合わせられます。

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
