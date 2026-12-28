# Issue のラベル

## 分類ラベル

スキルが次の分類を指定したら、同じ名前の GitHub ラベルを付けます。

| ラベル            | 意味                                 |
| ----------------- | ------------------------------------ |
| `needs-triage`    | 担当者による確認と分類が必要         |
| `needs-info`      | 報告者から追加情報が必要             |
| `ready-for-agent` | 内容が揃い、エージェントが実装できる |
| `ready-for-human` | 人の判断または実装が必要             |
| `wontfix`         | 対応しない                           |

別のラベルを使うリポジトリでは、5つの分類を維持して対応表を変更します。

## 着手保留

共通ラベル `blocked`（着手保留・解除条件待ち）は上の5分類と独立して使います。分類ラベルは残し、`blocked` を `ready-for-agent` より優先します。他の着手可能ラベルがあっても、[解除条件の確認と解除手順](issue-tracker.md)以外の作業には着手しません。

Copier は GitHub 上のラベルを作成しません。対象リポジトリに `blocked` がなければ、ラベルの作成権限がある人が `HOST/OWNER/REPO` を実際の作成先に置き換えて実行します。

```sh
gh label create blocked --repo HOST/OWNER/REPO --description "着手保留・解除条件待ち"
```

## 実装方式ラベル

分類・着手保留とは独立に、所有者が実装方式を指定します。分類時に実装方式を推測して付けたり、既存 Issue を一括で自動対象にしたりしません。

| ラベル                  | 実装方式                                                  |
| ----------------------- | --------------------------------------------------------- |
| `implementation:cloud`  | 対象リポジトリ専用の Codex Cloud 環境で自動実装           |
| `implementation:local`  | 所有者の PC の隔離された Codex 管理ワークツリーで自動実装 |
| `implementation:manual` | 自動着手せず手動対応                                      |
| 実装方式ラベルなし      | 手動対応                                                  |

[自動着手の判定](issue-tracker.md)では次の順に確認します。

1. `blocked` が最優先です。実装方式にかかわらず、解除手順以外には着手しません。
2. `needs-info`、`needs-triage`、`ready-for-human`、`wontfix` など、未解決・人の判断待ち・対応しない分類が一つでもあれば自動着手しません。
3. `implementation:manual` があれば旧ラベルや他の実装方式と併存しても手動対応を優先し、自動着手しません。実装方式ラベルが複数なら保留します。Issue 起票や `ready-for-agent` 単独では自動着手しません。自動対象の候補は Cloud または Local のどちらか一つだけが指定された場合に限ります。
4. 保留の解除後は、残っている方式だけで再開せず、[解除後の許可](issue-tracker.md)を確認します。

## 下流リポジトリへの同期

Copier が生成するのはガイドです。ラベルの作成権限がある人が対象のホストとリポジトリを確認し、次の例の `host` と `repo` を置き換えて実行します。各コマンドの第2引数が新規ラベルの説明です。

```sh
set -eu
host=github.com
repo=OWNER/REPO
names=$(gh api --hostname "$host" --paginate "repos/$repo/labels" --jq '.[].name')
ensure_label() {
    if ! printf '%s\n' "$names" | grep -Fxiq -- "$1"; then
        gh label create "$1" --repo "$host/$repo" --description "$2"
    fi
}
ensure_label implementation:cloud 'Codex Cloudで自動実装（マージは手動）'
ensure_label implementation:local '所有者のPCで自動実装（マージは手動）'
ensure_label implementation:manual '自動着手せず手動対応'
```

全ページを取得して不足分だけを作成します。既存ラベルの色・説明や Issue の付与状態は変更しません。失敗時は対象と権限を確認してから先頭から再実行します。再実行後も各名称が1件ずつで、既存の設定が保持されていることを確認します。
