---
name: astra-workflows
description: Adapt examples from Awesome GPT-6.3 Astra or similar creative demos into original, testable workflows. Use for case research, choosing production methods, and diagnosing matching problems such as flickering walkthroughs, drifting frame exports or broken offline demos. Skip generic model questions and unrelated code work.
---

# Astra workflows

Choose a method by the hardest observable requirement in the brief. A similar subject or a popular post is a weak reason to copy a toolchain. Keep the requested medium, style, runtime and deliverable.

1. **Select.** Use the [cards](references/workflows.md) below. Start with the dominant problem. Add a second card when it addresses a distinct risk. If none fits, use the [source guide](references/sources.md) to research a closer case or say what is unknown.
2. **Translate.** Identify what the poster reported, what any linked implementation documents, and what you propose. Credit the source when presenting a case. Treat examples as references. Design original content from the user's brief and authorized inputs.
3. **Apply.** For a planning request, give a usable method, its first falsifiable check and a repair. For a build, carry that through the requested artifact. Protect a named detail and test the likely failure on the saved revision. Use the [worked examples](references/application.md) for combined tasks or weak evidence.
4. **Verify.** Record the exact input, revision, tested interval or interaction, outcome and unresolved observations. A proposal stays untested until exercised. Treat timing, cost and prompt-count claims as anecdotal.

| Need | Cards |
| --- | --- |
| Street and building details | [street-profile](references/workflows.md#street-profile), [window-reveal](references/workflows.md#window-reveal), [roof-edge](references/workflows.md#roof-edge), [arch-passage](references/workflows.md#arch-passage), [stone-road](references/workflows.md#stone-road) |
| Prop construction and contact | [basket-weave](references/workflows.md#basket-weave), [cart-contact](references/workflows.md#cart-contact), [barrel-rope](references/workflows.md#barrel-rope), [awning-tension](references/workflows.md#awning-tension), [fruit-stack](references/workflows.md#fruit-stack) |
| Edges, wet surfaces, LOD and matched model review | [edge-finish](references/workflows.md#edge-finish), [wet-road](references/workflows.md#wet-road), [lod-transition](references/workflows.md#lod-transition), [game-model-detail](references/workflows.md#game-model-detail) |
| 個人ゲーム開発の課題別OSS | [game-oss](references/workflows.md#game-oss) |
| 制作手順と外部ツール候補の検索 | [field-guide](references/workflows.md#field-guide) |
| 輪郭補正 · compare red and blue outlines | [contour](references/workflows.md#contour) |
| Codex visual iteration on saved Blender shots | [blender-loop](references/workflows.md#blender-loop) |
| Turn 8 views into a textured 360° GLB via `astrally_img2threejs` | [hybrid-turntable](references/workflows.md#hybrid-turntable) |
| JAPANIMATION character design and repair | [settei](references/workflows.md#settei) |
| Recreate a walk or run in 3D and time the drawings | [gait](references/workflows.md#gait) |
| Convert a polygon hair shell to a groom or hair cards | [anyhair](references/workflows.md#anyhair) |
| Joint deformation and moving contacts | [conceptual-smooth-rigging](references/workflows.md#conceptual-smooth-rigging) |
| Text-driven motion on an approved skeleton | [unimate](references/workflows.md#unimate) |
| Secondary motion reference for an approved adult anime CG character | [tawawa](references/workflows.md#tawawa) |
| Realistic backgrounds with autonomous activity | [unreal-background](references/workflows.md#unreal-background) |
| Place, perspective and history | [archive](references/workflows.md#archive), [phases](references/workflows.md#phases), [route](references/workflows.md#route), [painting](references/workflows.md#painting) |
| Lighting and perception | [light](references/workflows.md#light), [volume](references/workflows.md#volume), [illusion](references/workflows.md#illusion) |
| Compose a score or song | [music](references/workflows.md#music) |
| Candid footage and artificial-looking performances | [candid](references/workflows.md#candid) |
| Direction and timing | [edit](references/workflows.md#edit), [clock](references/workflows.md#clock), [sync](references/workflows.md#sync), [contact](references/workflows.md#contact) |
| Interactive delivery | [transfer](references/workflows.md#transfer), [play](references/workflows.md#play), [package](references/workflows.md#package), [control](references/workflows.md#control) |
| Explanations and evaluation | [explain](references/workflows.md#explain), [compare](references/workflows.md#compare), [iterate](references/workflows.md#iterate) |

When [Astrally MCP](references/mcp.md) is connected, use `astrally_plan` with the brief for up to two methods. Set `full=true` for sources. Read `astrally://agent/context` once at production start unless already supplied. If the client lacks resources, follow `astrally_context` pages to the end. Search `astrally_guide` with `query` for refreshers. Batch project files in `astrally_check`, shot IDs in `astrally_shot` and sample times in `astrally_world_query`. Use `astrally_fit` for all-view diagnostics. Keep review and approval separate.

In an Astrally checkout prefer `.venv/bin/astrally` so that a separate installed release cannot shadow the project. Use `astrally docs astra --search "駅の看板がちらつく"` or `astrally docs astra --plan route clock`. Put `--json` before `docs` for structured output. The linked Markdown also works without the CLI.

For actual Astrally production, follow `astrally-cg-production` and the applicable specialists. Start with the cast and artwork inventory. For character design and turnarounds apply the [Character Art Quality Gate](../astrally-image-board/SKILL.md#character-art-quality-gate) before generating views. Preserve the Blender setup choice, source pins, whole-model inspection, motion checks and independent review. A case never substitutes for approved art, an original video, or a review. Keep working notes out of blind review.
