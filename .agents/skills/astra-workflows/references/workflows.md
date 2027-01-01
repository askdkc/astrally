# Workflows from Astra cases

The steps and tests below are local adaptations. Sources include the [pinned collection](sources.md) and directly supplied examples. Their claims are unverified. Each recipe link goes to the curator’s interpretation.

## game-oss

**ゲーム開発で詰まった作業からOSSの候補を選ぶ**

Cues · 2134587321706274983 2134576069676064768 個人ゲーム開発 OSS地図 32本のOSS CurioMesh Mesh2Motion GLBが重い キャラが棒立ち スキャン岩 倒木の軽量化 game-2d game-3d game-godot

**Use** 作業を一つに絞り、現状の入力形式と対象エンジンを確認する。外部候補の導入は自動で行わない。

**Build** `astrally docs astra --field-guide game-oss` または astrally_plan(field_guide="game-oss") で全候補を引く。game-2d、game-3d、game-godot で用途別の経路を確認する。 静的メッシュの実処理は astrally_guide(name="3d-creation") を読み、game_export.method と max_triangles を設定して `astrally create-3d parts.json --game-ready NEW_DIR` を実行する。lod と quads は CurioMesh、keep は形状維持。glTF-Transform で圧縮し、復号照合と Lispect 検査を行う。

**Check** use、skip、check を読み、導入前にコード・素材・動作データと配布版の条件を個別に調べる。複製で試し、保存後に形、動き、負荷を比較する。

**Repair** 岩や倒木の自動リトポを機械に一律適用しない。破面、穴、可動部は元の形状に戻って直す。GLB圧縮は形状確認の後に行う。

- [@nagi_aiwatch](https://x.com/nagi_aiwatch/status/2134587321706274983) · [OSS地図](https://x.com/i/article/2134576069676064768)

## field-guide

**Find a review task or repository by production need**

Cues · 2137120456121409974 2136920324017188864 228-repos 制作ツール索引 228リポジトリ everyonebpup

**Use** Choose one observable requirement and the relevant component from create-3d --plan. Keep the approved baseline and identify the details to preserve.

**Build** Use `astrally docs astra --field-guide` or astrally_plan(field_guide="") for the index. Supply a task such as foot, a group such as cad or a repository name to search locally.

**Check** Read sheet and blind for matched views and independent inspection. Check actual files, unresolved assumptions and protected details. Read inspect before considering any external project. No listed repository is automatically approved or installed.

**Repair** Use restore to isolate a regression on a copy. Repeat the original comparison, including all required views, and record missing evidence separately.

- [@everyonebpup](https://x.com/everyonebpup/status/2137120456121409974) · [Article](https://x.com/i/article/2136920324017188864)

## contour

**Compare artwork and rendered contours across revisions**

Cues · 輪郭補正 赤と青の線 原画と3Dのずれ お手本と3Dのずれ rinkaku-hosei contour-comparison 2137862493552902567

**Use** Diagnose visible outlines or traced features from matched orthographic views. A single view cannot establish depth.

**Build** Read astrally_guide(name="3d-creation"). Use astrally_contour or `astrally board contour --ref ref --model renders/v1 renders/v2 --out review`. Use same alignment for fixed cameras.

**Check** Inspect compare.png before reading signed bands and per-view regressions in result.json. Lispect checks arithmetic only. Keep required board and independent reviews.

**Repair** Choose one of up to three discrepancies, edit the shared geometry on a copy and recapture every view. Reject visual regressions.

- [@ojigineko_tips](https://x.com/ojigineko_tips/status/2137862493552902567) · [輪郭補正](https://rinkaku-hosei.pages.dev/)

## blender-loop

**Review headless Blender frames with Codex and repair the editable source**

Cues · headless-blender blender-headless codex-blender 3d-cg-creation-workflow ヘッドレスBlender 裏Blender 目視修正ループ 時短3D動画 2135743374787227777

**Use** Choose this for local, self-contained Blender shots after the required artwork and setup checks. Keep live edits and mandatory MCP or supervised stages on their established routes.

**Build** Read astrally_guide(name="3d-creation"). Codex maintains the reviewed scene.py and saves a fresh editable revision. Run `astrally blender --blend shot.blend --preview look-r01` in a clean process.

**Check** Open the individual PNGs and preview.png. Compare foreground, contacts, distant repetition and lighting at fixed times. Review timed playback and obtain independent still acceptance before the full-quality `--sequence`. Decode and inspect the MP4.

**Repair** Record the frame, location, protected detail and predicted change. Edit the shared source, rebuild separately and inspect the same frames and the whole model. Use `--resume` only for an interrupted, unchanged take.

- [@29meat_ai](https://x.com/29meat_ai/status/2135743374787227777) describes visual iteration in background Blender. Timing depends on the scene and device.

## hybrid-turntable

**img2threejs · 8方向の画像から3D化して360度回転できるGLBを作る**

Cues · img2threejs image-to-3d images-to-3d multiview-texturing eight-view 8-view 360-degree-character 360-viewer turntable-to-glb 8方向から3D 8方向の画像 8方向の写真 8方向で3D 画像から3D化 イラストを3D化 動画から3D化 360度回転 360°回転 後頭部が透け 襟足の裏

**Use** For an interactive character turn from registered drawings or a video panel. Keep raw img2threejs trials separate from a hybrid study. Preserve artwork and rig approvals.

**Build** Call astrally_img2threejs({}) and read astrally_guide(name="img2threejs"). Pin eight actual views, build one editable parts spec and GLB, test in clay, then bake only visible material details into stable UVs. Keep the face, nape, hair and costume separate.

**Check** Reopen the same GLB. Inspect full body and head every 45°, between references, above and below. At 135°, 180° and 225° look up at the nape. Check closure, secondary lips or eyes, moving light and manual orbit.

**Repair** Compare clay and pigment without hair. Close boundary loops and separate rear UVs or materials from the portrait. Preserve the best baseline and retest all views. A study cannot grant approval.

- [img2threejs](https://github.com/img2threejs/img2threejs) · [UV seams and material groups](https://threejsresources.com/guides/custom-buffergeometry). The hybrid finish is a separate local workflow.

## settei

**Build or repair one JAPANIMATION character reference pack**

Cues · settei character-3d generated-mesh outfit-change 生成メッシュ 素体保護 換装 anime-character character-reference character-making character-creation character-design character-sheet character-pack model-sheet reference-pack head-studies expression-sheet turnaround VTuber キャラ資料パック キャラ作り キャラクター作り キャラデザ 設定資料 キャラクター設定 キャラ設定 設定画 設定指示書 頭部8方向 全身8方向 表情集 アニメキャラクター生成

**Use** Start from the requested deliverable, the current character ID and the exact approved revision. Identify which views are observed, inferred, missing or rejected.

**Build** Read astrally_guide(name="character-pack"). Request astrally_japanimation(plan=["model-sheet"]) for the eight-sheet worksheet or plan=["character-modeling"] for a production build. For Blender fitting or cleanup use plan=["character-3d"] and read character_3d. Review distinct front and three-quarter designs before projecting any turnaround.

**Check** Can another artist reproduce the profile, back and smile? Match eight full-body and eight head views separately, compare expressions to neutral and trace hair, costume and palette through the turn. Check joint limits and playback after the relevant approvals.

**Repair** Keep missing views open. Resolve registration and version conflicts before changing form. Return a rejected master to design, repair projection errors on the shared model and recheck every affected view. Preserve the director's pending decisions.

- [Character 3D](../../japanimation-workflow/references/character-3d.md) · [Character pack](../../japanimation-workflow/references/character-pack.md) · [modeling demonstration](https://x.com/manaimovie/status/2132791365281120381) — The eight sheets come from the supplied specification. The demonstration covers the modeling sequence.

## gait

**Recreate a walk or run with 3D motion references for JAPANIMATION**

Cues · motion-recreation gait-motion-lab walk-cycle run-cycle recreate-this-walk recreate-this-run walking running locomotion foot-slide ground-reaction-force 歩行再現 歩きの再現 走りの再現 床反力 足圧中心 足滑り モーション再現

**Use** Match human footsteps and weight transfer to an original or design a steady stride for an approved performance. Record the edit clock, observed contacts and hidden intervals.

**Build** Request astrally_japanimation(plan=["world-first","gait"]) and astrally_guide(name="gait"). Use astrally_gait_reference with a clip such as F01_walk and a new output directory. Align the travelling BVH to the approved rig and retain the source timing for comparison.

**Check** Look for braking and push-off on opposite feet. Separate contact, peak load, knee flexion and the lowest center of mass. The forces are estimates. Run direct gait-audit on the reopened target's own samples and review the composite at speed.

**Repair** Check travel, shoe height, leg reach and pivot timing on both sides before editing the hips. Recheck interpolated poses and stride boundaries. Author starts, turns and stops separately.

- [@nabe_ai_dev_pt](https://x.com/nabe_ai_dev_pt/status/2135025955135721672) · [gait-motion-lab](https://github.com/na-bey/gait-motion-lab) provides synthetic, in-place examples. Astrally adds continuous travel.

## anyhair

**Convert a polygon hair shell to strands or beta hair cards with AnyHair**

Cues · any-hair mesh-to-groom hair-grooming hair-cards hair-mesh hair-creation hair-creating ヘアカード 髪メッシュ 毛髪生成 髪の生成 ヘアグルーミング

**Use** Choose this for a reviewed polygon hairstyle. Keep the original silhouette, hairline, parting and editable Blender master.

**Build** Read astrally_guide(name="anyhair") or `astrally docs prompts anyhair`. Set `"authoring": "anyhair"` on a hair part. Run `astrally anyhair hair.glb -o hair-r01 --plan` and inspect the selected mesh before converting into a new directory.

**Check** Verify the manifest, reopen the groom or GLB cards on a Blender copy, and compare all eight views, root attachment, contacts, highlights and movement. Keep independent review pending.

**Repair** Check units, axes, node selection and scalp UVs before adjusting density. Repair gaps or penetrations at the source and repeat the same views and turn.

- [AnyHair](https://github.com/baitouwuya/any-hair) · [Bundled v1.4.3 CLI](https://github.com/baitouwuya/any-hair/blob/v1.4.3/docs/cli.md)

## conceptual-smooth-rigging

**Inspect joint volume and contact on an editable 3D rig**

Cues · smooth-rigging joint-collapse knee-snap foot-sliding moving-support 足滑り 関節の潰れ 膝の跳ね 動く足場

**Use** Compare a compressed joint or drifting grip in CG or the 3D pass of JAPANIMATION.

**Build** Read `astrally docs prompts conceptual-smooth-rigging` or astrally_guide(name="conceptual-smooth-rigging"). Preserve the master. Compare bind and bent cross-sections from two angles on a copy.

**Check** After rig approval, track evaluated points in support space. Run `astrally rig-motion-check TRACE.json` and review peaks, missing intervals and the uninterrupted action.

**Repair** Separate occlusion from loss of thickness. Check topology and weights before correctives. Check contact ownership before changing keys. Reopen and retest both sides.

- [Conceptual Smooth Rigging](https://github.com/gokayfem/conceptual-smooth-rigging)

## unimate

**Try UniMate motion on an approved character, animal or articulated object**

Cues · text-to-motion text-to-animation skeletal-motion rig_preprocess UniML3D テキストからモーション 骨格モーション生成

**Use** Generate action candidates after artwork, model, fit and rig approval. Keep the Blender rig and its existing actions editable.

**Build** Read astrally_guide(name="unimate") or `astrally docs prompts unimate`. Check rights first (released weights are CC BY-NC 4.0). Export a single rig on a copy, review joint labels and facing, then sample a short action in a fresh directory.

**Check** Run `astrally unimate-check` on the samples and canonical GLB. Compare protected poses, root travel, ground contacts and turns on a reopened Blender copy at shot cadence.

**Repair** For reversed travel or swapped limbs, correct facing or labels and rebuild from the same export. For sliding, check scale, timing and root transforms before changing contact keys. Keep acceptance pending.

- [UniMate](https://github.com/Friedrich-M/UniMate) · [Custom rigs](https://github.com/Friedrich-M/UniMate/tree/main/data_process/rig_preprocess) · [Model card](https://huggingface.co/Linzhan/UniMate)

## tawawa

**Compare torso secondary motion for an approved adult anime CG character**

Cues · tawawa-engine Tawawa_Engine タワワエンジン

**Use** Try a Tawawa motion reference after rig approval when the shot calls for torso secondary motion on a confirmed adult character.

**Build** Read astrally_guide(name="tawawa") or `astrally docs prompts tawawa`. Call astrally_tawawa_bake for a short reference once the character is confirmed adult. Use the matching mesh and MDD, or supply reviewed target weights in a standalone installation.

**Check** Verify the cache with Lispect. On the reopened Blender rig copy, compare timing, clearance, silhouettes and settling against the existing action.

**Repair** Check axes, edit time and rig mapping before adjusting the candidate action. Recheck both sides and every shot frame on the saved revision.

- [Tawawa Engine](https://github.com/Cartelet0423/Tawawa_Engine)

## candid

**Direct a candid moment and check what makes a shot feel staged**

Cues · AI-slop AI-realism UGC phone-footage handheld-video documentary-style Muse-2 Muse-Video-2 AIっぽ AI臭 AI感 生成感 作り物っぽ スマホ撮影 スマホ動画 ドキュメンタリー調 生活感 生活音 2134231591895322866

**Use** Locate the first unmotivated reaction, camera correction or sound. Preserve deliberate staging, animation style, music and locked timing.

**Build** Read astrally_guide(name="candid") or run `astrally docs prompts candid`. Give the subject a task and the observer a position. Pin identity, costume and prop details separately. Time the trigger, response, background activity and local sound together.

**Check** Play the decoded cut muted and with sound. Can you see what changed the subject's attention? Does the operator react to something they could perceive? Follow a distinctive detail through occlusion and listen past the cut.

**Repair** Mark the first false beat and a detail to protect. Compare one change to the acting, camera, set or sound at matching frames. Remove unjustified shake or focus hunting and replay all affected joins.

- [@billelxyz](https://x.com/billelxyz/status/2134231591895322866) — Billel reports a prompt revision for Muse Video 2. The timed review and local example are Astrally adaptations.

## unreal-background

**Build a realistic Unreal Engine background that keeps moving off camera**

Cues · Unreal-Engine Unreal-environment Unreal-city Unreal-walkthrough UE UE5 UE-background UE-walkthrough photoreal-background realistic-background autonomous-background computed-background airfield アンリアルエンジン 実写調背景 動き続ける背景 飛行場

**Use** Consider Unreal Engine for an editable location with activity visible from multiple cameras or a walkthrough. Honor the requested engine, approved style and production gates.

**Build** Read astrally_guide(name="unreal-background") or run `astrally docs prompts unreal-background`. Build near, middle and distant geometry at scale. Drive Blueprint actors, lights and sound from one world clock. Use the same level for the walkthrough and Sequencer.

**Check** Follow one vehicle behind an occluder and across a cut. Compare its position, reflections and sound after playback, direct seek and reload. Inspect individual meshes at the closest approach and compare the Movie Render Queue preview with the matched live camera.

**Repair** If a vehicle restarts, trace the time origin and visibility-dependent updates. If a silhouette breaks, replace the shared blockout and inspect every instance from both directions. Repeat the move on the saved revision.

- [@YuukiM0rita](https://x.com/YuukiM0rita/status/2133548265010278548) — The author describes an autonomous airfield, a render with sound and a UE walkthrough, and flags rough individual assets. The implementation above is Astrally’s proposal.

## archive

**Reconstruct a place from conflicting records**

Cues · historical historic archival archive archives reconstruction reconstruct plans blueprint blueprints landmark Blender Sutro Palace 建築 復元 図面 史料 古写真 復原

**Use** Choose a place and a date. Separate evidence for the footprint, height and finish. A postcard may establish a roof profile without establishing scale.

**Build** Index plans, elevations and photos by date and viewpoint. Use a known distance to set units. Build one structural bay, repeat it from shared dimensions and reserve a different photo to test the result. Mark inferred backs and missing ranges explicitly.

**Check** Project the roofline, column spacing and openings into the held-out photo. Compare near and far bays before adding weathering. Document the source for each contested feature.

**Repair** If spacing drifts, test lens and scale against several landmarks before moving a column. If dates conflict, separate the eras. Retest every instance after correcting the module.

- [@sharifshameem](https://x.com/sharifshameem/status/2131470229683548483) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/sutro-baths-blender-6-3.md) — Reports using archival plans and photos in Blender, then refining the result. OpenAI affiliation noted.
- [@Dimillian](https://x.com/Dimillian/status/2131468152685121921) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/crystal-palace-blender-6-3.md) — The post identifies Blender for the glass hall. Its measurement method is unknown. OpenAI affiliation noted.
- [Sharif Shameem](https://x.com/sharifshameem/status/2131472455046930477) — The resource index points to a follow-up about separating construction and refinement.

## phases

**Keep a plan, cutaway and construction sequence consistent**

Cues · timelapse phases construction floorplan cutaway walkthrough architecture time-lapse Sagrada 断面 平面図 タイムラプス 増築 建設

**Use** Choose this when the viewer must recognize the same structure across dates or projection changes.

**Build** Give each component a stable ID, a parent and a supported date range. Derive section visibility, plan outlines and full geometry from the same coordinates. Use the last supported phase when a date is uncertain and disclose inferred transitions.

**Check** Scrub one frame either side of each change. Track one corner, doorway and roof joint from plan to perspective and back. Compare the final stage with a separate record.

**Repair** Resolve floating additions in the parent schedule. If anchors jump, inspect the projection, origin and clipping plane. Keep the world fixed while debugging transitions.

- [@krishnerkar](https://x.com/krishnerkar/status/2131877531280347304) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/krishnerkar-347304.md) — Reports gathering plans and archival imagery to model construction history in Blender.
- [@adrianabelarde](https://x.com/adrianabelarde/status/2131606865507414464) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/adrianabelarde-414464.md) — A plan opens into a house. The post does not establish a toolchain.

## street-profile

**街並みの反復を用途と断面から見直す**

Cues · 街並みが単調 建物が同じ 家が同じ コピペ感 コピペのような街 同じ建物 同じ家 建物の反復 repetitive-buildings identical-houses copy-paste-buildings

**Use** 屋根や入口の繰り返しが目につく街区。

**Build** world の配置 ID と通路幅を保ち、隣接区画の用途を照合する。荷揚げ口と梁、店舗の庇と支柱など、用途が決める断面を一棟の生成元で試す。

**Check** 街の両端から同じ灰色で描画し、棟線と入口だけで用途を区別できるか、扉の可動域が残るか確認する。

**Repair** 反復が残れば配置規則と共通部品を分けて調べる。建物全体の拡縮は避ける。

- [starwakelabs-sketch/game-model-detail · 01](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/streets.md)

## window-reveal

**窓と扉の奥行きを斜めから確かめる**

Cues · 窓が平面 窓が薄 窓が貼 窓が壁 窓がのっぺり 窓の奥行き 窓枠 窓がシール ドアが平面 flat-windows flat-window window-depth

**Use** 正面では成立する開口部が斜めから見ると壁と一体に見える場合。

**Build** Sculta の壁断面で開口寸法を固定し、見込み、枠、押縁、ガラスの位置を別々に定義する。開閉する建具は蝶番の軸も保存する。

**Check** 正面と壁沿いの灰色表示で、手前の枠が奥の面を隠す幅の変化を追う。開放時の壁との干渉も見る。

**Repair** 断面に段差があれば法線と裏面の表示を調べ、欠けた側面を生成元で閉じる。

- [starwakelabs-sketch/game-model-detail · 02](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/streets.md)

## roof-edge

**屋根の厚みと瓦の重なりを確認する**

Cues · 屋根が薄 屋根が紙 瓦屋根 瓦が 屋根瓦 軒先 thin-roof roof-tiles roof-eaves

**Use** 見上げたときに屋根が一枚板に見える場合。

**Build** 屋根勾配を保存し、Sculta で垂木と鼻隠しを含む軒先一間を切り出す。水が下段へ流れる重なりを作り、棟とけらばに端部材を置く。

**Check** 軒下を移動して逆光で空が漏れないか調べる。煙突との交点と隅棟でも瓦の支持を確認する。

**Repair** 反復部と端部の切断位置を合わせる。遠景の簡略版でも軒の厚みは残す。

- [starwakelabs-sketch/game-model-detail · 03](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/streets.md)

## arch-passage

**門の内側と通行範囲を検査する**

Cues · 城門 アーチの裏 アーチの内 門をくぐ アーチ門 archway gatehouse arch-soffit

**Use** 門を通る途中で壁や天井が消える場合。

**Build** world の通行領域を確保し、Sculta の同じ内周曲線から表裏の輪郭とアーチ下面を生成する。くさび形の石を左右の支点までつなぐ。

**Check** 低い視点で下面の継ぎ目を見て、実際の衝突形状で往復する。光漏れと移動を妨げる箇所を別々に記録する。

**Repair** 裏面の向き、石の端点、衝突用メッシュを順に分離し、該当する生成規則を直す。

- [starwakelabs-sketch/game-model-detail · 04](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/streets.md)

## stone-road

**石畳の凹凸と歩きやすさを両立させる**

Cues · 石畳 敷石 石板路 轍 cobblestone cobblestones paving-stones wheel-ruts

**Use** 近距離で舗装が平面に見える場合。

**Build** world の路面断面に排水勾配と車幅に合う轍を置く。近景の敷石には側面を与え、目地の底に下地を通す。歩行用の面は別に保つ。

**Check** 地面すれすれの横移動で目地の遮蔽を見て、通常速度で歩いたときの上下動とちらつきを調べる。

**Repair** 段差でつまずくときは衝突面を調整する。模様の反復だけが残る場合は surface の繰り返し幅を検査する。

- [starwakelabs-sketch/game-model-detail · 05](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/streets.md)

## basket-weave

**籠の編み目の前後関係を検査する**

Cues · 編み籠 籐籠 籐かご 籐カゴ 籠の かごの カゴの 編み目 果物かご wicker-basket woven-basket basket-weave

**Use** 籠の側面が輪の積み重ねに見える場合。

**Build** 口と底の輪郭を保つ。平織りの閉じた一周なら縦骨を偶数本にし、骨番号と段番号の和の偶奇で帯の通る側を決める。Blender のカーブに扁平な断面を与える。

**Check** 縁に沿って横移動し、交点の隠れ方、最後の骨と最初の骨の間、持ち手の固定、底と中身の接触を見る。

**Repair** 継ぎ目だけが乱れれば周回の位相を、帯が交差すれば厚みと逃げ量を再計算する。

- [starwakelabs-sketch/game-model-detail · 06](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/props.md)

## cart-contact

**車輪と支脚の接地を測る**

Cues · 車輪が 車輪の 荷車 タイヤが浮 車軸 浮いた車輪 floating-wheels floating-wheel cart-wheel wheel-contact

**Use** 坂道や不整地で車体が浮く場合。

**Build** world の同じ時刻で左右の輪と支脚の直下を採取する。車軸とハブの同心を保ち、車体の高さと傾きを一体で調整する。

**Check** 左右別に輪の最下部と路面の高さの差を単位付きで記録する。地表から一回転を追い、振れと荷台への干渉も見る。

**Repair** 支持点が合わなければ軸の原点、実半径、描画面と衝突面の差を切り分ける。片輪の引き伸ばしは避ける。

- [starwakelabs-sketch/game-model-detail · 07](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/props.md)

## barrel-rope

**樽のたがと巻き綱の支持を確認する**

Cues · 木樽 樽の 巻き綱 巻きロープ ロープが 樽が barrel-hoops wooden-barrel coiled-rope

**Use** たがや綱が樽から浮く、または胴に埋まる場合。

**Build** Sculta で側板の膨らみを高さごとの半径として共有し、各たがの内径を決める。綱は Blender で蓋から続く一本の経路に沿わせる。

**Check** 斜め後ろからたがの上下端と板の隙間を見て、綱の各周と末端が何に載るか追う。

**Repair** 曲がりで撚りが反転すればカーブの傾きと断面方向を調べる。木目は板の長手に合わせる。

- [starwakelabs-sketch/game-model-detail · 08](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/props.md)

## awning-tension

**日よけの固定点と張力を確認する**

Cues · 日よけ 日除け 天幕 オーニング テントが硬 awning canopy-cloth

**Use** 布が板のように見える、または支えが見えない場合。

**Build** Blender で壁の金具、前桁、綱の端を固定し、支持点間だけにたるみを与える。縁の折り返しを別断面で確認する。

**Check** 格子模様で伸びを確認し、真下と通りの向かいから裏面、支柱の貫通、ドアの開閉、雨水の流れを見る。

**Repair** しわの向きが引張方向から外れれば固定範囲と布の余長を見直す。

- [starwakelabs-sketch/game-model-detail · 09](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/props.md)

## fruit-stack

**果物の山の支持関係を調べる**

Cues · 果物が 果物の山 果物の配置 青果 果物売り場 fruit-pile fruit-stack fruit-stall

**Use** 陳列が格子状に見える場合。

**Build** 容器と棚板を固定し、へたのくぼみや肩の異なる少数の形を安定した ID で配置する。底から順に下段の隙間へ積む。

**Check** 真上と横から最上段の一個を選び、支持点と重心の関係を確認する。容器の縁、皿、棚受けにも隙間がないか見る。

**Repair** 浮きや貫通は配置時の半径と接触判定を直し、同じ乱数シードで再生成する。

- [starwakelabs-sketch/game-model-detail · 10](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/props.md)

## edge-finish

**素材ごとの面取りと法線を見分ける**

Cues · プラスチック感 プラスチックっぽ プラスチックに見 プラっぽ 面取りが 角が鋭 ベベルが plastic-looking plastic-look sharp-edges bevel-artifacts

**Use** 石、木、金属の縁に同じ光沢が出る場合。

**Build** 実寸の灰色モデルを斜光で比べる。石の欠け、木の丸み、薄板の曲げをそれぞれ加工法に合わせ、面取り幅だけを段階的に変える。

**Check** 横移動で平面のうねりと縁の反射を追う。材質を戻したときだけ出る筋は UV 境界と法線マップで照合する。

**Repair** 灰色でも歪む場合は薄い箇所の自己交差と分割法線を先に調べる。

- [starwakelabs-sketch/game-model-detail · 11](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/review.md)

## wet-road

**雨上がりの路面で水の分布を検査する**

Cues · 雨上がりの路面 雨上がりの石 雨後の路面 濡れた路面 濡れた石 水たまり 路面がテカ wet-road wet-pavement puddles

**Use** 路面全体が均一に光る場合。

**Build** surface の色、粗さ、法線を個別に表示する。高さと排水経路から濡れのマスクを作り、乾いた頂部、湿った斜面、水面で粗さと微細法線を分ける。

**Check** マスクを路面断面と照合し、順光と逆光で同じ経路を歩く。水際の反射が地形からずれないか見る。

**Repair** 石の金属度、データ用テクスチャの色空間、法線の向きを確認する。光源を変えても残る影は地色から分離する。

- [starwakelabs-sketch/game-model-detail · 12](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/review.md)

## lod-transition

**遠景の出現と細部の切り替わりを切り分ける**

Cues · LOD ポップイン 遠景が突然 遠景の建物 建物が突然 建物が急に 急に出現 pop-in popping-buildings

**Use** 接近時や振り向きで表示が跳ぶ場合。

**Build** 対象 ID とカメラ経路を固定する。建物全体なら読み込みと可視判定、輪郭なら各 LOD の投影、表面だけならミップと影を別々に記録する。

**Check** 実機で往復と急旋回を再現し、初回とキャッシュ後で発生位置、最大フレーム時間、メモリ使用量を分ける。

**Repair** 全体の消失は境界ボックスと代理形状の範囲を、輪郭のずれは原点と縮尺を照合する。録画だけなら原因は未確定とする。

- [starwakelabs-sketch/game-model-detail · 13](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/review.md)

## game-model-detail

**ゲーム背景と小道具の変更を同じ条件で比較する**

Cues · ゲームモデル ゲーム背景の細部 モデルの細部 モデリングの細部 同一視点 同じカメラで比較 同一カメラで比較 モデルの比較 mesh-comparison game-props 游戏建模

**Use** 画像診断、作業指示、編集のどれを求められたか確認する。共通手順は astrally_guide(name="game-model-detail") を参照。

**Build** 画像だけなら観察と仮説に分ける。編集時は事前調査を済ませ、同じ world の複製で対象 ID の形状だけを入れ替える。カメラ、画角、光、露出、材質、解像度を固定する。

**Check** 保存版を開き直し、通常視点と斜めの近景を比較する。横移動と接近で遮蔽と接触を追い、実機のフレーム時間と書き出し動画の fps を区別する。

**Repair** 条件が複数変わった比較は版全体の差として記録する。共有元を使う全箇所を再検査し、測れなかった項目は未検証とする。

- [starwakelabs-sketch/game-model-detail · 14](https://github.com/starwakelabs-sketch/game-model-detail/blob/bb7b777a93132b1c386cbc18ee8e62c457323e15/skills/game-model-detail/references/review.md)

## route

**Audit a dense environment along its entire route**

Cues · station signs sign signage flicker flickering shimmer z-fighting platform walkthrough parallax city map Three.js Koenji 駅 看板 ちらつき ちらつく チラつき チラつく 街並み 奥行き 高円寺

**Use** Choose this for repeated architectural details, wayfinding, map-based layouts or a walkthrough with surfaces that flicker.

**Build** Trace approach, crossing, turn, departure and landing through near, middle and distant landmarks. Give each readable face an intended approach direction. Inspect instance transforms, front faces and UVs in flat light before restoring materials.

**Check** Travel the actual path and a diagnostic return. Log the first faulty frame, object ID and distance. Look for reversed lettering, doubled panels, popping edges and drift between street and landmark coordinates. Also inspect the adjacent cuts.

**Repair** Distinguish a mirrored transform from a reversed UV by checking the back and the determinant of the parent chain. For shimmer, isolate duplicates, then test near and far clip precision. Fix the shared asset or placement rule and replay all uses at delivery size.

- [@norio](https://x.com/norio/status/2131707015533871262) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/norio-871262.md) — The Three.js platform recipe records a misoriented sign and depth flicker in the author's own result.
- [@foxnet2000](https://x.com/foxnet2000/status/2132075399136088569) — Describes a Three.js district based on a map with individually modeled landmarks.
- [@talkaboutdesign](https://x.com/talkaboutdesign/status/2131915898340421743) — Names OpenStreetMap and OpenFreeMap as inputs to an explorable route.

## painting

**Translate a painted composition into depth**

Cues · painting painted ink scroll illustration landscape world parallax panorama shanshui 水墨 山水 絵巻 絵画 遠景

**Use** Choose this when the style depends on graphic shapes and depth changes over a move. Identify which silhouettes must turn, occlude, cast shadows or reveal a reverse side.

**Build** Record the intended image-space overlaps and color steps at the reference view. Place landmarks by distance. Build true volume wherever the camera reveals side contours or contact. Reserve illustrated planes for deliberately flat, distant elements within a verified viewing cone.

**Check** Compare the original composition and a sideways move at the widest travel. Track two overlaps, the horizon and one ground contact. Inspect newly visible edges in the full playback.

**Repair** If planes swivel or separate, replace the exposed part with shaped geometry. Restore brushwork in surface color while keeping illumination editable. Preserve the approved move.

- [@Khazix0918](https://x.com/Khazix0918/status/2131535183144996911) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/khazix0918-996911.md) — The scroll-inspired world establishes an artistic goal. Its construction is unspecified.
- [@DerekNee](https://x.com/DerekNee/status/2131346725185175783) — This early-access post links a painted landscape project. The layout and view-dependent planes are described in its documentation.
- [OpenShanshui layout](https://github.com/flowith-ai/OpenShanshui/tree/a468ff02c67ef5e705d9072b2dd2dfb31346e6f4) — The project describes shared spatial and camera data and the limits of its painted planes.

## light

**Prove the lighting effect independently**

Cues · lighting bounce relight shadows shader reflections GI illumination WebGL Afterlight OKLCH true-black 光源 反射 間接光 照明 ライティング 影色 色管理 純黒

**Use** Choose this when indirect light or surface response is the point of the scene. Choose a patch in shadow, a colored neighbor and a neutral control within the approved set.

**Build** Lock the camera, exposure, seed and material. Save direct light alone, then add indirect diffuse, specular and grading separately. Compare the same region with the colored neighbor visible to light and with a neutral material in its place. In Astrally use `astrally docs color-quality` to compare OKLCH light and shadow swatches. Keep light transport scene-linear.

**Check** Move the key or block the light path. Check that color transfer follows the geometry, dark contacts stay attached and highlights move with view. Measure interactive frame time separately from the image comparison.

**Repair** If the patch stays bright, isolate ambient terms, stale probes and baked pigment. If only the final image changes, inspect tone mapping and bloom. Recheck with the original key and a rear light.

- [@Dimillian](https://x.com/Dimillian/status/2131676819099361417) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/dimillian-361417.md) — The author describes starting with an isolated global illumination implementation before expanding the browser scene.
- [@petergostev](https://x.com/petergostev/status/2131720868820656458) — The author reports rendering site images offline in C++. A page displaying them does not demonstrate real-time lighting.

## volume

**Diagnose a moving cloud or fog bank**

Cues · volumetric volumetrics clouds cloud fog mist raymarch scattering atmosphere WebGL GLSL 雲 霧 散乱 ボリューム

**Use** Choose this when a volume loses shape under backlight, flickers during motion or leaves a ghost after a cut.

**Build** Freeze wind, time and seed. Inspect the coarse field, a density slice, light transmittance, direct scattering and the final composite in order. Hold the density field while rotating light. Restore motion and temporal filtering separately.

**Check** Use a thin backlit edge as a stress case. Compare a clean seek with the same time reached through playback. Track silhouette, shafts and disocclusion over the whole move.

**Repair** If the slice is stable but the rim disappears, test smaller integration steps before increasing density. A warped density field is unsafe as a distance bound. Invalidate history on cuts and recompute the affected light cache after edits.

- [@OdinLovis](https://x.com/OdinLovis/status/2131825651758125216) — Connects a cloud experiment to a public renderer.
- [Cloud Lab renderer](https://github.com/lovisdotio/cloud-lab/blob/main/engine/README.md) — The renderer documents separate inspection passes, explicit time and history handling.

## edit

**Direct a short film through revisions**

Cues · film cinematic teaser launch trailer video vertical story edit directing storyboard feedback pacing 短編 映画 演出 編集 縦動画 絵コンテ

**Use** Choose this for a launch, teaser or short where successive revisions could obscure the point. Identify what the viewer should understand by the last beat and the detail that proves it.

**Build** Once the required art is approved, give each beat a frame interval, a visible change, a sound cue and a link to the next beat. Separate recurring moves from shot-specific parameters. Keep the chosen take intact while testing a different rhythm or crop.

**Check** Play the complete inexpensive cut with sound at target cadence when the production gates permit it. Then inspect a muted pass for lost causality. Record the first ambiguous time, what the viewer sees and what must survive.

**Repair** If a reveal reads late, adjust staging, shot duration or sound lead one at a time. Compare the alternate at the same edit points. Update the editable source and replay through the next cut.

- [@OpenAI](https://x.com/OpenAI/status/2131466959531442389) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/gpt-6-3-astra-launch-film.md) — The launch post attributes the result to the model. Human input and production steps are unspecified.
- [@MatthewBerman](https://x.com/MatthewBerman/status/2131483662709592168) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/most-ai-slop-video-6-3.md) — A deliberately open-ended vertical brief. It offers no renderer evidence.
- [Dominik Kundel](https://x.com/dkundel/status/2131522632688291959) — The resource index describes a concept brief, a reusable motion library and feedback kept in one thread.
- [@Opi](https://x.com/Opi/status/2131805509443580335) — Reports coded previsualization, editing and upscaling with music produced separately.

## clock

**Render a reproducible sequence in code**

Cues · C++ Metal WebGL2 deterministic seed render sequence loop film export frame frames ffmpeg Lanternfall 動画 ループ 連番 カット 書き出し

**Use** Choose this for offline frames, a reproducible interactive tour or a sequence assembled from separate modules. Distinguish a live simulation from a frame-addressable render.

**Build** Define the rational frame rate p/q, half-open shot ranges [start, end), coordinate units, seed and cue IDs once. Frame i samples time i·q/p. Map audio boundaries to round(i·q·sampleRate/p). Wait for resources. For stateful motion, restore a checkpoint and replay fixed steps.

**Check** Render a boundary in order, then seek back from a later time. Compare poses, seeds and the clean image. Check frame count, first and last cues, decoded duration and the loop seam. Keep renderer timing separate from playback cadence.

**Repair** If seeking differs, isolate unseeded draws, wall time, simulation state or temporal history. If audio drifts, compute each boundary from the absolute index. For a loop render [0, N) and compare frame N with zero diagnostically.

- [@studio_yebisu](https://x.com/studio_yebisu/status/2131579293029597259) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/studio-yebisu-597259.md) — Reports a C++ film with 19 shots and no filmed plates. The renderer internals were not given.
- [@lemomo_ai](https://x.com/lemomo_ai/status/2131642526520238343) — Reports a Blender film with a custom C++ and Metal renderer and several revisions.
- [@RezAIT00](https://x.com/RezAIT00/status/2131537596882825381) — The post links a production brief with a shared timebase.
- [Lanternfall specification](https://github.com/RezAIT00/agent-demos/blob/c85157cae873a47ed1a49f9131f2d7d39fafdf2f/prompts/lanternfall/CONTRACT.md) — This published specification defines repeatable frame sampling and audio cues. Its targets remain unverified.

## transfer

**Move an editable asset between runtimes**

Cues · pipeline handoff interchange import export Blender Three.js WebGPU Unreal rig rigging skeleton cape GLB glTF 移植 連携 アセット 骨格 リグ

**Use** Choose this when a model, rig or world moves between authoring and playback tools. List which program owns geometry, deformation, lighting, sound and camera state.

**Build** Carry one representative asset through the entire path first. Save its source ID, units, axis convention, pivot, material channels, bind transforms and animation range. Capture the same pose and camera in each runtime, then restore secondary motion.

**Check** Compare projected landmarks and joint extremes, the underside, normal direction and contacts at a turn and stop. Test the actual delivered build after reload. Record substitutions for unsupported materials or motion.

**Repair** If rigid parts drift together, check unit conversion and parent transforms. If only flexible parts drift, inspect inverse bind matrices, weight normalization and cache sampling. Correct the exporter or shared asset and retest dependent instances.

- [@xikhar](https://x.com/xikhar/status/2131710174582960467) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/xikhar-960467.md) — Unreal, fal and Blender are named. Their respective jobs are unknown.
- [@TokenGremlin](https://x.com/TokenGremlin/status/2131539183445446770) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/tokengremlin-446770.md) — Reports procedural assets, a rig and cape, Blender and Three.js. The transfer format is unspecified.
- [@davis7](https://x.com/davis7/status/2131482130106773628) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/sci-fi-worlds-thread-6-3.md) — Reports custom assets and distributed renders during early access. The film and game are separate deliverables.

## play

**Prove the playable loop before adding content**

Cues · games game physics racing driving exploration underwater controls fixed-step gameplay Three.js WebGPU Aftershock Slopwater ゲーム 操作 レース 探索 物理

**Use** Choose this for an original interactive world. State the input, immediate response, consequence, recovery and reason to try again. Keep the fundamental action readable when the scenery changes.

**Build** Implement one complete route or interaction. Advance simulation on fixed steps, interpolate for display and drive sound from the same state. Record an input trace. Add environment variation or a guided tour only after testing control and reset.

**Check** Replay the trace at two display rates. Check checkpoints, collisions, pause and resume, focus loss, restart and return from the tour. Try a wrong turn, a fast contact and a second session. Inspect camera obstruction and dropped frames.

**Repair** If outcomes depend on refresh rate, inspect input sampling and integration. If the world reads poorly, recover landmarks, audio direction or clear space around the player. Repeat the original route after restyling.

- [@TokenGremlin](https://x.com/TokenGremlin/status/2132062028676112460) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/tokengremlin-112460.md) — Reports a driving prototype followed by a world redesign, with independent physics timing and synthesized audio.
- [@skirano](https://x.com/skirano/status/2131468244158726622) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/linea-gt-racing-game.md) — Early-access account of multiple race modes. The engine and test method are unspecified.
- [@theo](https://x.com/theo/status/2131472985521607127) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/slopwater-underwater-game.md) — Early-access exploration example. The post identifies the browser, without an engine.
- [@mattshumer_](https://x.com/mattshumer_/status/2131474253505573013) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/aftershock-destruction-game.md) — The interactive result illustrates a visible consequence. The collection notes the author’s investment in the host.
- [@akakuma0219](https://x.com/akakuma0219/status/2131561938668945746) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/akakuma0219-945746.md) — Reports browser gameplay built with Three.js alone.

## package

**Verify a self-contained build against its budget**

Cues · offline portable size single-file standalone bundle HTML kilobytes KiB ARM budget Metal Sunwind 容量 単一 オフライン

**Use** Choose this when delivery specifies one file, no outside assets, a byte ceiling or a target device. These are separate claims. Clarify whether the limit applies to source, archive, executable or the whole runnable payload.

**Build** Keep editable sources. Inventory code, shaders, fonts, textures, audio and runtime dependencies. Measure the actual artifact after packing. Prefer shared geometry and seeded variation for repeated details. Record which libraries the host supplies.

**Check** Cold-start in a clean profile with networking disabled and an empty cache. Exercise late-loading paths and audio after input. Count the bytes including embedded data and report dependencies, load time and frame pacing on the intended target.

**Repair** If startup fails, trace the first missing import, worker, font or texture. If oversized, reduce the largest contributor and check close-ups and transitions at equal resolution. A warm cache can hide missing files.

- [@TokenGremlin](https://x.com/TokenGremlin/status/2131553197080576035) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/tokengremlin-576035.md) — Reports a landscape in one HTML file without external assets. No engine is specified.
- [@0x00B1](https://x.com/0x00B1/status/2131492760255369600) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/arm-assembly-64k-demo.md) — Reports an ARM assembly size challenge on Apple silicon. The author lists an OpenAI affiliation. Build details are missing.
- [@ivanfioravanti](https://x.com/ivanfioravanti/status/2131621317094875325) — Reports a Swift and Metal demo with a combined executable and shader size.
- [@Jackson77li](https://x.com/Jackson77li/status/2131969865795674217) — Describes an offline web scene and a separate frame export.

## contact

**Make a physical cause visible**

Cues · contact fall push slide glass rigid body physics collision prop grasp paw 接触 落下 重心 小道具

**Use** Choose this when a small contact must explain a larger movement. Identify the driver, the supported object, support edge and downstream response.

**Build** Record approach, first contact, force transfer, release, support loss, impact and settle in one coordinate system. Inspect the collider and render mesh together. Preserve velocity when changing control from animation to simulation.

**Check** Step through contact from the shot and a side view. Check for a gap before motion, penetration, sliding, an implausible pivot and an early impact cue. Replay at speed for weight and follow-through.

**Repair** An early response suggests an oversized proxy or pre-keyed motion. A jump on release suggests lost velocity or a pivot change. Correct the shared setup, rebuild dependent caches and inspect all contacts.

- [@gabrielchua](https://x.com/gabrielchua/status/2131479019971555620) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/cat-glass-test-6-3.md) — The post describes a short contact-and-fall test. The author lists an OpenAI affiliation. No solver or rig is specified.
- [@0xDeliriumm](https://x.com/0xDeliriumm/status/2131901826706424164) — Reports tracked finger motion transferred into a simulated hand. The reported accuracy has not been reproduced.

## illusion

**Make a shape readable only through motion**

Cues · dash noise motion-only temporal perception optical pattern 錯視 残像 動き

**Use** Choose this when a figure should emerge during playback and disappear on pause. Treat the recipe's proposed construction as a hypothesis.

**Build** Match mark density, size, orientation and color distributions across the field. Change temporal correlation inside the intended figure while keeping each frame statistically similar. Seed the pattern so a single change can be compared.

**Check** Inspect shuffled stills at several times for leaked contours. Then play the ordered frames at delivery cadence. Compare the lossless sequence and decoded result for compression smears or unintended edges.

**Repair** If a still reveals the figure, equalize sampling near its boundary. If motion loses it, tune track lifetime and relative velocity independently. If encoding introduces a halo, inspect the encoded blocks before changing the art.

- [@Elizaveta_ai](https://x.com/Elizaveta_ai/status/2131841074440118479) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/elizaveta-ai-118479.md) — A post shared by this account describes a pause-dependent illusion. Creator and construction are unknown.

## music

**Create a local instrumental or song with Mirli (Soundbox)**

Cues · Mirli Soundbox ACE-Step BGM compose songwriting instrumental lyrics music-generation music-creation 作曲 楽曲制作 音楽生成 劇伴 歌詞

**Use** Audition original music before locking the movie master. Keep approved recordings and existing projects intact.

**Build** Read astrally_guide(name="music"). Set the prompt, optional lyrics, seed and full edit clock in cue.json. Run `astrally music plan cue.json` offline. Check `astrally music status` for an installed local model, then run `astrally music render cue.json -o music/take-01` in a fresh directory.

**Check** Compare source.wav with music.wav. Listen for abrupt cuts, check the sample count against the edit, and review dialogue balance and beat timing before selecting a take.

**Repair** Give a short take more time with extra_seconds or revise the ending and fades. Compare in a new directory and keep the chosen mix separate from alternative takes.

- [Mirli render API](https://github.com/mirli-ai/soundbox/blob/v0.10.0/docs/API-GENERATE.md) — Mirli generates the source WAV. Astrally prepares the edit copy.

## sync

**Drive sound and movement from a shared event list**

Cues · audio sample samples music instrument guitar piano performance waveform rhythm Foley soundtrack 音楽 音声 演奏 同期 効果音

**Use** Choose this for an instrument, synchronized gesture, or edit built from original or authorized audio. Distinguish audible onsets from inferred physical actions.

**Build** Mark event ID, source sample range, onset, articulation, intensity and confidence. Use the audio clock for playback. Derive the visible preparation, contact and release from the same events. Keep dry sound, effects and mix separately auditionable.

**Check** Isolate a fast pair of attacks, a sustained change and a rest. Compare contact frames against the waveform at the start and end, then listen to the whole decoded cut. Check seeking and looping for duplicated attacks or clicks.

**Repair** A constant offset suggests latency or encoder delay. Growing drift suggests a rate mismatch. Repair the clock mapping before moving individual events. Where gestures are ambiguous, document the interpretation.

- [@_mnat_](https://x.com/_mnat_/status/2131961432640258138) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/mnat-258138.md) — The author describes approximating a playing gesture and timbre for a browser instrument. The synthesis algorithm is unknown.
- [@_mnat_](https://x.com/_mnat_/status/2131543256177750305) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/mnat-750305.md) — The post describes a sample-based edit. It does not establish a particular sampling pipeline or reuse rights.
- [Michael Wall](https://x.com/sound4movement/status/2131466762399162531) — The resource index links a musician's account of working from recordings.

## control

**Make an animated UI control reliable**

Cues · UI toggle switch theme interaction component microinteraction accessibility web keyboard glass ダークモード 切替 操作部品 スイッチ

**Use** Choose this when a transition represents real application state. Specify the semantic value, focus, accessible name and final appearance at each endpoint.

**Build** Use one state owner. Map progress to the changing silhouette, lighting and background. Start an interrupted transition from its current value. Give reduced-motion users clear endpoint feedback without relying on movement.

**Check** Toggle by keyboard and pointer, interrupt at mid-transition, reload if persistence is required and check focus, contrast, hit target and announced value in both states.

**Repair** If the screen and state disagree, remove independent timers and stale completion callbacks. If glare obscures the value, separate the highlight from the state indication and test both backgrounds.

- [@matteodotsui](https://x.com/matteodotsui/status/2131776178218561556) · [recipe](https://github.com/flowith-ai/awesome-gpt-6.3-astra/blob/52562efa62984ae97dfba7bb0278827cbffe75e1/skills/gpt-6-3-astra-cases/recipes/matteodotsui-561556.md) — A glass theme switch illustrates a transition between two states. Implementation and framework are unknown.

## explain

**Tie an explanation to its source and narration**

Cues · explainer visualization visualisation chart data dataviz diagram narration captions education patent labels typography 解説 図解 可視化 字幕 ナレーション

**Use** Choose this when a viewer must be able to connect a number, label or physical explanation to a source. Choose one testable claim per beat.

**Build** Map each claim to a figure, row, unit or observation. Derive plotted positions and labels from the same values. Time the reveal to the spoken phrase or reading interval. Project text bounds in the requested aspect ratios and reserve caption space.

**Check** Recalculate representative values and endpoints. Inspect labels at entry, maximum overlap, camera turns and exit at delivery size. Listen for statements made before the corresponding evidence appears. Identify any decorative transformation.

**Repair** Correct data or unit errors at the source. For collisions, reorder reveals or rearrange anchors per aspect. Recheck the complete sequence with captions instead of shrinking all type.

- [@cshapiro](https://x.com/cshapiro/status/2131853995526504647) — Reports a patent document as input to an explainer.
- [@okbinnie](https://x.com/okbinnie/status/2131504412111818797) — Describes visualizing intermediate computations of a locally trained model.
- [@AveryRunsAI](https://x.com/AveryRunsAI/status/2132042866725695689) — Links a code-driven explainer project.
- [Explainer Video guide](https://github.com/doorlessai/explainer-video/blob/785e6162f8dc9aaac1385fb7ce8cfcea9e7e36ee/skills/explainer-video/SKILL.md) — The implementation guide describes timing from narration and checking registered text in different aspect ratios.

## compare

**Compare two implementations against the same brief**

Cues · comparison A/B benchmark compare alternatives style reference evaluation parity matched 検証 比較 見比べ

**Use** Choose this when comparing two renderers, looks or implementations. Decide which question the comparison can answer. A shared prompt tests interpretation. A renderer comparison also requires matched inputs.

**Build** Freeze a source revision, assets, crop, lighting, time samples, exposure, hardware and quality budget wherever applicable. Record exceptions. Select ordinary and difficult examples before seeing the outputs. Keep editable versions and results separate.

**Check** Review matched outputs without identifying labels when appropriate. Compare target fidelity, local regressions, motion and cost separately. Check whether a difference survives disabling post effects and whether it persists on a held-out view.

**Repair** If an input differs, rerun with matched inputs or narrow the claim. When candidates fail different protected requirements, keep both findings open. Preserve the sources and record exactly what changed.

- [@manxlab](https://x.com/manxlab/status/2131690517624971515) — Reports giving two systems the same Three.js task. That alone cannot isolate a renderer.
- [RezAIT00](https://github.com/RezAIT00/agent-demos) — The resource index describes published prompts and saved generations for comparison.
- [Peter Gostev](https://github.com/petergpt/cpp-3d-styles) — The resource index points to a C++ style collection. An example can suggest a look without dictating the content.

## iterate

**Resume a multi-stage build without losing prior decisions**

Cues · iteration revision automation agents persistent resume handoff feedback repair audit 改善 差し戻し 引き継ぎ 再開

**Use** Choose this when a long job crosses tools or attempts. Identify the current artifact, the requested outcome, a protected result and one unresolved failure.

**Build** Keep a compact record of input versions, selected take, reproducible failing case, attempted change, actual result and next dependency. Give each stage a named output and verification step. Separate construction from refinement so later changes can be attributed.

**Check** Reopen the saved artifact in a fresh process. Reproduce the previous check, test a second case and identify every dependent output that must be rebuilt. Verify the actual files and current evidence before resuming.

**Repair** If successive attempts leave the symptom unchanged, test whether the edited layer drives the output. Check stale caches and coordinate conversions. Change the method if needed, retain prior takes and report any genuine blocker.

- [@LumenGameDev](https://x.com/LumenGameDev/status/2131753865142022325) — Describes exploring different construction methods against a target diorama.
- [@reach_vb](https://x.com/reach_vb/status/2131819093120471546) — Reports shot alignment with OpenCV and refinement by cut.
- [@tripoai](https://x.com/tripoai/status/2131692613615132984) — Describes checking a layout before transferring selected elements to other tools.
- [Dominik Kundel](https://x.com/dkundel/status/2131537806073684464) — The resource index links a long-run prompt scoped to a single rendering target.
