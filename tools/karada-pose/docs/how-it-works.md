# How the movement works

[日本語](how-it-works.ja.md)

Karada Pose does not play back recordings or run a physics engine. Each time you change a pose, it works out the whole body again, in this order:

1. **Take the request**: where the hand or foot should go, or the angle on a slider.
2. **Bend the limb**: find the angles of shoulder and elbow, or hip and knee. Bones never change length.
3. **Stay inside the joint's range**: stop where the joint would stop in this position.
4. **Move what moves along**: shoulder blade, collar bone, spine, pelvis and foot follow.
5. **Keep things apart**: when bones, or an arm and the trunk, overlap, part them with as little movement as possible.
6. **Meet the floor and the balance**: standing feet stay where they are.
7. **Put on the skin**: the skin follows the bones, and the shape of the shoulder is corrected.

When two aims disagree, the order is: bone length and joints, no overlap, movement as studied, hand target, look of the skin. That is why a hand sometimes does not reach the point you drag it to.

> **Measured or estimated**
> Where a study gives a number, we use it. Where none does, we chose a value that looks natural. Those are called "estimated" below, and marked `measured`, `guess` or `drawn` in the code.

## 1. What a pose is

A pose has 17 joints. Each holds one rotation (a quaternion) relative to its parent. All of them at zero is a person standing with hanging arms. Body size is not part of it, so the same pose fits both bodies.

Single vertebrae and the shoulder blades are not stored. They are worked out from the pose every time.

File: `model/pose.js`

## 2. Joint ranges

A range is not one number. It depends on the position.

| Movement | Range | What changes it |
|---|---|---|
| Raising the arm | 180° | Depends on the direction: 60° straight back |
| Bending the elbow | 145° | Ends earlier when the triceps is fully stretched |
| Bending the hip | 125° | With a straight knee the hamstrings stop it first (90°, estimated) |
| Bending the knee | 135° | Up to 150° in a deep squat (estimated) |
| Ankle, toes up | 13° with a straight knee, 20° with a bent one | 34° and 40° under body weight |
| Turning the neck | 80° | Less when the neck is bent |

How far the arm can twist depends on its height and direction. Straight overhead we estimate 100° in total.

A muscle that crosses several joints is treated as a string from bone to bone. When the string is fully stretched, the joint stops. This is why the figure cannot bend as far forwards with straight knees.

Main sources: NASA-STD-3000, the CDC joint range study, 38 CFR 4.71a, and single studies.
Files: `model/limits.js`, `model/muscle.js`

## 3. Shoulder

Raising an arm moves the shoulder blade and collar bone as well. At a full raise they have moved by these amounts (Ludewig 2009, 12 people):

| Bone | Movement | Amount |
|---|---|---|
| Shoulder blade | turns upwards | 39° |
| Shoulder blade | tips back | 21° |
| Collar bone | moves back | 16° |
| Collar bone | rises | 6° |
| Collar bone | rolls back | 31° |

The shares change a little with the direction of the arm. The curve between start and end is estimated. For an arm behind the body, Shirai 2024 gives the directions; the amounts are estimated.

After that, the shoulder blade is fitted onto the ribs, and the joint moves with it so that it never comes apart.

File: `blade()` in `model/pose.js`

## 4. Spine and pelvis

- **Spine**: a bend or twist of the trunk is shared out over 5 lumbar and 12 thoracic vertebrae, and that of the neck over the neck vertebrae and the skull. Twisting uses values measured joint by joint. The shares for bending the neck are estimated.
- **Bowing**: the lower back leads and the hips take over. The ratio of back to hips is 1.9 to 1 up to 30°, 0.9 to 1 up to 60° and 0.4 to 1 up to 90° (Esola 1996, 41 people).
- **Lifting a thigh**: the pelvis tips back for about 18% of the whole angle (Murray 2002).
- **Raising an arm**: the thoracic spine straightens, and neck and pelvis move a little (Roren 2024, 10 people).

Files: `model/spine.js`, `model/chain.js`

## 5. Feet and floor

The sole of a standing foot stays put and the body moves over it. When the heel tilts, shin and thigh turn with it and the pelvis tips slightly (Khamis 2015, 35 people). Bending the toes up lifts the arch (Sichting 2021).

The centre of weight comes from the weight of head, arms, trunk and legs (de Leva 1996). If it leaves the feet, the hips move first and the trunk leans for the rest. This is for standing still. Forces in running or jumping are not included.

Files: `model/foot.js`, `model/ground.js`

## 6. Keeping parts out of each other

Bones and the surface of the body are filled with many small balls. Where balls overlap, two parts have met. For bones, the balls follow the shape within 2 to 4 mm.

The joints then turn as little as possible to part them, with hand and foot kept near their place. Long drags are cut into small steps, so that a limb does not jump through the body.

Files: `model/touch.js`, `model/pose.js`

## 7. Skin

Each point of the skin moves with a mix of the bones near it. That alone makes a raised shoulder collapse and stretches the armpit like a membrane.

So the shape of the shoulder was prepared for 93 positions of the arm, and the nearest ones are mixed in between. These shapes were made from the surface of the body, the bones and the place of the muscles. They were not measured on people.

The hollow of the armpit and the closed hands are drawn the same way, from prepared shapes. The fingers of a fist or a grip close until they meet the palm or the tool. These shapes are estimates too, and they change only the picture: a saved pose stays the same.

Files: `model/skin.js`, `data/body-lateral*.json`

## What it cannot do

- It does not work out muscle strength, load on joints or risk of injury.
- It knows no speed or momentum, only one still position.
- It does not cover differences in age, build or flexibility. Ranges are typical adult values.
- Skin does not press in where two parts touch.
- No clinician has reviewed it. Do not use it for diagnosis or treatment.

## Main studies

| Used for | Study |
|---|---|
| Shoulder blade, collar bone | [Ludewig 2009](https://doi.org/10.2106/JBJS.G.01483), [Ludewig 2004](https://doi.org/10.2519/jospt.2004.34.3.140), [Shirai 2024](https://doi.org/10.1016/j.jbiomech.2024.112019) |
| Twist of the arm | [Wang 1998](https://doi.org/10.1016/s0021-9290%2898%2900098-0), [Browne 1990](https://doi.org/10.1302/0301-620X.72B5.2211768) |
| Spine with a raised arm | [Roren 2024](https://doi.org/10.1186/s12891-024-08093-7) |
| Twist and side bend of the spine | [Fujimori 2012](https://doi.org/10.1097/BRS.0b013e318267254b), [Fujimori 2014](https://doi.org/10.1016/j.spinee.2013.11.054), [Fujii 2007](https://doi.org/10.1007/s00586-007-0373-3), Ishii 2004 ([upper](https://doi.org/10.1097/01.brs.0000116998.55056.3c), [lower](https://doi.org/10.1097/01.brs.0000147806.31675.6b)) |
| Bowing | [Esola 1996](https://doi.org/10.1097/00007632-199601010-00017), [Tafazzol 2014](https://doi.org/10.1016/j.clinbiomech.2013.10.021) |
| Hip | [Murray 2002](https://doi.org/10.1016/s0268-0033%2801%2900115-2), [Han 2015](https://doi.org/10.1589/jpts.27.441), [van Arkel 2015](https://doi.org/10.1016/j.jbiomech.2015.09.002) |
| Ankle and foot | [DiGiovanni 2002](https://doi.org/10.2106/00004623-200206000-00010), [Khamis 2015](https://doi.org/10.1515/hukin-2015-0037), [Pinto 2008](https://doi.org/10.1016/j.math.2007.06.004), [Sichting 2021](https://doi.org/10.1371/journal.pone.0249965) |
| Centre of weight | [de Leva 1996](https://doi.org/10.1016/0021-9290%2895%2900178-6) |

For many of these we read only the abstract. If you find a mistake, please open an issue. The other sources are in `SOURCES` in `model/limits.js`.
