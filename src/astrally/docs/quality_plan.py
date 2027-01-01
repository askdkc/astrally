"""Production checks and techniques selected by the stages of a brief."""

STAGES = {
    "still": {
        "title": "静止画・原画・透過レイヤー",
        "guides": ["docs/ProductionGates.md", "output-review", "docs/PortraitLayers.md"],
        "mcp": ["astrally_reference_score", "astrally_output_check", "astrally_color_quality",
                "astrally_contour"],
        "cli": ["reference-score"],
        "checks": [
            "原寸で原画と版を登録し、最弱領域、輪郭、白地・黒地の透過縁と最大RGB差を確認する。",
            "原稿復元では隠れた層と透明画素を含め、各層および再合成のRGBA差分をゼロにする。",
            "Lispectの判定、実寸の表示比較、独立した美術審査を同じ版に記録する。",
        ],
    },
    "character": {
        "title": "人物の原画・設定・3D再構成",
        "guides": ["character-pack", "character-3d", "anime-3d-shortcuts", "portrait-guard",
                   "docs/OriginalCharacter.md", "docs/CharacterFidelity.md"],
        "mcp": ["astrally_face_inventory", "astrally_japanimation", "astrally_art_check",
                "astrally_check", "astrally_turntable", "astrally_fit"],
        "cli": ["board preflight", "board reconstruct", "board turnaround", "board fit",
                "board quality"],
        "checks": [
            "MCPとLispectで既存の人物・髪資産を確認し、造形前にHumanoitを使う。",
            "独立審査済みの正面・斜めから全身8方向と5種の補助資料を揃え、頭部8方向も個別に保存する。",
            "v3原画を固定し、同一の保存版を再取得する。初期は各方向90%以上、最終は各RGBA画素一致。",
            "性能ボードでは固定した部位と観測点を測る。回帰、未計測、独立審査、監督承認を記録する。",
        ],
    },
    "anime-face": {
        "title": "アニメ顔の8方向・部位境界",
        "guides": ["face-to-face", "anime-character-studio", "astrally-anime-eyes"],
        "mcp": ["astrally_face_edges", "astrally_fit"],
        "cli": ["face-to-face --capture", "face-to-face --review", "face-to-face --metal-check"],
        "checks": [
            "原画の方向別マスク、可視部位ID、カメラを固定し、再レンダー前に可視部位の欠落を確認する。",
            "登録した保存版を再取得し、8方向すべての左右別・可視部位別に原画2px以内の境界F1が95%以上か確認する。",
            "preflight_rejection、未計測、上書きできない参照の欠落を解消する。全画素一致と独立審査も必要。",
        ],
    },
    "portrait": {
        "title": "写実顔の形状・質感・本人性",
        "guides": ["face-creation", "humanoit-character", "face-avatar", "docs/BodyMasters.md",
                   "docs/BlenderPortraitGateway.md"],
        "mcp": ["astrally_face_inventory", "astrally_face_workflow", "astrally_face_actor"],
        "cli": ["face-workflow plan", "face-workflow fit-head", "face-workflow match"],
        "checks": [
            "Humanoitのライブ事前検査後、頭部テンプレートを8方向で固定する。再読込した無彩色の形状と24周回を確認する。",
            "質感は固定した5方向を各95%以上のシルエットIoUと前景RGBで比較する。v2では各必須部位のIoU・RGB・局所SSIMも各95%以上。",
            "Lispectの証拠と実画像を確認し、本人性も個別に審査する。",
        ],
    },
    "hair-eyes": {
        "title": "髪・まつ毛・虹彩の生成と再検査",
        "guides": ["eyelashes-and-vellus-hair", "astrally-hair-coherence", "blender-hair-grooming",
                   "astrally-anime-eyes", "hair-views", "anyhair", "docs/OriginalCharacter.md"],
        "mcp": ["astrally_hair", "astrally_face_edges", "astrally_fit"],
        "cli": ["direct hair-quality"],
        "checks": [
            "同梱サンプルを確認し、実キャラのガイドに生成器を適用する。サンプルID、生成器、入力ハッシュと対象物を記録する。",
            "上下のまつ毛を独立編集可能にし、接続・先細り・遮蔽・毛束・虹彩色を保存版の各方向で照合する。",
            "まぶたの縁と可視まつ毛群を別計測する。生成範囲外は理由と同一カメラでの代替比較を記録する。",
        ],
    },
    "geometry": {
        "title": "編集可能な造形・機構・再読込",
        "guides": ["3d-creation", "astrally-3d-engine-routing", "docs/Sculta.md", "portrait-guard",
                   "blender-asset-qa", "blender-interchange-qa"],
        "mcp": ["astrally_check", "astrally_art_check", "astrally_turntable", "astrally_fit",
                "astrally_img2threejs"],
        "cli": ["create-3d --plan", "model", "board mechanism", "board overlay"],
        "checks": [
            "部品単位で制作系を選ぶ。寸法付き剛体はScultaを候補とし、編集・変形する資産は保存シーンで確認する。",
            "原画と同じカメラで寸法、隠面、断面、クリアランス、ノーマル、トポロジーと再読込を確認する。",
            "造形の問題は最初の修正前に公開実演を調べ、適用条件と予測を記録し、複製で比較する。",
        ],
    },
    "materials": {
        "title": "材質・照明・色管理",
        "guides": ["docs/SurfaceProduction.md", "color-quality", "shot-lighting",
                   "astrally-surface-production", "blender-lighting-lookdev"],
        "mcp": ["astrally_lighting_plan", "astrally_color_quality", "astrally_reference_score"],
        "cli": ["surface matsynth list", "board fit"],
        "checks": [
            "原画から主光、補助光、影、ハイライトと材質境界を記録し、地色と照明を独立編集可能にする。",
            "単色の形状、縁光、左右・背面照明、近景、繰り返し、実際の撮影光と表示変換を比較する。",
        ],
    },
    "rig-motion": {
        "title": "リグ・歩行・二次動作",
        "guides": ["astrally-rigging", "motion", "gait", "tawawa", "docs/KaradaPose.md",
                   "conceptual-smooth-rigging", "docs/ThreadFitContact.md"],
        "mcp": ["astrally_intent_preflight", "astrally_gait_reference", "astrally_motion_inspect",
                "astrally_motion_analyze", "astrally_tawawa_bake", "astrally_director_describe",
                "astrally_director_preview"],
        "cli": ["verify-rig", "direct gait-audit", "tawawa-bake"],
        "checks": [
            "依頼原文を意図・リグ事前確認に通し、可動域の承認後にバインド、極端姿勢、変形を保存版で確認する。",
            "重心、接地、指と道具、ルート、関節を全区間で検査する。Tawawaは成人と確認できた場合の参照に使う。",
        ],
    },
    "garment": {
        "title": "衣装・布厚・掃引衝突と再生",
        "guides": ["docs/Symplect3D.md", "docs/ThreadFitContact.md", "cloth-physics",
                   "astrally-reference-costume"],
        "mcp": ["astrally_symplect3d_garment"],
        "cli": ["symplect3d garment --audit", "symplect3d garment-check --audit"],
        "checks": [
            "初期状態、衣服の厚み、拘束、掃引接触と全区間の離隔不足を測る。貫通と離隔不足を個別に読む。",
            "Lispectでキャッシュを再検証し、同じトポロジーとフレームでBlenderの再生・接触を確認する。",
        ],
    },
    "world-camera": {
        "title": "共有世界・カメラ・合成接触",
        "guides": ["docs/WorldHarness.md", "docs/ProceduralWorld.md", "docs/PartMotion.md",
                   "docs/CutAlignment.md", "astrally-cinematic-review"],
        "mcp": ["astrally_world_query", "astrally_shot", "astrally_atlas", "astrally_cut_report"],
        "cli": ["world check-take", "direct world --require-parts", "direct check-projection",
                "direct cut-report --require-alignment-pass"],
        "checks": [
            "安定した世界IDと時計を共有し、頭・表情・腕・手・小道具の投影と実合成を同時刻で照合する。",
            "前景から背景までの視差、遮蔽、露出した縁、焦点、照明、接触を着地と前後のカットまで再生確認する。",
            "複数視点の原画照合では制作カメラとホールドアウトを固定し、必須部位ごとに評価する。",
        ],
    },
    "animation": {
        "title": "作画・時間安定性・撮影",
        "guides": ["docs/JAPANIMATION-WORKFLOW.md", "docs/ProductionGates.md", "event-review",
                   "docs/SakugaQuality.md", "vfx"],
        "mcp": ["astrally_japanimation", "astrally_review_events", "astrally_cut_report"],
        "cli": ["verify", "direct temporal-quality", "direct hair-quality", "direct check-vfx"],
        "checks": [
            "監督のボードGOと固定した原画を使い、共有3D世界から作画を確認し、保護セルの形と位置を守る。",
            "動き補償差分、部位ID、線、遮蔽、手と顔、意図した止めとカット境界を全尺で確認する。",
        ],
    },
    "reference-video": {
        "title": "元映像との工程・全フレーム比較",
        "guides": ["docs/WorldHarness.md", "docs/ReferenceVideo.md",
                   "docs/FootageReconstruction.md"],
        "mcp": ["astrally_review_events", "astrally_cut_report"],
        "cli": ["world run", "world compare"],
        "checks": [
            "元映像を各版のoriginal_videoに固定する。"
            "工程ごとに合意した時刻と全範囲で原稿、実キャプチャ、差分を確認する。",
            "95%未満のフレームや目視不合格では原因となる編集層を修正し、同じ全フレームを再検査する。",
        ],
    },
    "delivery": {
        "title": "試写・仕上げ・納品",
        "guides": ["finishing", "output-review", "astrally-cinematic-review",
                   "docs/MovieWorkflow.md"],
        "mcp": ["astrally_finish_estimate", "astrally_finish_render", "astrally_output_check"],
        "cli": ["finish deliver", "finish verify", "finish cinema"],
        "checks": [
            "保存した全尺を音付きで再生する。完成形式を復号し、"
            "解像度、fps、尺、意図しない重複や黒、色、字幕と同期を確認する。",
            "独立審査と監督による納品承認を同一版に記録する。技術検査の未実施範囲も報告する。",
        ],
    },
}

PREREQUISITES = {"anime-face": ("character", "hair-eyes")}


def checklist(stages: list[str] | None, tools: set[str], *, gateway: bool, protected: bool) -> dict:
    selected = {}
    for stage in stages or ():
        if stage not in STAGES:
            raise ValueError(f"Unknown quality stage: {stage}. Omit stages to list IDs.")
        for key in (*PREREQUISITES.get(stage, ()), stage):
            selected[key] = STAGES[key]
    return {
        "version": "astrally.quality-plan/1",
        "available_stages": {key: row["title"] for key, row in STAGES.items()},
        "execution": {
            "protected": protected,
            "gateway_required": gateway,
            "resume_tool": "astrally_gateway" if "astrally_gateway" in tools else None,
            "note": (
                "CLI entries identify documented checks. Use the registered job and host policy "
                "for production. Check tools/list for this session. Missing production evidence "
                "remains pending."
                if gateway or protected
                else "CLI entries are command names. Use --help and the guide for actual inputs."
            ),
        },
        "before_each_step": [
            "Read the full context and select all applicable stages. Include anime-face for "
            "anime 3D characters, hair-eyes for work on either feature, and reference-video "
            "when matching footage. Record why a check does not apply before advancing.",
            "Pin the source, references, cameras, acceptance criteria and approval state. "
            "Inspect the saved revision and link each result to its inputs and evidence.",
            "A defect triggers whole-model inspection and regression checks. After three verified "
            "misses on one issue, apply the independent redesign procedure in instructions.",
        ],
        "stages": {
            key: {
                **stage,
                "mcp": {name: name in tools for name in stage["mcp"]},
            }
            for key, stage in selected.items()
        },
    }
