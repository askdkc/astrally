"""Ship the production guides from their canonical locations in both distributions."""

from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py

# Limit the bundle to public guides and their assets. Keep the relative paths
# between SKILL.md, the prompts and the other production documents intact.
SKILLS = Path("src/astrally/docs/skills.txt").read_text(encoding="utf-8").splitlines()
GUIDES = [
    "3D-CREATION-WORKFLOW",
    "AnimeEyes",
    "AnimeCharacterStudio",
    "AnimeDirector",
    "Anime3DShortcuts",
    "AnyHair",
    "HairReconstruction",
    "FaceEdges",
    "AstrallyCostume",
    "AstrallyProduction",
    "AstrallyStudio",
    "AuthoredShots",
    "ArtDirectionPatterns",
    "BlenderMotionCache",
    "BlenderPortraitGateway",
    "BodyMasters",
    "CameraRequest",
    "CandidFootage",
    "CG-Studio-Production",
    "CharacterComparison",
    "CharacterFidelity",
    "ColorQuality",
    "DirectRendering",
    "DirectorIntentGuard",
    "EventReview",
    "EyeCatalogMetal",
    "FaceAvatar",
    "FaceCreation",
    "FaceExposure",
    "FiberProduction",
    "Finishing",
    "FootageReconstruction",
    "CinematicLandscapes",
    "ImageBoard",
    "Img2ThreeJS",
    "HumanoitHands",
    "GaitReferences",
    "GameModelDetail",
    "GNM",
    "HumanoitCharacterWorkflow",
    "JAPANIMATION-WORKFLOW",
    "KaradaPose",
    "LispectRuntime",
    "LiteCa",
    "Manga",
    "Metal",
    "Motion",
    "MovieWorkflow",
    "MuseMotionRepair",
    "MuseVideo",
    "Music",
    "NativeShot",
    "OriginalCharacter",
    "OutputReview",
    "PhotorealWalkthrough",
    "PartMotion",
    "PortraitInstructions",
    "PortraitLayers",
    "PortraitTextiles",
    "PortraitTurntablePrompt",
    "ProceduralWorld",
    "ProductionGates",
    "PropSync",
    "ReferenceVideo",
    "Sakuga",
    "SakugaFields",
    "SakugaQuality",
    "SakugaV3",
    "SakugaV4",
    "SakugaTools",
    "Sculta",
    "ShotLighting",
    "StandRigCels",
    "SurfaceHairBSDF",
    "SurfaceProduction",
    "Symplect3D",
    "TawawaEngine",
    "ThreadFitContact",
    "ToonCrafter",
    "ConceptualSmoothRigging",
    "CutAlignment",
    "UniMateMotion",
    "UnrealBackground",
    "Upscale",
    "VoicePreview",
    "WorldHarness",
]


def production_files():
    skills = Path(".agents/skills")
    files = [
        Path("AGENTS.md"),
        Path("examples/fab-assets/sources.json"),
        Path("examples/fab-assets/inspection.json"),
        Path("ASTRALLY-AI-USAGE.md"),
        Path("SOUL.md"),
        Path("docs/assets/eyes-v1.png"),
        Path("docs/assets/color-quality/comparison.png"),
        Path("docs/assets/color-quality/materials.png"),
        Path("docs/assets/color-quality/standard.png"),
        Path("docs/assets/color-quality/ref.png"),
        Path("docs/assets/japanimation/character-production-reference-pack.pdf"),
        Path("docs/assets/japanimation/shino-turnaround.webp"),
        Path("docs/assets/japanimation/shino-expression.webp"),
        Path("tools/articulated_hands.py"),
        Path("tools/articulated_hands.json"),
        Path("examples/body-masters/gym-fitness-hands.json"),
        Path("examples/body-masters/hand-world.json"),
        Path("examples/world/part-motion.json"),
        Path("tools/rebuild_face_profiles.py"),
        Path("tools/rebuild_face_jaw.py"),
        Path("tools/_face_jaw_blender.py"),
        Path("tools/benchmark_finish.py"),
        Path("tools/benchmark_finish_counts.py"),
        Path("tools/benchmark_manga.py"),
        Path("tools/benchmark_mirror_court.py"),
        Path("tools/benchmark_production.py"),
        Path("tools/benchmark_orthogonal.py"),
        Path("tools/benchmark_quad_normals.py"),
        Path("tools/verify_quad_metal.py"),
        Path("docs/research/OrthogonalHull.json"),
        Path("docs/research/OrthogonalHull.md"),
        Path("docs/research/QuadNormals.json"),
        Path("docs/research/QuadNormals.md"),
        Path("docs/research/AstrallyMangaMeasurements.md"),
        Path("docs/research/AstrallyMangaPerformance.md"),
        Path("docs/research/MetalPipeline.json"),
        Path("docs/research/MetalPipeline.md"),
        Path("docs/research/MirrorCourtColor.json"),
        Path("docs/research/MirrorCourtColor.md"),
        Path("docs/research/ProductionFootage.json"),
        Path("docs/research/ProductionFootage.md"),
        Path("tools/benchmark_temporal_parts.py"),
        Path("tools/benchmark_threadfit.py"),
        Path("tools/benchmark_edit_schedule.py"),
        Path("examples/skychime-events.json"),
        Path("examples/shorts.parts.json"),
        Path("examples/harbor.music.json"),
        Path("examples/muse-video/timing.json"),
        Path("examples/muse-video/direction.json"),
        Path("examples/muse-video/candid/timing.json"),
        Path("examples/muse-video/candid/direction.json"),
        Path("examples/muse-video/sound.json"),
        Path("tools/benchmark_muse_rgb.py"),
        Path("examples/muse-motion/review.json"),
        Path("examples/muse-motion/make_observations.py"),
        Path("tools/check_finish.py"),
        Path("examples/fiber/parting.json"),
        Path("examples/fiber/study.py"),
        Path("examples/fiber/hair_views.py"),
        Path("examples/fiber/tear.json"),
        Path("examples/fiber/impact.py"),
        Path("examples/rig_repair/README.md"),
        Path("examples/rig_repair/lab.py"),
        Path("examples/rig_repair/bench.py"),
        Path("examples/rig_repair/verify.py"),
        Path("tools/benchmark_fiber_live.py"),
        Path("examples/procedural/sections.json"),
        Path("examples/procedural/sdf-islands.json"),
        Path("examples/procedural/shopfront.json"),
        Path("examples/gait/catalog.json"),
        *(Path("examples/gait") / f"runway-s{i}.mp4" for i in range(1, 6)),
        Path("examples/procedural/cinematic-district.json"),
        *(
            Path("examples/procedural") / folder / name
            for folder in ("", "cinema")
            for name in (
                "cathedral.json",
                "station.json",
                "school.json",
                "japanimation.json",
                "seat.sculta",
                "support.sculta",
            )
        ),
        *(Path("docs") / f"{name}.md" for name in GUIDES),
        skills / "japanimation-workflow/scripts/check_canvas.py",
        skills / "japanimation-workflow/scripts/check_spacing.py",
        skills / "blender-core/LICENSE",
        skills / "blender-core/UPSTREAM.md",
        skills / "blender-character-workflow/LICENSE",
        skills / "blender-character-workflow/UPSTREAM.md",
        skills / "astrally-environment-production/scripts/audit_pair.py",
        skills / "astrally-environment-production/scripts/smoke_test.sh",
        skills / "astrally-threejs/scripts/capture-subject.mjs",
        skills / "astrally-blender-anything/requirements.txt",
    ]
    for ext in ("py", "cpp", "h", "swift", "sh", "json", "html"):
        files.extend(sorted(Path("tools/japanimation").glob(f"*.{ext}")))
    for ext in ("py", "hpp", "mm", "metal", "md"):
        files.extend(sorted(Path("tools/skychime").glob(f"*.{ext}")))
    for name in SKILLS:
        folder = skills / name
        files.append(folder / "SKILL.md")
        if name in {"astrally-blender-anything", "astrally-cinematic-landscapes"}:
            files.extend([folder / "LICENSE", folder / "UPSTREAM.md"])
        if name == "astrally-blender-anything":
            files.extend(sorted(folder.glob("scripts/*.py")))
            files.extend(sorted(folder.glob("scripts/blender/*.py")))
        if name.startswith("blender-"):
            files.extend(sorted(folder.glob("scripts/*.py")))
            files.extend(sorted(folder.glob("assets/addon_template/*.py")))
            files.extend(sorted(folder.glob("assets/addon_template/blender_manifest.toml")))
        for pattern in ("agents/openai.yaml", "references/*.md", "schemas/*.schema.json"):
            files.extend(sorted(folder.glob(pattern)))
    for path in files:
        if not path.is_file() or path.resolve() != Path.cwd() / path:
            raise ValueError(f"Missing or linked production resource: {path}")
        yield str(path)


class ProductionBuild(build_py):
    def get_source_files(self):
        return [*super().get_source_files(), *production_files()]

    def build_package_data(self):
        super().build_package_data()
        root = Path(self.build_lib) / "astrally" / "docs" / "production"
        for source in production_files():
            dest = root / source
            self.mkpath(str(dest.parent))
            self.copy_file(source, str(dest))


setup(cmdclass={"build_py": ProductionBuild})
