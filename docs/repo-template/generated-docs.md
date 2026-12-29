# 生成先で使う文書の原本

Copier がプロジェクトに配置する文書を目的別に探せます。ファイル名に条件がある原本は、回答がその条件を満たすときだけ生成されます。原本内の相対リンクは生成後の配置に対応します。

- 開発環境を整える
  - [Python のセットアップと検査](../../template/.codex/languages/%7B%25%20if%20use_python%20%25%7Dpython.md%7B%25%20endif%20%25%7D.jinja)
  - [Rust・Node の共通設定と製品設定](../../template/docs/%7B%25%20if%20use_rust%20or%20use_chrome_extension%20or%20use_tauri%20%25%7Dlanguage-configuration.md%7B%25%20endif%20%25%7D.jinja)
    - [Rust のセットアップと検査](../../template/.codex/languages/%7B%25%20if%20use_rust%20or%20use_tauri%20%25%7Drust.md%7B%25%20endif%20%25%7D.jinja)
    - [TypeScript のセットアップと検査](../../template/.codex/languages/%7B%25%20if%20use_chrome_extension%20or%20use_tauri%20%25%7Dtypescript.md%7B%25%20endif%20%25%7D.jinja)
- アプリを実装する
  - [Chrome 拡張のコンテンツスクリプト](../../template/docs/%7B%25%20if%20use_chrome_extension%20%25%7Dchrome-content-scripts.md%7B%25%20endif%20%25%7D)
  - Tauri
    - [GUI 部品](../../template/docs/%7B%25%20if%20use_tauri%20%25%7Dtauri-gui.md%7B%25%20endif%20%25%7D)
    - [認証情報の保管](../../template/docs/%7B%25%20if%20use_tauri%20%25%7Dtauri-credentials.md%7B%25%20endif%20%25%7D.jinja)
- 品質を確認する
  - [Bandit と cargo-audit](../../template/docs/%7B%25%20if%20use_python%20or%20use_rust%20or%20use_tauri%20%25%7Dsecurity-checks.md%7B%25%20endif%20%25%7D.jinja)
  - [Docker のビルド入力と検査](../../template/docs/%7B%25%20if%20use_docker%20%25%7Ddocker-build-context.md%7B%25%20endif%20%25%7D.jinja)
  - [Rust・Tauri の品質と配布設定](../../template/docs/%7B%25%20if%20use_rust%20or%20use_tauri%20%25%7Dnative-distribution-configuration.md%7B%25%20endif%20%25%7D.jinja)
    - [ネイティブ PR 検証とフック](../../template/docs/%7B%25%20if%20use_rust%20or%20use_tauri%20%25%7Dnative-pr-checks.md%7B%25%20endif%20%25%7D.jinja)
  - [Python 用 Linux Runner の手動試験](../../template/docs/%7B%25%20if%20use_python%20and%20linux_runner_trial%20%21%3D%20%27disabled%27%20%25%7Dlinux-runner-trial.md%7B%25%20endif%20%25%7D)
- 変更を管理する
  - [Issue の管理](../../template/docs/agents/issue-tracker.md)
    - [Issue と PR のラベル](../../template/docs/agents/triage-labels.md)
  - [用語と設計の参照先](../../template/docs/agents/domain.md)
  - [README と詳細文書の書き方](../../template/docs/agents/readme.md)
  - [コミット](../../template/docs/agents/commits.md)
  - [PR の進め方と公開方針](../../template/CONTRIBUTING.md.jinja)
    - [既存コミットからの PR 作成](../../template/docs/agents/create-pr.md)
    - [PR 本文のひな形](../../template/.github/pull_request_template.md.jinja)
    - [必須 CI と Codex レビュー](../../template/docs/agents/codex-review.md)
- [公開の設定と復旧](../../template/docs/%7B%25%20if%20release_type%20%21%3D%20%27none%27%20%25%7Drelease.md%7B%25%20endif%20%25%7D.jinja)
  - [Tauri の更新画面と ZIP の保存](../../template/docs/%7B%25%20if%20release_type%20%3D%3D%20%27tauri%27%20%25%7Dtauri-updater.md%7B%25%20endif%20%25%7D.jinja)
  - [Homebrew Tap への通知](../../template/docs/%7B%25%20if%20release_type%20%3D%3D%20%27tauri%27%20and%20homebrew_tap_repository%20%25%7Dhomebrew-tap-notification.md%7B%25%20endif%20%25%7D.jinja)
- [MIT ライセンス](../../template/%7B%25%20if%20use_mit_license%20%25%7DLICENSE%7B%25%20endif%20%25%7D.jinja)
- [エージェントの作業指針](../../template/AGENTS.md.jinja)
- [Codex スキルの選び方](../../template/docs/agents/skills.md)
