"""Hand measurements and diagnostic drawings from a single evaluated pose."""

DIGITS = ("thumb", "index", "middle", "ring", "pinky")
LABELS = ("other", "palm", *DIGITS)
ANGLES = tuple(range(0, 360, 45))
SAMPLES = (0.1, 0.3, 0.5, 0.7, 0.9)


def names(side):
    return [f"{digit}_{i:02}_{side}" for digit in DIGITS for i in (1, 2, 3)]


def status(findings):
    return "flagged" if findings else "passed"
