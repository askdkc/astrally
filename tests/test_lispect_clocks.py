from fractions import Fraction
from random import Random

from astrally.core import clock_math, rules
from astrally.direct.host_cache import compiled_host


def test_lispect_clock_matches_signed_and_wide_rational_arithmetic():
    random = Random(309)
    values = [(n, d) for n in (-2**63, -10, -5, -3, -1, 0, 1, 3, 5, 2**63 - 1, 2**87)
              for d in (1, 2, 5, 2**63 - 1, 2**64)]
    values.extend(
        (random.randrange(-2**63, 2**63), random.randrange(1, 2**63)) for _ in range(300)
    )
    for numerator, denominator in values:
        assert clock_math.floor_ratio(numerator, denominator) == numerator // denominator
        assert clock_math.ceil_ratio(numerator, denominator) == -(-numerator // denominator)
        nearest = round(Fraction(numerator, denominator))
        assert clock_math.round_ratio(numerator, denominator) == nearest


def test_lispect_retime_matches_exact_linear_and_ramped_exposures():
    for intervals in (1, 2, 3, 121):
        rates = (("30000/1001", "1/2"), ("0", None), ("1/7", "3/5"), ("-3/2", "-1/9"))
        for speed, ramp in rates:
            coefficients = clock_math.coefficients(speed, ramp, intervals)
            for i in (*range(-1, intervals + 1), 2**64):
                position = 3 + i * Fraction(speed)
                if ramp:
                    position += ((Fraction(ramp) - Fraction(speed)) * i * (i - 1)
                                 / (2 * max(1, intervals - 2)))
                expected = position.numerator // position.denominator
                assert clock_math.retime(3, i, *coefficients) == expected


def test_verified_c_rules_keep_authority_without_solver_or_external_lispect(tmp_path, monkeypatch):
    import ctypes as ct
    import shutil

    from astrally import lispect

    assert lispect.verified_c_bundle(rules.PROGRAM) is not None
    with compiled_host('core_rules') as binary:
        library = ct.CDLL(str(binary))
        monkeypatch.setattr(rules, '_library', lambda: library)
        rules._function.cache_clear()
        monkeypatch.setattr(lispect, 'compiler', lambda **options: None)
        find = shutil.which

        def without_solver(name, **options):
            return None if name == "z3" else find(name, **options)

        monkeypatch.setattr(shutil, "which", without_solver)
        monkeypatch.setenv('ASTRALLY_METAL_HOME', str(tmp_path / 'different-cache'))
        try:
            assert rules.decide('diagnosis', False, True, False, True, True, False) == 0
            assert rules.decide('edit_join', True, 4, 10, 0, 0, 0, 2, 0, False) == 1
            with compiled_host('core_rules') as rebuilt:
                assert ct.CDLL(str(rebuilt)).lispect_call_director_action
        finally:
            rules._function.cache_clear()
