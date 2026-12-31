# Karada Pose

Pose a 3D figure in the browser, then save a picture, a stick figure or the pose itself.
**Free for any use, also commercial. No credit needed.** ([日本語](README.ja.md))

**[Try it in your browser](https://hanageruge.github.io/karada-pose/)** on your phone or computer. No installation needed.

Made by [@hanageruge](https://x.com/hanageruge), who also makes [JINTAI 3D](https://jintai3d.com/en/), human anatomy in 3D in your browser.

![The pose shelf and the figure](docs/screen.png)

## Run it locally

With [Node.js](https://nodejs.org) 22.15 or later, run this command from the project folder. No build step or additional packages are needed.

```
npm start
```

Then open http://localhost:8080. You can also serve this folder with any static web server.

## What is in here

- **1,972 poses** with English and Japanese names: daily life, sports, dance, gestures, exercise
- **Two bodies**, a woman and a man, each with a skeleton
- **A motion model**: joints with a normal range, a shoulder blade and a spine that move along, feet that stay on the floor, bones and limbs that do not enter each other
- **A small screen** for desktop and phone, in English and Japanese

Build your own screen if you like. The model does not need ours.

## Use the model in your own page

```js
import { Figure } from './model/figure.js'        // needs three.js under the name "three", see index.html

const read = name => fetch('data/' + name).then(r => r.json())
const figure = await Figure.load('woman', read)   // or 'man'
scene.add(figure.mesh)

const { poses } = await read('poses.json')
figure.setPose(poses.find(p => p.en.startsWith('Baseball')))
figure.controls('elbowL')[0].set(90)              // degrees
figure.drag('handR', new Vector3(-.3, 1.4, .3))   // metres; +Y up, +Z in front, +X on the person's left
figure.update()                                   // before drawing
```

**[How the movement works](docs/how-it-works.md)** explains the order of the calculation, and which values are measured and which are estimated.

| Path | Content |
|---|---|
| `model/` | The motion model. `figure.js` is the way in |
| `data/poses.json` | The poses: names, category, joint rotations |
| `data/body-*.json`, `data/bones-*.json`, `data/rig.json` | Bodies, skeletons, joints |
| `data/sources.json` | Where every body, bone and pose comes from |
| `index.html`, `ui.js`, `words.js`, `style.css` | The small screen |
| `test/` | `npm test` |

A saved pose (`pose-frame/1`) holds one quaternion for each joint, relative to its parent. All of them at identity is a person standing with hanging arms.

## Good to know

- Poses and shapes are estimates for drawing and design. They are not medical measurements.
- Rackets, chairs, partners and other props are not drawn. The shelf says so where one belongs to the pose.
- The shoulder is still being worked on. Skin can look creased with the arms fully raised or pulled across the chest.
- Where two hands hold one tool, or a hand rests on the body, fingers can overlap a little.

## Why is Karada Pose free?

Karada Pose exists because other people shared their 3D models for anyone to use.

We want to pass that freedom on.

When you drag a wrist, the elbow and shoulder move with it. You can reuse the code that calculates that movement, along with the poses we created.

**Use it freely. Make it your own.**

## Licence

The skeleton in Karada Pose is “Skeleton - Realistic” by Paul Kotelevets of Blender Studio. It comes from [Human Base Meshes](https://www.blender.org/download/demo-files/) and was released under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).

Under CC0, rights holders waive their copyright and related rights as far as the law allows. You can use and modify this skeleton, including for commercial projects, without giving credit.

- We released our original code and poses under [CC0 1.0](LICENSE). The MakeHuman bodies and poses from other collections are also CC0. See the [list of assets and sources](data/sources.json).
- The bundled [Three.js](https://threejs.org) and OrbitControls files use the MIT licence. Keep the [copyright and permission notices](vendor/three-LICENSE.txt) when redistributing these files. You do not need to display them on your exported images.
- [JINTAI 3D](https://jintai3d.com/en/) uses a different skeleton that requires attribution.

## About the maker

I make tools that show how the body moves.

- **[JINTAI 3D](https://jintai3d.com/)**: peel off the muscles, look at the bones and nerves behind them, and see how they work. Free, in the browser, no sign-up.
- **Me on X**: [@hanageruge](https://x.com/hanageruge) (development notes, in Japanese)
- **JINTAI 3D**: [X](https://x.com/jintai3d) · [Instagram](https://www.instagram.com/jintai3d/) · [YouTube](https://www.youtube.com/@jintai3d) · [TikTok](https://www.tiktok.com/@jintai3d) · [Threads](https://www.threads.com/@jintai3d)

You never have to credit Karada Pose. If you make something with it, I would love to see it: post it with **#KaradaPose**. A star on this repository helps others find it.
