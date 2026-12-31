# Karada Pose

[Karada Pose](https://github.com/hanageruge/karada-pose) is a standalone
browser tool for posing a 3D human figure. It includes a library of 1,972
named poses, two figures, and a reusable Three.js motion model. It is useful
for exploring body language and making pose references alongside Astrally's
body master workflow.

## Run it

The complete upstream app, data, model, tests, documentation and license are
bundled in `tools/karada-pose` from upstream revision
`abc695564dad67a94e491f3024df3c494ce0b5eb`. From an Astrally checkout with
Node.js 22.15 or later, run:

```sh
astrally karada-pose
```

Open `http://localhost:8080` in a browser. Press Ctrl-C in the terminal to
stop the local server. There is no build step or additional package install.
You can also run the bundled app directly with `npm --prefix
tools/karada-pose start`.

## Use poses in Astrally

Treat Karada Pose as a pose exploration and reference tool. Its models and
pose data are not an Astrally rig or a production fit. Recreate or retarget a
chosen pose on the approved, editable Astrally character, then inspect the
result from the required views and review contacts, silhouette, deformation,
hair and clothing on that character. Keep the pose reference with the
character or shot notes so the choice can be reproduced.

Karada Pose notes that props are not drawn, poses and shapes are estimates,
the shoulder is still being developed, and some hand contacts can overlap.
Resolve those issues on the actual character before using a pose in a shot.

## License

The repository states that its original code and poses are released under
CC0 1.0. Bundled Three.js and OrbitControls files retain their MIT license
notices. Review the repository's current [license and asset sources](https://github.com/hanageruge/karada-pose#licence)
before copying files into a distributed bundle.
