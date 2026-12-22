# Astrally CG Production

Use Astrally with Astra to plan shots, build editable 3D scenes and check renders against approved artwork.

## Install on Apple silicon

Start with [Homebrew](https://brew.sh/) and Xcode with the Metal Toolchain. In a new folder, run

```sh
curl -fsSL https://raw.githubusercontent.com/askdkc/astrally/master/setup.sh | sh
```

Already cloned the repo? Run `./setup.sh` from its root instead. Setup installs the tools, builds Sculta, OpenCV and RIFE, and checks the installation.

## Use with Astra

Run `astrally` in any project folder. Codex starts with Astrally MCP enabled for that folder and session. Select Astra and try

> Read `astrally://agent/context`. Plan a moonlit harbor scene. Show me the artwork for approval before modeling.

[Installation options](docs/Installation.md) · [Astra tools](.agents/skills/astra-workflows/references/mcp.md) · [3D workflow](docs/3D-CREATION-WORKFLOW.md) · [Astrally AI 利用指示書](ASTRALLY-AI-USAGE.md)

## Lispectで制作工程を管理する

インストール済みの [workflow.lisp](src/astrally/production/workflow.lisp) を検証し、工程の順序、修正手法、顔制作の検査項目を確認できます。Lispect と Z3 が必要です。

```sh
astrally agent policy
```

| 用途 | ホストが起動するコマンド |
| --- | --- |
| 承認済み原画から組み立て、形状復元、レンダリングのいずれかを実行する | [`astrally agent workflow`](docs/ProductionGates.md#guarded-ai-workflow) |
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
