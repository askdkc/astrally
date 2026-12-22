"""Write synthetic motion QA observations to stdout."""
import json
from fractions import Fraction
from math import cos, sin


def picture(i, level):
    angle = i / 60
    scale = 1 + i / 120
    transform = complex(cos(angle), sin(angle)) * scale

    def screen(x, y):
        point = complex(400 + i * 3, 300 + i) + complex(x, y) * transform
        return [point.real, point.imag]

    return dict(ordinal=i, pts=str(Fraction(i, 24)),
                anchors=[screen(0, 0), screen(100, 0)],
                marks=dict(root=screen(-20, -20), mid=screen(-35, 20), tip=screen(-40, 60),
                           upper=screen(0, 35), lower=screen(0, 35+level),
                           left=screen(-15, 35), right=screen(15, 35)))


if __name__ == "__main__":
    print(json.dumps([picture(i, 10 if i in (3, 6, 11, 15, 20) else 0) for i in range(24)]))
