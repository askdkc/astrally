# Astrally CG Production

Use Astrally with Astra to plan shots, build editable 3D scenes and check renders against approved artwork.

## Install on Apple silicon

Start with [Homebrew](https://brew.sh/) and Xcode with the Metal Toolchain. In a new folder, run

```sh
curl -fsSL https://raw.githubusercontent.com/askdkc/astrally/master/setup.sh | sh
```

Already cloned the repo? Run `./setup.sh` from its root instead. Setup installs the tools, builds Sculta, OpenCV and RIFE, and checks the installation.

## プロジェクト初期セットアップ

### 1. Codex に Astrally MCP を登録する（ユーザーごとに1回）

```sh
astrally mcp install --global
astrally mcp status
```

`installed` と `enabled` がともに `true` なら登録済みです。Codex で新しいセッションを開いてください。`astrally mcp --global` でも登録できます。登録先は現在の Codex ユーザー設定です。作業フォルダは MCP の起動時に決まり、登録だけで各プロジェクトにファイルは作られません。登録を解除するには `astrally mcp uninstall` を実行します。

### 2. 保護する制作プロジェクトで初期化する（案件ごとに1回）

開発用リポジトリと分けて、保護したい制作フォルダで本人が実行してください。

```sh
mkdir -p ~/Movies/MyFilm
cd ~/Movies/MyFilm
astrally init
astrally agent policy
```

`protected: true` と `status: "awaiting_plan"` が返れば、制作プランの登録待ちです。`init` は既存の指示を残して `AGENTS.md` と `ASTRALLY-AI-USAGE.md` を整え、`.astrally/guard.json` とホスト側の登録を作成します。保護はそのフォルダと配下に適用されます。

**初期化後は通常の制作コマンドを停止します。** グローバル MCP ではガイド参照と計画の確認だけが使えます。制作を開始するには、ホスト担当者が[検査基準、4つの実行プログラム、独立評価者の公開鍵](docs/ProductionGates.md#host-setup)を用意し、確認済みのプランを固定して `astrally agent supervise` を起動します。MCP 登録や初期化で審査担当者が自動的に設定されることはありません。

## Use with Astra

For a single session in an unprotected project, run `astrally` in that folder. Codex starts with Astrally MCP enabled for that folder and session. Select Astra and try

> Read `astrally://agent/context`. Plan a moonlit harbor scene. Show me the artwork for approval before modeling.

[Installation options](docs/Installation.md) · [Astra tools](.agents/skills/astra-workflows/references/mcp.md) · [3D workflow](docs/3D-CREATION-WORKFLOW.md) · [Astrally AI 利用指示書](ASTRALLY-AI-USAGE.md)

## Lispectで制作工程を管理する

インストール済みの [workflow.lisp](src/astrally/production/workflow.lisp) を検証し、工程の順序、修正手法、顔制作の検査項目を確認できます。Lispect と Z3 が必要です。

```sh
astrally agent policy
```

| 用途 | ホストが起動するコマンド |
| --- | --- |
| 未初期化の案件で、承認済み原画から組み立て、形状復元、レンダリングのいずれかを実行する | [`astrally agent workflow`](docs/ProductionGates.md#guarded-ai-workflow) |
| 複数工程の検査、修正、独立レビューを繰り返す | [`astrally agent supervise`](docs/ProductionGates.md#lispect-workflow-supervision) |

`supervise` は、合格済みの項目が悪化した版を採用せず、保護した版から修正を続けます。同じ問題の修正が3回連続で不合格になると、独立した再設計、局所修正、別手法を同じ条件で比較します。`--budget` で試行を区切った場合は、同じコマンドと保存先で再開できます。

**強制運用にはホスト側の設定が必要です。** 制作担当からシェル、検査設定、履歴、署名鍵へのアクセスを分離してください。`agent policy` の実行だけでは制限は有効になりません。Lispect は工程と測定結果の整合性を検証します。本人らしさや自然さは独立した担当者が目視で評価し、`candidate` になった版を監督が最終審査します。

## **Astraに最初に渡すプロンプト**

```
指示書をプロジェクトディレクトリに配置して、以下を渡してください。

制作開始前にASTRALLY-AI-USAGE.mdを全文読み込み、そのすべての指示を適用せよ。

Astrallyを単なる補助ツールとして扱うのではなく、制作技法、専用エンジン、既存アセット、品質検証機構を統合したCG・アニメーション制作基盤として利用せよ。

最初にastrally://agent/contextから現行の制作知識を取得し、今回の制作要求に適したスキル、コマンド、エンジン、制作工程を選定すること。

既存機能を確認せずに独自実装を開始してはならない。ただし、既存機能では要求品質を達成できないことを実証した場合は、異なる技法や追加実装を積極的に検討せよ。

制作工程ごとに、実際の画像、動画、3Dモデル、物理演算結果を検査し、品質を判断すること。

テスト通過、SSIM、FPS、処理速度を芸術的品質の代替指標にしてはならない。

同一不具合の修正に3回連続で失敗した場合は、その方式を中止し、要件から再設計すること。

目的はAstrallyのコマンドを実行することではない。監督が要求する商業作品水準の成果物を完成させることである。
```

## **恒久的に利用させる方法**

制作プロジェクトの `AGENTS.md` に以下を追記する方法を推奨します。

```
## Astrally Production

Before executing any Astrally production command,
read ASTRALLY-AI-USAGE.md in full and follow its instructions.

Load the complete Astrally agent context, select the
appropriate production engines, and verify actual
artifacts against the director's acceptance criteria.
```

こうすれば、毎回長いプロンプトを入力する必要がありません。
