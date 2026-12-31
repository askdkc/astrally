# Karada Pose

[Karada Pose](https://github.com/hanageruge/karada-pose) is a standalone
browser tool for posing a 3D human figure. It includes a library of 1,972
named poses, two figures, and a reusable Three.js motion model. It is useful
for exploring body language and making pose references alongside Astrally's
body master workflow.

## Run it

Open the [hosted app](https://hanageruge.github.io/karada-pose/) in a browser,
or clone the repository and run it locally with Node.js 22.15 or later:

```sh
git clone https://github.com/hanageruge/karada-pose.git
cd karada-pose
npm start
```

Then open `http://localhost:8080`. The project documents no build step or
additional package installation.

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
