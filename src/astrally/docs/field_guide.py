"""Local index of project identifiers from section 10, with Astrally review tasks."""

import unicodedata

from . import game_oss

SOURCE = "https://x.com/everyonebpup/status/2137120456121409974"
ARTICLE = "https://x.com/i/article/2136920324017188864"
GROUPS = {
    "agents": (
        "開発環境・スキル",
        [
            "openai/codex",
            "anthropics/claude-code",
            "agentsmd/agents.md",
            "microsoft/vscode",
            "openai/skills",
            "anthropics/skills",
            "openai/plugins",
            "anthropics/claude-plugins-official",
            "anthropics/knowledge-work-plugins",
            "anthropics/claude-cookbooks",
            "0xCodez/astra-3d-studio",
            "RezAIT00/agent-demos",
            "scenario-labs/skills",
            "google-gemini/gemini-skills",
            "google-gemini/starter-applets",
        ],
    ),
    "blender": (
        "Blender・美術・連携",
        [
            "blender/blender",
            "ahujasid/mcp-for-blender",
            "HoldMyBeer-gg/blenderwright",
            "PoBruno/mcp-blender-agent",
            "dcc-mcp/dcc-mcp-blender",
            "ra100/blender-claude-plugin",
            "EL4CTEO/blender-skills",
            "arjun988/blender-skills",
            "digitalkeed/blender-agent-skills",
            "ifBars/blender-agent-studio",
            "grapeot/gpt_3d_skill",
            "majidmanzarpour/blender-game-skills",
            "zhuyansen/awesome-3d-skills",
            "achimala/dream-loop",
            "StarKnightt/world-taste",
            "TiElixir/blender-anything",
            "princeton-vl/infinigen",
            "domlysz/BlenderGIS",
            "gregzaal/Gaffer",
            "EatTheFuture/camera_shakify",
            "RodZill4/material-maker",
            "PixarAnimationStudios/OpenUSD",
            "wrong-nebula/sculta",
            "Bndrwe/bob",
        ],
    ),
    "assets": (
        "画像から3D・素材生成",
        [
            "microsoft/TRELLIS.2",
            "Tencent-Hunyuan/Hunyuan3D-2.1",
            "facebookresearch/sam-3d-objects",
            "microsoft/MoGe",
            "VAST-AI-Research/TripoSG",
            "Stability-AI/stable-fast-3d",
            "VAST-AI-Research/TripoSR",
            "stepfun-ai/Step1X-3D",
            "TencentARC/Pixal3D",
            "wgsxm/PartCrafter",
            "MrForExample/ComfyUI-3D-Pack",
            "Comfy-Org/ComfyUI",
            "lllyasviel/ControlNet",
            "gokayfem/image-to-sculpt",
            "lightningpixel/modly",
            "img2threejs/img2threejs",
        ],
    ),
    "characters": (
        "人物・リグ・モーション",
        [
            "makehumancommunity/mpfb2",
            "azakhary/humanoit",
            "directed-games/charbaby",
            "vibegameengine/mesh-2-hair",
            "kevintngo/handcraft",
            "VAST-AI-Research/UniRig",
            "Arminando/GameRig",
            "Seed3D/Puppeteer",
            "Seed3D/MagicArticulate",
            "freemocap/freemocap",
            "open-mmlab/mmpose",
            "google-ai-edge/mediapipe",
            "yohanshin/WHAM",
            "Tencent-Hunyuan/HY-Motion-1.0",
            "nv-tlabs/kimodo",
            "localai-org/kimodo.cpp",
            "GuyTevet/motion-diffusion-model",
            "EricGuo5513/HumanML3D",
            "pixiv/three-vrm",
        ],
    ),
    "viewer": (
        "ブラウザ・3D表示",
        [
            "mrdoob/three.js",
            "google/model-viewer",
            "KhronosGroup/glTF-Sample-Assets",
            "pmndrs/react-three-fiber",
            "pmndrs/drei",
            "threlte/threlte",
            "Tresjs/tres",
            "gkjohnson/three-gpu-pathtracer",
            "pmndrs/postprocessing",
            "FarazzShaikh/THREE-CustomShaderMaterial",
            "Alchemist0823/three.quarks",
            "gkjohnson/three-mesh-bvh",
            "patriciogonzalezvivo/lygia",
            "Moh4696/open-3d-skills",
        ],
    ),
    "games": (
        "ゲーム・操作テスト",
        [
            "godotengine/godot",
            "phaserjs/phaser",
            "pixijs/pixijs",
            "BabylonJS/Babylon.js",
            "playcanvas/engine",
            "bevyengine/bevy",
            "dimforge/rapier",
            "recastnavigation/recastnavigation",
            "heroiclabs/nakama",
            "Amir-BK/FangEngine",
            "avias8/rpui",
            "zidhuship/silvex",
            "avenoxai/subway-game",
            "genex-games/genex-desktop",
            "Donchitos/Claude-Code-Game-Studios",
            "gamedev-skills/awesome-gamedev-agent-skills",
            "CoplayDev/unity-mcp",
            "ChiR24/Unreal_mcp",
            "Erodenn/godot-mcp-runtime",
            "satelliteoflove/godot-mcp",
            "tugcantopaloglu/godot-mcp",
            "IvanMurzak/GameDev-MCP-Server",
            "0x0funky/agent-sprite-forge",
            "amirmushichge/anime-game-builder",
            "xikhar/pixelcore",
        ],
    ),
    "drawing": (
        "絵コンテ・2D作画",
        [
            "wonderunit/storyboarder",
            "KDE/krita",
            "opentoonz/opentoonz",
            "jaisurya-dev-art/rigby2d",
            "Doubiiu/ToonCrafter",
            "guoyww/AnimateDiff",
            "robbyant-research/AniDoc",
            "Wan-Video/Wan2.2",
            "hzwer/Practical-RIFE",
            "xinntao/Real-ESRGAN",
            "processing/p5.js",
            "JohnHeibel/ClaudeAnimationBase",
        ],
    ),
    "ui": (
        "UI・ブラウザ検査",
        [
            "figma/mcp-server-guide",
            "penpot/penpot-ai-kit",
            "nextlevelbuilder/ui-ux-pro-max-skill",
            "VoltAgent/awesome-design-md",
            "diego3g/craft",
            "zhuyansen/awesome-claude-design-skills",
            "MengTo/Skills",
            "microsoft/playwright",
            "microsoft/playwright-mcp",
            "darkroomengineering/lenis",
        ],
    ),
    "motion": (
        "映像・合成・納品",
        [
            "heygen-com/hyperframes",
            "remotion-dev/remotion",
            "remotion-dev/skills",
            "motion-canvas/motion-canvas",
            "theatre-js/theatre",
            "greensock/GSAP",
            "greensock/gsap-skills",
            "juliangarnier/anime",
            "motiondivision/motion",
            "motiondivision/ai-kit",
            "airbnb/lottie-web",
            "LottieFiles/motion-design-skill",
            "3b1b/manim",
            "Bndrwe/andrewframes",
            "remi-kailli/blender-procedural-animation-skill",
            "amirmushichge/blender-cinematic-loops",
            "petergpt/cpp-3d-styles",
            "buildwithhanif/claude-animation-skill",
            "JohnHeibel/PDoomVideo",
            "WinterArc21/Battle-of-Austerlitz-Film",
            "guanmo-ai/awesome-ai-motion",
            "athemeroy/awesome-claude-5-5-videos",
            "OpenCut-app/OpenCut",
            "Zulko/moviepy",
            "mifi/lossless-cut",
            "FFmpeg/FFmpeg",
        ],
    ),
    "audio": (
        "音響・音声",
        [
            "chr15m/jsfxr",
            "Tonejs/Tone.js",
            "hexgrad/kokoro",
            "hkchengrex/MMAudio",
            "ACE-Music/ACE-Step-1.5",
            "IndyWH/music-box-tracker",
        ],
    ),
    "cad": (
        "CAD・歯車・製造",
        [
            "FreeCAD/FreeCAD",
            "CadQuery/cadquery",
            "build123d/build123d",
            "openscad/openscad",
            "tangency-labs/solidcraft",
            "meadiode/cq_gears",
            "GarryBGoode/py_gearworks",
            "looooo/freecad.gears",
            "gchen19/AnkusDrive",
            "sandraschi/freecad-mcp",
            "neka-nat/freecad-mcp",
            "Pan-Chera/Multi-Agent-CAD",
            "Dhondtguido/CalculiX",
            "ElmerCSC/elmerfem",
            "pyvista/pyvista",
            "charlatanshost/OpenMill",
            "aewallin/opencamlib",
            "GridSpace/grid-apps",
            "LinuxCNC/linuxcnc",
            "winder/Universal-G-Code-Sender",
        ],
    ),
    "flow": (
        "流体・ターボ機械",
        [
            "NAnand-TUD/parablade",
            "GTSL-UC/T-Blade3",
            "msaisiddhartha/CIMdes",
            "OpenOrion/turbodesigner",
            "su2code/SU2",
            "OpenFOAM/OpenFOAM-dev",
        ],
    ),
    "electronics": (
        "電子回路・ハードウェア",
        [
            "StefanSchippers/xschem",
            "chipsalliance/chisel",
            "amaranth-lang/amaranth",
            "steveicarus/iverilog",
            "verilator/verilator",
            "cocotb/cocotb",
            "YosysHQ/yosys",
            "google/skywater-pdk",
            "The-OpenROAD-Project/OpenROAD",
            "librelane/librelane",
            "KLayout/klayout",
            "RTimothyEdwards/magic",
        ],
    ),
    "operations": (
        "長期運用・自動化",
        [
            "openai/symphony",
            "openai/openai-agents-python",
            "anthropics/cwc-long-running-agents",
            "anthropics/single-agent-loop-kit",
            "anthropics/launch-your-agent",
            "anthropics/claude-agent-sdk-python",
            "anthropics/claude-agent-sdk-typescript",
            "anthropics/claude-agent-sdk-demos",
            "anthropics/claude-quickstarts",
            "anthropics/claudes-c-compiler",
            "anthropics/code-migration-kit-with-claude-code",
            "anthropics/claude-code-action",
            "anthropics/claude-code-security-review",
            "anthropics/defending-code-reference-harness",
            "anthropics/sandbox-runtime",
            "anthropics/claude-code-monitoring-guide",
            "anthropics/oncall-kit",
            "n8n-io/n8n",
            "ollama/ollama",
            "langgenius/dify",
            "langflow-ai/langflow",
            "microsoft/autogen",
            "crewAIInc/crewAI",
        ],
    ),
}

# Stable IDs follow the order of the article's 42 examples. These are local
# instructions, not executable prompts or assertions about third-party software.
TASKS = {
    "brief": (
        "agents",
        "原画ごとに形・材質・撮影の参照範囲を分ける。観客、見せ場、変更禁止点、裁量と未確認事項を明記し、編集元と実際の視聴条件でのプレビューを残す。",
    ),
    "revision": (
        "agents",
        "角度と時刻で症状を特定し、Aを保存する。原因を一つに絞ったBだけを作り、同条件で副作用を調べる。",
    ),
    "skill": (
        "agents",
        "繰り返す作業を一つ選び、スキルの発動条件・入力・出力・失敗例を確認する。小さな既知の例で試す。",
    ),
    "robot": (
        "blender",
        "ロボットが対象に気づき、重心を外して一歩で戻る動きを作る。足元が読める固定画角でループと関節軸を確認する。",
    ),
    "foot": (
        "characters",
        "接地区間とfpsを特定する。ルート移動を一度だけ適用した世界座標で足裏マーカーを追い、区間別の滑りと最悪フレームを残す。",
    ),
    "weight": (
        "characters",
        "歩幅と画角を固定し、着地後の荷重と視線のタイミングだけを比較する。等速再生と床グリッドの両方で確認する。",
    ),
    "arm": (
        "blender",
        "産業アームの各リンクを分離し、軸中心を表示する。把持・障害物の通過・解放を全景と手首の寄りで確認し、仮定した可動域を記す。",
    ),
    "identity": (
        "characters",
        "全方向で顔の特徴、体格、左右の印を照合する。背面の推測は別記し、承認済みの形とリグを保つ。",
    ),
    "body": (
        "characters",
        "身体だけで踏み込みから道具の静止までを試す。正面と側面から手首、肘の余白、足裏を確認してから二次動作を重ねる。",
    ),
    "grip": (
        "characters",
        "把持中の手のひら・親指・指先2点を小道具の座標系で追う。接触開始・最大荷重・解放を別角度で見て滑りと貫通を調べる。",
    ),
    "secondary": (
        "characters",
        "握りと接地を保ち、髪の遅れと衣服の収束を身体のみの版と比較する。干渉の最大フレームと前後を残し、手付けとシミュレーションを区別する。",
    ),
    "import": (
        "assets",
        "生成メッシュの原本を別コレクションに残す。原画と同じ投影で輪郭を照合し、素体・ワイヤー・回転図と寸法、三角形数、テクスチャ解像度を前後比較する。",
    ),
    "finish": (
        "blender",
        "製品の同じ角を反射が通る瞬間で材質案を比較する。摩耗箇所を実際の接触位置と照合する。",
    ),
    "street": (
        "blender",
        "歩ける街路の導線を先に決め、俯瞰と目線の高さの両方で曲がり角、壁との干渉、光源の位置を確認する。",
    ),
    "orbit": (
        "viewer",
        "GLBの選択部品とラベルを同じIDに結ぶ。背面、ズーム、回転、スマホ幅で遮蔽と追従を確認する。",
    ),
    "prototype": (
        "games",
        "基本図形で拾う・運ぶ・到達する一周を遊べるようにする。成功までの録画とコード上だけで確認した項目を分ける。",
    ),
    "replay": (
        "games",
        "初期状態に戻し、最短クリア・施錠・長押し・運搬中の再開を再現する。入力列と状態遷移を保存し、手動検査を区別する。",
    ),
    "control": (
        "games",
        "最高速と衝突形状を固定し、即応と加減速を比較する。斜め入力を正規化し、急旋回と停止距離を同じカメラで測る。",
    ),
    "follow": (
        "games",
        "追従カメラで足元と進路の両方を保つ。操作値を固定して通常版と揺れを抑えた版で同じ経路を走る。",
    ),
    "district": (
        "games",
        "運搬中に通れる複数の経路を作り、全行程で読み込み停止とカメラの衝突を記録する。",
    ),
    "sprite": (
        "games",
        "操作処理と差し替え用スプライトを分ける。傾きと移動の対応を無地の背景とプレイ映像で確認する。",
    ),
    "assembly": (
        "viewer",
        "部品IDと組立時の変換を保存する。分解から再組立までを往復させ、選択表示と元位置への復帰を検査する。",
    ),
    "launch": (
        "ui",
        "操作目的を冒頭で伝える。3Dと画像の読み込み失敗時にも説明とキーボード操作が残るか確かめる。",
    ),
    "hud": (
        "ui",
        "同じプレイ画面でHUDを3案比較する。小画面と横長画面で最初に読む情報と隠れる対象を記す。",
    ),
    "states": (
        "ui",
        "各UI状態を短文・長文、縦・横・デスクトップで試す。重なりの画面とDOM、フォーカス順、素材欠落時の挙動を残す。",
    ),
    "demo": (
        "motion",
        "元クリップの画角と速度を固定し、注釈のずれや変形を再生確認する。計測できない数値を演出に使わない。",
    ),
    "trailer": (
        "motion",
        "告知映像の尺とfpsを固定し、暗転の前後と小画面でのタイトルを検査する。文字なし素材も保存する。",
    ),
    "loop": (
        "motion",
        "周期の終点を重複出力しない。5秒24fpsなら0〜119を3周再生し、露出、軌道、粒子の継ぎ目を発生源で直す。",
    ),
    "cut": (
        "motion",
        "各編集点の直前4枚と直後4枚で移動方向と視線を照合する。ループ境界を含め、エンコード後も検査する。",
    ),
    "cel": (
        "drawing",
        "承認済み設定と空間配置を基にキーを決める。指の形と道具を持つ側を連続再生で追い、原画と完成候補を残す。",
    ),
    "sound": (
        "audio",
        "提供された効果音で接触音を2案比較する。環境音を固定し、同期位置と欠けた素材を記録し、音源別に保存する。",
    ),
    "roundtrip": (
        "cad",
        "両版の出力を再読込する。単位と座標系をそろえ、外寸、穴中心、径、体積を独立計算と比較し、未測定を明記する。",
    ),
    "dimensions": (
        "cad",
        "図面上の部位ID・シート・区画ごとに明記寸法、推定、矛盾を分ける。重要寸法が一致するまで対象の造形を保留する。",
    ),
    "plate": (
        "cad",
        "板の外寸、厚み、縁からの距離から穴中心を導く。非正値、縁抜け、穴同士の干渉を拒否し、STEP再読込で貫通と体積を確認する。",
    ),
    "resize": (
        "cad",
        "板幅だけを120から140 mmへ変える試験では、左端基準で"
        "右穴が20 mm、中央穴が10 mm移ることを再読込後に確認する。",
    ),
    "dxf": (
        "cad",
        "DXFのモデル空間をmm実寸で再確認し、レビュー用PDFの矢印、文字、穴ピッチを印刷寸法で検査する。",
    ),
    "explode": (
        "cad",
        "実在する部品の順序と軸を保ち、分解図の番号を部品表に結ぶ。不明な仕様は空欄にし、説明映像の範囲を明記する。",
    ),
    "gear": (
        "cad",
        "遊星歯車の基準径、位相、ねじれ方向、干渉を分けて調べる。断面・低速回転・分解図を残し、荷重や軸受が不明なら設計承認を保留する。",
    ),
    "sheet": (
        "blender",
        "承認版と候補の正面・側面・背面・決め画を同じ床、光、倍率、カメラで並べる。版名を画外に記し、接地、左右、欠品、輪郭を確認する。片方がなければ比較を止める。",
    ),
    "blind": (
        "operations",
        "制作者の説明を伏せて成果物と要件を照合する。再現条件、要件違反と好み、保護点、未確認を分け、修正の優先順位を3件以内で示す。",
    ),
    "restore": (
        "operations",
        "旧版の長所を失った最小の変更を切り分ける。新版の改善を残した別案を同条件で比較し、両立しない場合は監督に選択肢を示す。",
    ),
    "inspect": (
        "operations",
        "導入前に実行せず入口、依存、必要権限、通信、変更先を調べる。コード・重み・素材の利用条件を分け、未確認事項、最小試験、戻し方を記す。",
    ),
}

BY_KIND = {
    "mechanical": ("dimensions", "roundtrip", "arm", "explode", "gear"),
    "architecture": ("street", "district"),
    "prop": ("import", "finish", "grip"),
    "accessory": ("grip", "finish"),
    "vehicle": ("assembly", "finish", "orbit"),
    "character": ("identity", "body", "foot", "grip"),
    "face": ("identity", "sheet"),
    "hair": ("secondary", "identity"),
    "cloth": ("secondary", "body"),
    "nature": ("import", "street"),
    "fx": ("loop", "cut"),
    "rig": ("body", "foot", "weight", "grip", "arm"),
    "shot": ("cut", "loop", "sound", "follow"),
    "region": ("brief", "import"),
}


def plan(kinds):
    kinds = sorted(set(kinds))
    tasks = dict.fromkeys(key for kind in kinds for key in BY_KIND[kind])
    return {
        "source": SOURCE,
        "workflow": "field-guide",
        "cli": "astrally docs astra --field-guide TASK",
        "mcp": "astrally_plan(field_guide='TASK')",
        "game_oss": {
            "source": game_oss.SOURCE,
            "parts": {k: game_oss.for_part(k) for k in kinds if k in game_oss.BY_KIND},
        },
        "common": ["brief", "sheet", "blind", "restore", "inspect"],
        "suggestions": {key: TASKS[key][1] for key in tasks},
        "status": "reference_only",
    }


def lookup(term):
    query = unicodedata.normalize("NFKC", term).strip().casefold()
    result = {"source": SOURCE, "article": ARTICLE, "status": "reference_only"}
    if not query:
        return {
            **result,
            "groups": {
                k: {"title": name, "count": len(items)} for k, (name, items) in GROUPS.items()
            },
            "tasks": {key: group for key, (group, _) in TASKS.items()},
            "game_oss": {
                "source": game_oss.SOURCE,
                "all": "game-oss",
                "routes": list(game_oss.ROUTES),
                "groups": {"game-" + k: v for k, v in game_oss.GROUPS.items()},
            },
        }
    exact = query in TASKS or query in GROUPS
    groups = {
        key
        for key, (name, _) in GROUPS.items()
        if key == query or (not exact and (query in name.casefold() or query in key))
    }
    tasks = {
        key: dict(group=group, check=check)
        for key, (group, check) in TASKS.items()
        if key == query
        or group in groups
        or (not exact and (query in check.casefold() or query in key))
    }
    repos = {
        repo: dict(group=group, url=f"https://github.com/{repo}")
        for group, (_, items) in GROUPS.items()
        for repo in items
        if group in groups or (not exact and query in repo.casefold())
    }
    extra, routes = game_oss.search(query)
    if extra:
        if not repos and not tasks:
            result.update(source=game_oss.SOURCE, article=game_oss.ARTICLE)
        for repo, info in extra.items():
            if repo in repos:
                repos[repo]["game_oss"] = info
            else:
                repos[repo] = info
        if routes:
            result["routes"] = routes
    return {**result, "tasks": tasks, "repositories": repos, "before_use": TASKS["inspect"][1]}
