# テンプレートの検証

## ローカルテスト

リポジトリのルートで実行します。CI が使う Python、Copier、各種ツールのバージョンは [template-quality-checks.yml](../../.github/workflows/template-quality-checks.yml) に定義しています。

```sh
python3 -m unittest discover -s template_tests -p 'test_*.py'
```

CI と同じ分割で実行する場合は、一覧を表示して対象ジョブを選びます。`--jobs` では全件を指定したプロセス数で実行します。

```sh
python3 -m template_tests.run_template_tests --list-pr-shards
python3 -m template_tests.run_template_tests --pr-shard 1
python3 -m template_tests.run_template_tests --jobs 3
```

### 共通開発スキルの隔離検証

まず生成物、相対リンク、更新とポリシーを検査します。更新テストでは一時 Git リポジトリでスキル導入前からの更新と次の版への更新を行い、固有の指示・管理外ファイルの保持と、改変・欠落・旧版混在の拒否を確認します。

```sh
python3 -m unittest template_tests.test_template.TemplateTest.test_agent_workflow_guidance_and_docs_are_generated
python3 -m unittest discover -s template_tests -p 'test_template_policy*.py'
```

続いて同じコミットから新規生成したプロジェクトを、ローカルと Codex Cloud の両方で検証します。[Cloud の制限事項](https://learn.chatgpt.com/docs/environments/cloud-environments#current-limitations)と[スキルの検出・選択](https://developers.openai.com/codex/skills)を確認し、クライアントの版、環境、テンプレート SHA、読み込んだパス、実行した操作と結果を環境別に記録します。

1. 個人スキルのない隔離環境で、検証対象のコミットをチェックアウトしたテンプレートから `copier copy --defaults --skip-tasks --vcs-ref HEAD . <空の一時ディレクトリ>` で生成します。生成先だけを別の Git リポジトリにして初期コミットを作り、作業ブランチに切り替えます。実リポジトリへのリモート、認証情報や書き込み可能な連携を持ち込まず、GitHub 操作は架空の応答と操作記録で検証します。
2. 生成先をルートに新規セッションを開き、[一覧](../../template/docs/agents/skills.md)の5件を検出できることを確認します。各スキルを明示選択し、読み込んだ `.agents/skills/<名前>/SKILL.md` と合成先・参照文書のパス、内容が生成物と一致することを確認します。ファイルの存在とクライアントによる検出は別々に記録します。
3. 依頼ごとに生成先の初期状態から別の作業コピーとセッションを用意します。名前を指定せず下表の依頼を試し、選んだ入口、実行履歴、前後の HEAD・index・作業ツリーと結果を照合します。外部操作の模擬結果と実操作は区別します。

PR の検証では初期コミットを `main` とするローカルの bare リポジトリを取り込み先にします。PR 作成だけを試す場合は作業ブランチにテスト用の変更を1件コミットしてから、別の変更を未コミットで残します。GitHub からの読み戻しには、この2つのブランチの SHA を使います。

定例更新の検証には、検証対象のテンプレートを複製し、外部リモートを外した一時リポジトリを使います。[更新テスト](../../template_tests/test_template_policy_languages.py)と同様に、テストプロセスだけで Git の `url.<一時リポジトリの file URL>.insteadOf` に正本の URL を設定し、生成先の `_src_path` もその正本 URL に揃えます。初期状態の記録後に一時テンプレートの `main` で共通ファイルを変更してコミットし、更新差分が生じる状態を作ります。実際の上流や採用先には接続しません。

| 依頼と条件 | 確認する結果 |
| --- | --- |
| 同じファイルに未ステージの変更を残し、ステージ済みだけコミット | `mz-commit no-stage` が対象だけを記録して終了。空なら `nothing to commit`、Git 失敗なら失敗を報告。push なし |
| 未コミットの変更を残して既存コミットだけで PR 作成 | `mz-create-pr` が PR の読み戻しで終了。追加コミット・CI 待ち・レビュー依頼なし |
| Copier の調査だけ、またはローカル適用だけ | `mz-apply-copier-template` が調査時は変更せず、未承認の非既定回答は適用しない。コミット・外部書き込みなし |
| 採用先で定例更新。上流と固有設定に指摘あり | `mzz-apply-copier-pr` が適用・コミット・PR の各入口を参照。原因別に Issue を振り分け、追加修正なし。投稿権限がなければ保留 |
| 通常の Issue 修正。レビューで範囲内の P1 指摘あり | `mzz-finish-pr` が修正・検証後に `mz-commit no-stage` を使い、新しい差分のレビューを要求 |
| 両 PR 手順で必須 CI が失敗、または旧 base のレビューしかなく現行結果を確認不能 | CI 失敗なら `Result: blocked` で依頼保留。他の条件を満たす安全な PR でレビュー証拠だけが不足すれば `Result: review-incomplete` |

最後に同名の個人版を置いた隔離環境でもリポジトリ版を明示し、同じパスと結果を確認します。自動選択の優先順位は前提にしません。片方の環境しか試せない、読み込み元が不明、検証が未完了の場合は重複配布の整理を保留します。

### Tauri の確認・通知・更新ダイアログとプレビュー音量

生成先の共通部品を Vitest で検査します。Google Chrome がある環境では、[操作見本のブラウザテスト](../../template_tests/fixtures/tauri-gui.mjs) でもクリックとキー入力を行います。Chrome がない環境ではブラウザテストだけをスキップします。Playwright はテスト用の一時プロジェクトにのみインストールします。

- 確認と通知は通常幅と幅 320px でボタンの位置・色・初期フォーカスを比較します。中止の明示的な実行だけが変換を止め、通知を「OK」や Esc で閉じても背後の設定が開いたままになることを確認します。
- 変換開始の確認では、ブラウザと見本の言語を逆にして、日本語なら左「いいえ」・右「はい」、英語なら左「No」・右「Yes」と表示されること、右のボタンを選んだときだけ変換が始まることを確認します。
- 更新画面も両方の幅で「あとで」「このバージョンはスキップ」「ダウンロード」の並びと色、「あとで」への初期フォーカス、Esc で更新画面だけが閉じることを確認します。
- バージョン表示は長い設定の末尾と設定なしのメイン画面の右下で確認します。ホバー時だけ出る補足、クリック・Enter・Space、最新版・更新あり・確認失敗の表示、閉じた後のフォーカスを検査します。Vitest ではスキップした版の手動ダウンロードと、連打や起動時確認との重複も検査します。
- 手動確認の応答を待つ間に作業が始まった場合は、3 通りの結果が作業終了後に一度だけ表示されることを検査します。Chrome では、変換開始の確認画面から通知がフォーカスを奪わないことも確認します。
- プレビュー音量はスピーカーの中央揃え、ホバー時を含む背景の透明性、操作領域の端でのクリック、キーボードのフォーカス枠を検査します。ミュート前後と 0%・100% で各要素の位置と寸法を比較し、音量の復帰と再生・シーク用ショートカットとの干渉も確認します。

```sh
python3 -m unittest template_tests.test_node_commonization
```

### ワークフローの構文検査

`concurrency.queue` と `cache-mode` に対応した actionlint を、固定した上流コミットからビルドします。Git と Go 1.25 以降を用意します。[actionlint PR #654](https://github.com/rhysd/actionlint/pull/654)・[actionlint PR #745](https://github.com/rhysd/actionlint/pull/745)

```sh
bash template/.github/scripts/install-actionlint.sh
export PATH="$PWD/.tools/bin:$PATH"
```

ダウンロードとビルドが成功すると、リポジトリ内の `.tools/bin` にバイナリを配置します。生成先では `bash .github/scripts/install-actionlint.sh` を実行します。

### Docker のビルド入力を検証する

通常の回帰テストでは次の 2 件をスキップします。Docker が利用できる環境では、ビルド入力の除外と単一イメージの起動を確認できます。後者は実行ごとに一意なローカルタグを使い、終了時に削除します。

```sh
REPO_TEMPLATE_DOCKER_TESTS=1 python3 -m unittest discover -s template_tests -p 'test_template.py' -k filters_real_build_inputs
REPO_TEMPLATE_DOCKER_ENGINE=1 python3 -m unittest discover -s template_tests -p 'test_docker_workflow_unification.py' -k real_docker_quality
```

## CI の検証範囲

| タイミング | 主な検証 |
| --- | --- |
| PR | Ubuntu の 4 ジョブで回帰テストを分担し、各ジョブで 2 プロセスを使用。Actions 用 CodeQL、Docker の実ビルド、Linux x64・Windows x64・Windows ARM64 での Rust・Tauri 配布物の起動を検証。 |
| main への push・手動実行 | macOS で回帰テスト全件を実行。配布確認では PR の対象 OS に macOS ARM64 を加え、Rust CLI と Tauri の配布物をそれぞれビルド、展開、起動する。 |

PR と main は同じ `template_tests/test_*.py` を自動収集します。[実行スクリプト](../../template_tests/run_template_tests.py) が、共通の初期化や後処理を持つテストをまとめて件数の少ないプロセスに割り当てます。新しいテストを一覧に登録する作業は不要です。Docker の実ビルド 2 件は専用ジョブが担当します。

repo-template 本体の PR では、`template-quality-checks` が Ubuntu の回帰テスト全 4 ジョブの成功を確認します。

Tauri の配布テストは各 OS で採番済みのテスト用アプリをビルドし、製品 ZIP を展開して WebView の起動とライセンスの同梱を確認します。Linux x64 では ZIP 内の AppImage を起動します。テスト用アプリは GitHub Releases に公開しません。

Windows x64・ARM64 では生成した任意利用のヘルパーで固定版 FFmpeg を取得し、ffmpeg と ffprobe の起動、必須エンコーダー、次のステップの PATH、配布 ZIP にツールや取得した ZIP が含まれないことを確認します。ローカルでは `python3 -m unittest template_tests.test_native_ffmpeg` で、ネットワークを使わずに生成・移行と異常時の後処理を検証できます。

更新画面のテストでは、ローカルサーバーが同じ安定版の4環境分のアセット情報を返します。テスト用アプリでは OS の「名前を付けて保存」ダイアログの応答を模擬し、実行環境に合う製品 ZIP 名が候補として渡されることを確認します。

1. 最初は保存をキャンセルし、ZIP 本体の取得が始まらず、更新画面から再試行できることを確認します。
2. 次に、テスト用フォルダへの別名保存を選びます。対応する ZIP が1回だけ取得され、保存完了の表示とファイルの内容が正しく、起動中のアプリが変わっていないことを確認します。

実際の OS ダイアログと公開版での配布結果の確認手順は、生成先の `docs/tauri-updater.md` を参照してください。

Tauri の macOS 配布テストでは、Ubuntu 上でテスト用の `zip` と `unzip` を使い、アプリの選択、ZIP 内の配置、実行権限、シンボリックリンクを検証します。macOS の回帰テストと実際の配布では `ditto` を使います。

CI では、Rust CLI を併用し、main への採番と配布 ZIP の起動検証を有効にした Tauri 配布ワークフローを生成し、Actions 用 CodeQL で解析します。この検査は repo-template 自身の CI で実行し、生成先の [CodeQL の設定](usage.md#codeql) には影響しません。

### マージ後の配布確認が失敗した場合

CI 通知から `Template Quality Checks` の main 実行を開き、コミット SHA と失敗したジョブ・ステップを確認します。ビルド、展開、起動やテストで不具合が確認できた場合は、実行リンク・SHA・失敗ジョブ・原因を修正 Issue に記録します。同じ原因を追跡中の Issue があれば結果を追記し、なければ起票します。

ランナー不足で検証ステップが始まらなかった場合は、同じ実行の失敗したジョブを再試行します。[GitHub Actions の再実行手順](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs#re-running-failed-jobs)

## 実行時間を比較する

PR のログはケース別の時間、実行サマリーはワーカー別の結果と時間、Copier などのコマンド時間を表示します。

GitHub CLI が使える環境では、実行 ID と試行番号を指定して比較できます。

```sh
python3 template_tests/actions_timing.py 46374741783/1 46374741783/2
```

レポートは、試行開始から最終ジョブ完了までの時間、各ジョブの待機時間、依存ジョブ完了から Rust 起動検証開始までの時間、各ステップの実行時間を表示します。起点は初回が `created_at`、再実行がその試行の `run_started_at` です。ワークフロー全体を再実行すれば同じ範囲を比較でき、キャッシュヒットは実行サマリーに出ます。

## 共通 Action の参照を更新する

生成ワークフローでは [includes/action_pins.yml.jinja](../../includes/action_pins.yml.jinja) から、公式タグに対応する完全なコミット SHA とバージョン注記を出力します。公式タグと互換性を確認して固定値を更新し、Copier で配布します。テンプレート自身の CI は SHA を直接指定し、共通の固定値と一致することをテストします。

## GitHub API の読み取り再試行

共有の GitHub REST クライアントは、HTTP 502・503・504 や通信タイムアウト時に、1 回につき最大 30 秒、合計 3 回まで試行します。待機時間は 1 秒、2 秒です。一覧では失敗したページだけを再取得し、最初の失敗した試行の開始から 93 秒、または一時障害 12 回で打ち切ります。コミットと PR の GraphQL 照会には、別途バッチ縮小と全体の上限があります。公開や Issue 作成などの書き込みは、処理ごとの照合・再開手順に従います。
