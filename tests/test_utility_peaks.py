"""Peak simultaneous utility consumption as a function of the pacing."""

from __future__ import annotations

import math
from dataclasses import replace

import pytest

from hsmpace.core.kinematics import Segment, Trajectory
from hsmpace.core.model import (
    UTILITY_POWER,
    UTILITY_WATER,
    WHEN_OCCUPY,
    WHEN_ROLLING,
    Case,
    UtilityRecipe,
    harmonise_tandem_speeds,
)
from hsmpace.core.occupancy import Occupancy
from hsmpace.core.simulate import PieceResult
from hsmpace.core.studies import (
    base_results,
    gap_vs_pacing,
    min_feasible_pacing,
    regime_pieces,
    sequence,
    utility_peaks_vs_pacing,
)
from hsmpace.core.utilities import analyse_utilities
from hsmpace.example import example_case

COILERS = ("DC1", "DC2", "DC3")


def _example():
    case, _ = harmonise_tandem_speeds(example_case())
    return case, base_results(case)


def _busy(product_id: str, spans: list[tuple[str, float, float]]) -> PieceResult:
    """A single-piece result that only carries occupancy."""
    dummy = Trajectory([Segment(0.0, 1.0, 0.0, 0.0, 0.0)])
    return PieceResult(
        piece_id=product_id,
        product_id=product_id,
        t_release=0.0,
        head=dummy,
        tail=dummy,
        head_virtual=dummy,
        occupancy=tuple(
            Occupancy(eq, 1, t_in=a, t_out=b, piece_id=product_id) for eq, a, b in spans
        ),
    )


def _synthetic(busy: dict[str, list[tuple[str, float, float]]], *recipes: UtilityRecipe):
    """The example line with hand-written occupancy per product."""
    case = replace(example_case(), utilities=tuple(recipes))
    base = {
        (product_id, coiler): _busy(product_id, spans)
        for product_id, spans in busy.items()
        for coiler in COILERS
    }
    return case, base


def _brute_force(case: Case, base, pacing: float, cycle: tuple[str, ...], pieces: int = 60):
    """Peak of a sequence long enough to be in regime whatever the pacing."""
    products = tuple(cycle[i % len(cycle)] for i in range(pieces))
    long_case = replace(
        case, settings=replace(case.settings, n_pieces=pieces, piece_products=products)
    )
    return analyse_utilities(long_case, sequence(long_case, base, pacing))


def test_the_scan_starts_at_the_minimum_feasible_pacing():
    case, base = _example()
    best = min_feasible_pacing(case, base, gap_vs_pacing(case, base))
    study = utility_peaks_vs_pacing(case, base)

    assert study.pacing_min == pytest.approx(best.pacing)
    assert study.points[0].pacing == pytest.approx(best.pacing)
    assert all(a.pacing < b.pacing for a, b in zip(study.points, study.points[1:]))


def test_the_default_upper_bound_and_points_are_those_of_the_gap_scan():
    case, base = _example()
    study = utility_peaks_vs_pacing(case, base)

    assert study.points[-1].pacing == pytest.approx(case.settings.pacing_scan_max)
    assert len(study.points) == case.settings.pacing_scan_steps
    assert study.utilities == (UTILITY_WATER, UTILITY_POWER)


def test_the_upper_bound_and_the_number_of_points_are_adjustable():
    case, base = _example()
    study = utility_peaks_vs_pacing(case, base, pacing_min=90.0, pacing_max=150.0, steps=7)

    assert [p.pacing for p in study.points] == pytest.approx(
        [90.0, 100.0, 110.0, 120.0, 130.0, 140.0, 150.0]
    )
    assert study.pacing_min == 90.0


def test_an_upper_bound_below_the_minimum_gives_a_single_point():
    case, base = _example()
    study = utility_peaks_vs_pacing(case, base, pacing_min=120.0, pacing_max=100.0)
    assert [p.pacing for p in study.points] == [120.0]


def test_the_peak_is_the_maximum_over_time_of_the_summed_rate():
    """One device busy 30 s per piece: ceil(30 / pacing) pieces overlap."""
    case, base = _synthetic(
        {"P1": [("DS1", 0.0, 30.0)], "P2": [("DS1", 0.0, 30.0)]},
        UtilityRecipe("DS1", UTILITY_WATER, 100.0, WHEN_OCCUPY),
    )
    study = utility_peaks_vs_pacing(
        case, base, pacing_min=10.0, pacing_max=40.0, steps=16, product_cycle=("P1",)
    )
    for point in study.points:
        expected = 100.0 * math.ceil(30.0 / point.pacing - 1e-9)
        assert point.peak(UTILITY_WATER).rate == pytest.approx(expected), point.pacing
    assert study.utilities == (UTILITY_WATER,)


def test_consumers_of_one_utility_add_at_the_peak_and_utilities_stay_apart():
    case, base = _synthetic(
        {"P1": [("DS1", 0.0, 10.0), ("R1", 5.0, 25.0)], "P2": []},
        UtilityRecipe("DS1", UTILITY_WATER, 432.0, WHEN_OCCUPY),
        UtilityRecipe("R1", UTILITY_WATER, 180.0, WHEN_ROLLING, label="On-board descaler"),
        UtilityRecipe("R1", UTILITY_POWER, 8000.0, WHEN_ROLLING, label="R1 main drive"),
    )
    study = utility_peaks_vs_pacing(
        case, base, pacing_min=15.0, pacing_max=15.0, product_cycle=("P1",)
    )
    point = study.points[0]
    # at 15 s the next descaler span [15, 25) meets the previous R1 span [5, 25)
    water = point.peak(UTILITY_WATER)
    assert water.rate == pytest.approx(432.0 + 2 * 180.0)
    assert dict(water.contributions) == {"Primary descaler": 432.0, "On-board descaler": 360.0}
    power = point.peak(UTILITY_POWER)
    assert power.rate == pytest.approx(2 * 8000.0)
    assert power.contributions == (("R1 main drive", 16000.0),)


def test_the_sequence_is_extended_to_the_periodic_regime():
    """Busy 100 s at a pacing of 30 s: four pieces overlap, three are not enough."""
    case, base = _synthetic(
        {"P1": [("DS1", 0.0, 100.0)], "P2": [("DS1", 0.0, 100.0)]},
        UtilityRecipe("DS1", UTILITY_WATER, 100.0, WHEN_OCCUPY),
    )
    short = replace(
        case, settings=replace(case.settings, n_pieces=3, piece_products=("P1",) * 3)
    )
    assert analyse_utilities(short, sequence(short, base, 30.0)).peak(
        UTILITY_WATER
    ).rate == pytest.approx(300.0)

    study = utility_peaks_vs_pacing(
        short, base, pacing_min=30.0, pacing_max=30.0, product_cycle=("P1",)
    )
    point = study.points[0]
    assert point.peak(UTILITY_WATER).rate == pytest.approx(400.0)
    assert point.n_pieces == regime_pieces(short, base, 30.0, ("P1",))
    # period 3 (three coilers in turn), three earlier pieces still busy, plus one
    assert point.n_pieces == 3 + 3 + 1


def test_more_pieces_than_the_regime_needs_do_not_raise_the_peak():
    case, base = _example()
    cycle = case.piece_products
    study = utility_peaks_vs_pacing(case, base, steps=12)
    for point in study.points:
        long_run = _brute_force(case, base, point.pacing, cycle)
        for utility in study.utilities:
            assert point.peak(utility).rate == pytest.approx(long_run.peak(utility).rate)


def test_the_study_follows_the_product_cycle():
    case, base = _synthetic(
        {"P1": [("DS1", 0.0, 100.0)], "P2": [("DS1", 0.0, 40.0)]},
        UtilityRecipe("DS1", UTILITY_WATER, 100.0, WHEN_OCCUPY),
    )

    def peak(cycle: tuple[str, ...]) -> float:
        study = utility_peaks_vs_pacing(
            case, base, pacing_min=30.0, pacing_max=30.0, product_cycle=cycle
        )
        assert study.product_cycle == cycle
        return study.points[0].peak(UTILITY_WATER).rate

    assert peak(("P1",)) == pytest.approx(400.0)
    assert peak(("P2",)) == pytest.approx(200.0)
    assert peak(("P1", "P2")) == pytest.approx(300.0)
    for cycle in (("P1",), ("P2",), ("P1", "P2"), ("P1", "P1", "P2")):
        expected = _brute_force(case, base, 30.0, cycle).peak(UTILITY_WATER).rate
        assert peak(cycle) == pytest.approx(expected)


def test_without_a_product_cycle_the_piece_sequence_of_the_case_repeats():
    case, base = _example()
    assert case.piece_products == ("P1", "P2", "P1")
    study = utility_peaks_vs_pacing(case, base, pacing_min=100.0, pacing_max=100.0)
    assert study.product_cycle == ("P1", "P2", "P1")
    assert study.coiler_cycle == COILERS


def test_a_coiler_that_is_only_a_passage_does_not_raise_the_peak():
    """The strip crosses DC1 and DC2 on its way to DC3: only the assigned one consumes."""
    base_case, _ = harmonise_tandem_speeds(example_case())
    case = replace(
        base_case,
        utilities=tuple(
            UtilityRecipe(coiler, UTILITY_WATER, 100.0, WHEN_OCCUPY) for coiler in COILERS
        ),
    )
    base = base_results(case)
    passage = [o for o in base[("P1", "DC3")].occupancy if not o.working]
    assert {o.equipment_id for o in passage} == {"DC1", "DC2"}

    # far enough apart that two pieces are never coiling together
    study = utility_peaks_vs_pacing(case, base, pacing_min=250.0, pacing_max=300.0, steps=6)
    for point in study.points:
        peak = point.peak(UTILITY_WATER)
        assert peak.rate == pytest.approx(100.0)
        assert len(peak.contributions) == 1


def test_no_recipe_gives_an_empty_study():
    case, base = _example()
    study = utility_peaks_vs_pacing(replace(case, utilities=()), base)
    assert study.empty
    assert study.utilities == () and study.points == ()


def test_a_study_of_one_utility_has_only_that_utility():
    case, base = _example()
    water_only = replace(
        case, utilities=tuple(r for r in case.utilities if r.utility == UTILITY_WATER)
    )
    study = utility_peaks_vs_pacing(water_only, base, steps=5)
    assert study.utilities == (UTILITY_WATER,)
    assert all(len(point.peaks) == 1 for point in study.points)
    assert study.points[0].peak(UTILITY_POWER).rate == 0.0


def test_no_feasible_pacing_gives_no_points():
    case, base = _example()
    # the whole gap scan sits below the minimum feasible pacing
    tight = replace(
        case, settings=replace(case.settings, pacing_scan_min=40.0, pacing_scan_max=60.0)
    )
    assert min_feasible_pacing(tight, base) is None
    study = utility_peaks_vs_pacing(tight, base)
    assert study.empty
    assert study.pacing_min is None
    assert study.utilities == (UTILITY_WATER, UTILITY_POWER)


def test_the_example_peak_drops_as_the_pieces_move_apart():
    case, base = _example()
    study = utility_peaks_vs_pacing(case, base)
    first, last = study.points[0], study.points[-1]

    assert first.peak(UTILITY_WATER).rate > last.peak(UTILITY_WATER).rate
    assert first.peak(UTILITY_POWER).rate > last.peak(UTILITY_POWER).rate
    # at the upper bound the pieces no longer meet: one finishing mill, one descaler
    assert last.peak(UTILITY_WATER).rate == pytest.approx(432.0)
    assert last.peak(UTILITY_POWER).rate == pytest.approx(31500.0)
    assert "On-board descaler" in dict(first.peak(UTILITY_WATER).contributions)


def test_a_scan_of_a_hundred_points_stays_fast():
    import time

    case, base = _example()
    start = time.perf_counter()
    study = utility_peaks_vs_pacing(case, base, pacing_min=85.0, pacing_max=300.0, steps=100)
    elapsed = time.perf_counter() - start
    assert len(study.points) == 100
    assert elapsed < 5.0, f"{elapsed:.2f} s"
