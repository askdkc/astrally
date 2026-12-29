"""Task-based game development references, kept separate from installed engines."""

from typing import NamedTuple

SOURCE = "https://x.com/nagi_aiwatch/status/2134587321706274983"
ARTICLE = "https://x.com/i/article/2134576069676064768"


class Option(NamedTuple):
    group: str
    name: str
    use: str
    skip: str
    check: str
    repo: str


OPTIONS = (
    Option(
        "pixel",
        "Pixelorama",
        "ドット絵の作画とアニメ",
        "既存の連番を梱包するだけ",
        "透過とコマ順を再生確認",
        "Orama-Interactive/Pixelorama",
    ),
    Option(
        "pixel",
        "LibreSprite",
        "従来のAseprite風の操作でドット絵を編集",
        "新しい固有機能に依存する原稿",
        "複製でレイヤーとパレットを往復",
        "LibreSprite/LibreSprite",
    ),
    Option(
        "pixel",
        "Free Texture Packer",
        "スプライトシートと座標を出力",
        "単一画像のまま使える",
        "原点・余白・隣接セルのにじみを確認",
        "odrick/free-tex-packer",
    ),
    Option(
        "pixel",
        "Laigter",
        "動く照明に合わせた2D法線マップ",
        "光が固定で絵に陰影がある",
        "左右から照らし凹凸の向きを検査",
        "azagaya/laigter",
    ),
    Option(
        "mesh",
        "Blockbench",
        "ローポリとドット調のテクスチャ",
        "写実的な曲面や厳密な寸法が必要",
        "書き出し後の輪郭とUVを確認",
        "JannisX11/blockbench",
    ),
    Option(
        "mesh",
        "CurioMesh",
        "スキャンした岩や倒木の軽量化・自動リトポ",
        "機械の穴や可動部の寸法を自動処理だけで維持したい",
        "原本の複製で破面・非多様体・輪郭・三角形数を再検査",
        "CurioCrafter/CurioMesh",
    ),
    Option(
        "mesh",
        "glTF-Transform",
        "GLBが重いときの配信用圧縮",
        "形状やウェイトの修正が先",
        "実機で復号し容量・読込時間・材質・動作を比較",
        "donmccurdy/glTF-Transform",
    ),
    Option(
        "motion",
        "Mesh2Motion",
        "キャラが棒立ちでGLBの骨と動きを試したい",
        "承認済みのリグを置換する必要がある",
        "バインド姿勢・接地・関節を再生確認。コードと動作素材の条件を別に確認",
        "Mesh2Motion/mesh2motion-app",
    ),
    Option(
        "motion",
        "UniRig",
        "動物を含む骨格とウェイトの推定",
        "対象版のCUDA環境や重みを用意できない",
        "左右の取り違えと極端な屈曲を検査",
        "VAST-AI-Research/UniRig",
    ),
    Option(
        "motion",
        "Handcraft",
        "指のポーズや握りを重ねる",
        "全身の歩行が課題",
        "両手の指軸と小道具への滑り・貫通を検査",
        "kevintngo/handcraft",
    ),
    Option(
        "motion",
        "KawaiiPhysics",
        "Unreal Engineで髪やスカートを揺らす",
        "UE以外の環境や同じ骨を別の物理系で駆動中",
        "停止・旋回時の収束と衝突を確認",
        "pafuhana1213/KawaiiPhysics",
    ),
    Option(
        "motion",
        "UniVRM",
        "UnityでVRMを往復",
        "VRMを扱わない",
        "表情・目線・揺れ物の再読込を確認",
        "vrm-c/UniVRM",
    ),
    Option(
        "level",
        "LDtk",
        "タイルマップの配置ルールを再利用",
        "規則化しにくい自由配置が中心",
        "再生成後に当たり判定と手編集箇所を比較",
        "deepnight/ldtk",
    ),
    Option(
        "level",
        "Tiled",
        "マップ上の自由配置と複数レイヤー",
        "専用の自動配置だけで足りる",
        "座標と属性を往復し、本体と組み込みライブラリの条件を分ける",
        "mapeditor/tiled",
    ),
    Option(
        "level",
        "TrenchBroom",
        "箱組みで3Dステージを仮組み",
        "完成時の質感を判断したい",
        "通路幅・段差・視界を実際に歩いて確認",
        "TrenchBroom/TrenchBroom",
    ),
    Option(
        "level",
        "func_godot",
        "mapをGodot 4のシーンへ変換",
        "他のエンジンへ渡す",
        "縮尺・軸・衝突形状と再取込を確認",
        "func-godot/func_godot_plugin",
    ),
    Option(
        "level",
        "Terrain3D",
        "Godotの屋外地形と植生",
        "室内だけの小規模シーン",
        "遠近のLOD切替と歩行時の接地を確認",
        "TokisanGames/Terrain3D",
    ),
    Option(
        "surface",
        "Effekseer",
        "エンジン間でエフェクトを再生",
        "対応ランタイムを導入できない",
        "対象端末で透明合成と負荷を確認",
        "effekseer/Effekseer",
    ),
    Option(
        "surface",
        "TsubuNova",
        "ブラウザで3Dエフェクトを編集",
        "Godot側で必要な.NET環境を使えない",
        "対象版の書出しと再生経路を確認",
        "HarukiExplorer/tsubunova",
    ),
    Option(
        "surface",
        "Material Maker",
        "ノードで質感を反復生成",
        "一箇所の手描き補修だけ",
        "タイル境界と粗さ・法線の色空間を確認",
        "RodZill4/material-maker",
    ),
    Option(
        "surface",
        "ArmorPaint",
        "モデルに直接3Dペイント",
        "ビルド条件や配布形態が合わない",
        "対象ソースと配布版の違い、UVの継ぎ目を確認",
        "armory3d/armory",
    ),
    Option(
        "sound",
        "jsfxr",
        "仮のレトロ効果音・SE",
        "録音素材の編集が目的",
        "同時発音時のピークと長さを確認",
        "chr15m/jsfxr",
    ),
    Option(
        "sound",
        "Furnace",
        "チップ音源の打ち込み",
        "仮の短いSEだけ",
        "書出し後の音色とループ境界を確認",
        "tildearrow/furnace",
    ),
    Option(
        "sound",
        "Audacity",
        "録音の切り出しと音量調整",
        "ゲーム内の再生制御が課題",
        "端のクリックとピークを確認",
        "audacity/audacity",
    ),
    Option(
        "logic",
        "Dialogic",
        "Godotでアクション中の会話を制御",
        "対象版の互換性が未確認",
        "会話中の操作抑止と再開を確認",
        "dialogic-godot/dialogic",
    ),
    Option(
        "logic",
        "Ren'Py",
        "ビジュアルノベルの分岐と既読管理",
        "既存の3Dゲーム内に会話だけ足したい",
        "分岐後の保存と復帰、同梱ライブラリの条件を確認",
        "renpy/renpy",
    ),
    Option(
        "logic",
        "UniTask",
        "Unityの非同期処理を整理",
        "単純な同期処理で足りる",
        "画面遷移と破棄時のキャンセルを確認",
        "Cysharp/UniTask",
    ),
    Option(
        "logic",
        "LimboAI",
        "Godotの敵AIを行動木で整理",
        "少数の状態遷移だけで十分",
        "中断後の復帰と複数体の負荷を確認",
        "limbonaut/limboai",
    ),
    Option(
        "study",
        "godot-demo-projects",
        "Godotの最小例から挙動を調べる",
        "完成ゲームの土台を探している",
        "対象版とデモ単位の依存を照合",
        "godotengine/godot-demo-projects",
    ),
    Option(
        "study",
        "Godot Open RPG",
        "ターン制RPGの状態管理を学ぶ",
        "保守込みの完成品が必要",
        "戦闘からフィールドに戻る状態を追跡",
        "gdquest-demos/godot-open-rpg",
    ),
    Option(
        "study",
        "Godot Visual Effects",
        "視覚効果の構成を学ぶ",
        "収録画像をそのまま商用に流用したい",
        "コードと画像の利用条件を分離し、自作素材で再検査",
        "gdquest-demos/godot-visual-effects",
    ),
    Option(
        "study",
        "Celeste",
        "公開範囲のプレイヤー処理を読む",
        "本体や素材の再利用が目的",
        "公開された範囲と利用条件を確認",
        "NoelFB/Celeste",
    ),
)

GROUPS = {
    "pixel": "ドット絵・スプライト",
    "mesh": "3D軽量化",
    "motion": "キャラクターの動き",
    "level": "ステージ・背景",
    "surface": "エフェクト・質感",
    "sound": "音・効果音",
    "logic": "会話・敵AI・実装",
    "study": "実装事例",
}
ROUTES = {
    "game-2d": {
        "sprites": ["Pixelorama", "Free Texture Packer"],
        "moving_light_only": ["Laigter"],
        "map": ["LDtk"],
        "effects_audio": ["jsfxr"],
    },
    "game-3d": {
        "scanned_nature": ["CurioMesh", "glTF-Transform"],
        "character": ["Mesh2Motion"],
        "optional_fingers": ["Handcraft"],
    },
    "game-godot": {"blockout": ["TrenchBroom", "func_godot"]},
}
# Narrow the candidate set by part without assuming a target engine or a scan.
BY_KIND = {
    "nature": ["CurioMesh", "glTF-Transform"],
    "mechanical": ["glTF-Transform"],
    "vehicle": ["glTF-Transform"],
    "prop": ["Blockbench", "Material Maker", "ArmorPaint", "glTF-Transform"],
    "accessory": ["ArmorPaint", "glTF-Transform"],
    "architecture": ["TrenchBroom", "func_godot", "Material Maker"],
    "character": ["Mesh2Motion", "UniRig", "Handcraft", "UniVRM"],
    "rig": ["Mesh2Motion", "UniRig", "Handcraft"],
    "hair": ["KawaiiPhysics"],
    "cloth": ["KawaiiPhysics"],
    "fx": ["Effekseer", "TsubuNova"],
}


def for_part(kind):
    result = {"status": "reference_only", "candidates": BY_KIND[kind].copy()}
    if kind in {"mechanical", "vehicle"}:
        result["check"] = (
            "機械は部品ID・穴径・軸・可動隙間と破面を再検査する。自動リトポを既定にしない。"
        )
    if kind == "nature":
        result["check"] = "岩や倒木のスキャンに限り複製で試す。圧縮前に輪郭・破面・UVを確認する。"
    return result


def search(query):
    routes = ROUTES if query == "game-oss" else {k: v for k, v in ROUTES.items() if k == query}
    selected = {
        name for branches in routes.values() for steps in branches.values() for name in steps
    }
    matches = {}
    for item in OPTIONS:
        if (
            query == "game-oss"
            or item.name in selected
            or query == "game-" + item.group
            or (
                not routes
                and query
                in " ".join((item.name, item.repo, item.use, GROUPS[item.group])).casefold()
            )
        ):
            matches[item.repo] = {
                "name": item.name,
                "group": "game-" + item.group,
                "use": item.use,
                "skip": item.skip,
                "check": item.check,
                "url": "https://github.com/" + item.repo,
                "source": SOURCE,
            }
    return matches, routes
