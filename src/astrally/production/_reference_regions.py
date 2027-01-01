"""Reference-score automatic segmentation and D65 Lab conversion, adapted from
paseriINU/reference-score@377e1a7 (refscore/whole.py and refscore/measure.py).
The fixed reference partition is reused across the revision loop.
"""

# MIT License
#
# Copyright (c) 2026 ぱせりいぬ (paseriINU)
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
import heapq
import math

import numpy as np

from astrally.direct.reference_kernel import assign, convolve

LONG = 800  # 長い辺を、この大きさまで縮めて測る
CELL = 12  # 粒の大きさ（縮めた絵の画素）
SOFT = 1.5  # 場所を分ける前のならし
JOIN = 2.4  # つなぐ強さ。大きいほど、場所は少なく大きくなる
LEAST = 0.0012  # これより小さい場所（絵全体に対する割合）は、となりへ入れる
THIN = 5  # これより細い場所（画素）は、輪郭のにじみとみて、となりへ入れる
REACH = 4  # いまの絵で、何粒先まで動いた部品を探すか
FAR = 0.4  # 1画素はなれることを、色の差いくつ分と数えるか
DRIFT = 15  # 部品の色が、見本からどこまでずれていても、同じ部品とみなすか
PLAIN = 4  # 背景の9割が、真ん中の色からこの差（ΔE）に収まっていれば、無地とみなす


def shrink(a):
    f = max(1, math.ceil(max(a.shape[:2]) / LONG))
    if f == 1:
        return a, f
    # Reduce the longer dimension first so a panorama never allocates a square halo.
    first = int(a.shape[1] > a.shape[0])
    for axis in (first, 1 - first):
        n = a.shape[axis]
        a = _partial(a, axis, n, f)
    return a / (f * f), f


def _partial(a, axis, n, f):
    result = np.add.reduceat(a, np.arange(0, n, f), axis=axis, dtype=np.float64)
    last = [slice(None)] * 3
    last[axis] = -1
    result[tuple(last)] += a[tuple(last)].astype(float) * ((-n) % f)
    return result


def grid(h, w):
    return max(1, math.floor(h / CELL + 0.5)), max(1, math.floor(w / CELL + 0.5))


def nearest(lab, colors, positions, reach, far, cell):
    """画素ごとに、いちばん近い粒の番号。colors：粒の色、positions：粒の場所（y, x）"""
    h, w = lab.shape[:2]
    gh, gw = grid(h, w)
    native = assign(lab, colors, positions, gh, gw, reach, far)
    if native is not None:
        return native
    y, x = np.mgrid[:h, :w]
    best = np.full((h, w), np.inf)
    who = np.zeros((h, w), int)
    cy, cx = cell
    for dy in range(-reach, reach + 1):
        for dx in range(-reach, reach + 1):
            gy, gx = cy + dy, cx + dx
            ok = (gy >= 0) & (gy < gh) & (gx >= 0) & (gx < gw)
            i = np.clip(gy, 0, gh - 1) * gw + np.clip(gx, 0, gw - 1)
            d = ((lab - colors[i]) ** 2).sum(-1) + far * far * (
                (y - positions[i, 0]) ** 2 + (x - positions[i, 1]) ** 2
            )
            d[~ok] = np.inf
            m = d < best
            best[m] = d[m]
            who[m] = i[m]
    return who


def cells(h, w):
    gh, gw = grid(h, w)
    y, x = np.mgrid[:h, :w]
    return y * gh // h, x * gw // w


def split(lab):
    """見本を場所に分ける。返すのは、粒の色と場所、粒ごとの場所の番号"""
    h, w = lab.shape[:2]
    cell = cells(h, w)
    gh, gw = grid(h, w)
    n = gh * gw
    who = cell[0] * gw + cell[1]
    y, x = np.mgrid[:h, :w]
    colors, positions = np.zeros((n, 3)), np.zeros((n, 2))
    for turn in range(7):
        counts = np.bincount(who.ravel(), minlength=n).astype(float)
        on = counts > 0
        for q in range(3):
            colors[on, q] = np.bincount(who.ravel(), lab[..., q].ravel(), n)[on] / counts[on]
        for q, v in enumerate((y, x)):
            positions[on, q] = np.bincount(who.ravel(), v.ravel(), n)[on] / counts[on]
        if turn < 6:
            who = nearest(lab, colors, positions, 1, 1.0, cell)
    # つなぐ
    links = [{} for _ in range(n)]  # となりの番号 → 接している長さ
    for a, b in ((who[:, :-1], who[:, 1:]), (who[:-1], who[1:])):
        for (i, j), k in zip(
            *np.unique(np.stack([a[a != b], b[a != b]], 1), axis=0, return_counts=True),
            strict=False,
        ):
            i, j, k = int(i), int(j), int(k)
            links[i][j] = links[i].get(j, 0) + k
            links[j][i] = links[j].get(i, 0) + k
    size, color, root, age = counts.copy(), colors.copy(), list(range(n)), [0] * n
    total = h * w

    def gap(i, j):
        return math.sqrt(sum((color[i] - color[j]) ** 2))

    def cost(i, j):
        return gap(i, j) * (size[i] * size[j] / (size[i] + size[j]) / total) ** 0.25

    heap = [(cost(i, j), i, j, 0, 0) for i in range(n) for j in links[i] if i < j]
    heapq.heapify(heap)

    def join(i, j):  # j を i へ入れる
        color[i] = (color[i] * size[i] + color[j] * size[j]) / (size[i] + size[j])
        size[i] += size[j]
        size[j] = 0
        root[j] = i
        age[i] += 1
        age[j] += 1
        for k, long in links[j].items():
            del links[k][j]
            if k != i:
                links[k][i] = links[i][k] = links[i].get(k, 0) + long
        links[j] = {}

    while heap:
        c, i, j, a, b = heapq.heappop(heap)
        if c > JOIN:
            break
        if age[i] != a or age[j] != b or root[i] != i or root[j] != j:
            continue
        join(i, j)
        for k in sorted(links[i]):
            p, q = min(i, k), max(i, k)
            heapq.heappush(heap, (cost(p, q), p, q, age[p], age[q]))

    def slim(i):
        return 2 * size[i] / sum(links[i].values()) < THIN

    while True:  # 小さすぎる場所と細すぎる場所は、色の近いとなりへ
        few = [
            i
            for i in range(n)
            if root[i] == i and size[i] > 0 and links[i] and (size[i] < LEAST * total or slim(i))
        ]
        if not few:
            break
        i = min(few, key=lambda i: (size[i], i))
        j = min(links[i], key=lambda j: (gap(i, j), j))
        join(min(i, j), max(i, j))

    def top(i):
        while root[i] != i:
            i = root[i]
        return i

    tops = [top(i) for i in range(n)]
    order = sorted({t for t in tops if size[t] > 0}, key=lambda t: (-size[t], t))
    num = {t: k for k, t in enumerate(order)}
    return colors, positions, np.array([num.get(t, 0) for t in tops])


HUES = (
    (48, "赤"),
    (85, "だいだい"),
    (107, "黄"),
    (170, "緑"),
    (225, "青緑"),
    (312, "青"),
    (345, "紫"),
    (361, "赤"),
)


def word(c):
    """色の名前。言葉にしにくい色は、近い言い方で"""
    lightness, a, b = c
    s = math.hypot(a, b)
    q = math.degrees(math.atan2(b, a)) % 360
    if s < 7:
        return (
            "白"
            if lightness > 88
            else "明るい灰"
            if lightness > 65
            else "灰"
            if lightness > 35
            else "黒"
        )
    if lightness < 18:
        return "黒"
    if 40 <= q < 107 and s < 14 and lightness > 88:
        return "クリーム色"
    if 20 <= q < 95 and s < 45:
        return (
            ("肌色" if s < 30 else "うすいだいだい")
            if lightness > 60
            else "茶"
            if lightness > 32
            else "こげ茶"
        )
    return next(n for d, n in HUES if q < d)


def name(ys, xs, h, w, c):
    if ys.min() == 0 and xs.min() == 0 and xs.max() == w - 1:
        return "背景の" + word(c)
    y, x = ys.mean() / h, xs.mean() / w
    return (
        ("上" if y < 1 / 3 else "下" if y >= 2 / 3 else "中")
        + ("左" if x < 1 / 3 else "右" if x >= 2 / 3 else "央")
        + "の"
        + word(c)
    )


def spot(ys, xs):
    """その場所の真ん中に、いちばん近い画素（x, y）。点を書く所"""
    k = np.argmin((ys - ys.mean()) ** 2 + (xs - xs.mean()) ** 2)
    return [int(xs[k]), int(ys[k])]


def mean(rows):
    """絵全体の点。場所ごとの点（形と色の、低いほう）の平均。大きい場所ほど重く数える（面積の平方根）。すみの切れはしと顔を、同じ重さにしない。
    無地の背景は、いつも満点に近く、全体を高く見せるだけなので、数えない"""
    rows = [r for r in rows if not r.get("plain")] or rows
    w = [math.sqrt(r["area"]) for r in rows]
    weighted = sum(min(r["shape"], r["color"]) * k for r, k in zip(rows, w, strict=True))
    return min(100.0, weighted / sum(w))


def ramp(s):
    """重みの列。広さ s の、つりがね形"""
    r = max(math.ceil(3 * s), 1)
    w = np.exp(-0.5 * (np.arange(-r, r + 1) / s) ** 2)
    return w / w.sum()


def smooth(a, s):
    w = ramp(s)
    r = len(w) // 2
    for ax in (0, 1):
        p = np.pad(a, [(r, r) if k == ax else (0, 0) for k in range(3)], "reflect")
        native = convolve(p, w, a.shape, ax)
        if native is not None:
            a = native
            continue
        n = a.shape[ax]
        a = sum(v * (p[i : i + n] if ax == 0 else p[:, i : i + n]) for i, v in enumerate(w))
    return a


def to_lab(a):
    """人の目の感じ方に近い色の数字（CIE Lab、D65）"""
    a = np.asarray(a, float)
    v = np.where(a > 0.04045, ((a + 0.055) / 1.055) ** 2.4, a / 12.92)
    x = (
        v
        @ np.array(
            [
                [0.412453, 0.212671, 0.019334],
                [0.357580, 0.715160, 0.119193],
                [0.180423, 0.072169, 0.950227],
            ]
        )
        / [0.950456, 1, 1.088754]
    )
    f = np.where(x > 0.008856, np.cbrt(x), 7.787 * x + 16 / 116)
    return np.stack(
        [116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1
    )
