"""Post-process water and power from occupancy. Not part of the event loop."""

from __future__ import annotations

from dataclasses import replace

import pytest

from hsmpace.core.analysis import analyse_sequence
from hsmpace.core.contract import report_to_dict
from hsmpace.core.kinematics import Segment, Trajectory
from hsmpace.core.model import (
    UTILITY_POWER,
    UTILITY_WATER,
    WHEN_OCCUPY,
    WHEN_ROLLING,
    UtilityRecipe,
    harmonise_tandem_speeds,
    validate_case,
)
from hsmpace.core.occupancy import Occupancy
from hsmpace.core.simulate import PieceResult
from hsmpace.core.studies import base_results, sequence
from hsmpace.core.utilities import analyse_utilities, quantity_of
from hsmpace.example import example_case


def _dummy_result(piece_id: str, occupancy: list[Occupancy]) -> PieceResult:
    dummy = Trajectory([Segment(0.0, 1.0, 0.0, 0.0, 0.0)])
    return PieceResult(
        piece_id=piece_id,
        product_id="P1",
        t_release=0.0,
        head=dummy,
        tail=dummy,
        head_virtual=dummy,
        occupancy=tuple(occupancy),
    )


def test_quantity_of_water_is_rate_times_hours():
    # 432 m³/h for 10 s = 432 * 10 / 3600 = 1.2 m³ (same as 120 L/s for 10 s)
    assert quantity_of(UTILITY_WATER, 432.0, 10.0) == pytest.approx(1.2)


def test_quantity_of_power_converts_kw_seconds_to_kwh():
    assert quantity_of(UTILITY_POWER, 3600.0, 1.0) == pytest.approx(1.0)
    assert quantity_of(UTILITY_POWER, 8000.0, 3600.0) == pytest.approx(8000.0)


def test_quantity_of_is_zero_for_empty_span_or_unknown_kind():
    assert quantity_of(UTILITY_WATER, 120.0, 0.0) == 0.0
    assert quantity_of("steam", 1.0, 10.0) == 0.0


def test_no_recipes_yields_an_empty_report():
    case, _ = harmonise_tandem_speeds(replace(example_case(), utilities=()))
    results = sequence(case, base_results(case), case.settings.pacing)
    usage = analyse_utilities(case, results)
    assert usage.empty
    assert usage.water_m3 == 0.0
    assert usage.power_kwh == 0.0
    assert usage.draws == ()


def test_ds1_water_follows_occupancy_duration():
    case, _ = harmonise_tandem_speeds(
        replace(
            example_case(),
            utilities=(UtilityRecipe("DS1", UTILITY_WATER, 432.0, WHEN_OCCUPY),),
        )
    )
    from hsmpace.core.simulate import simulate_piece

    res = simulate_piece(case, case.products[0], coiler=case.line.get("DC1"))
    ds1 = [o for o in res.occupancy if o.equipment_id == "DS1"]
    assert ds1
    usage = analyse_utilities(case, [res])
    water_m3 = sum(432.0 * o.duration / 3600.0 for o in ds1)
    assert usage.water_m3 == pytest.approx(water_m3)
    assert usage.power_kwh == 0.0
    assert all(d.equipment_id == "DS1" and d.utility == UTILITY_WATER for d in usage.draws)


def test_overlapping_pieces_add_instantaneous_rates():
    case = replace(
        example_case(),
        utilities=(UtilityRecipe("DS1", UTILITY_WATER, 432.0, WHEN_OCCUPY),),
    )
    first = _dummy_result(
        "#1", [Occupancy("DS1", 1, t_in=0.0, t_out=10.0, piece_id="#1")]
    )
    second = _dummy_result(
        "#2", [Occupancy("DS1", 1, t_in=5.0, t_out=15.0, piece_id="#2")]
    )
    usage = analyse_utilities(case, [first, second])

    assert usage.water_m3 == pytest.approx(2.4)
    by_t = {p.t: p.rate for p in usage.water_series}
    assert by_t[0.0] == pytest.approx(432.0)
    assert by_t[5.0] == pytest.approx(864.0)
    assert by_t[10.0] == pytest.approx(432.0)
    assert by_t[15.0] == pytest.approx(0.0)


def test_rolling_on_a_marker_is_rejected():
    case = replace(
        example_case(),
        utilities=(UtilityRecipe("DS1", UTILITY_WATER, 10.0, WHEN_ROLLING),),
    )
    messages = [p.message for p in validate_case(case) if not p.is_warning]
    assert any("rolling" in m and "DS1" in m for m in messages)


def test_rolling_recipe_is_ignored_on_marker_occupancy():
    """Validation rejects it; the post-process must still not consume."""
    case = replace(
        example_case(),
        utilities=(UtilityRecipe("DS1", UTILITY_WATER, 120.0, WHEN_ROLLING),),
    )
    piece = _dummy_result(
        "#1", [Occupancy("DS1", 1, t_in=0.0, t_out=10.0, piece_id="#1")]
    )
    usage = analyse_utilities(case, [piece])
    assert usage.empty


def test_occupy_off_warns_and_consumes_nothing():
    case, _ = harmonise_tandem_speeds(
        replace(
            example_case(),
            utilities=(UtilityRecipe("E1", UTILITY_WATER, 10.0, WHEN_OCCUPY),),
        )
    )
    warnings = [p.message for p in validate_case(case) if p.is_warning]
    assert any("occupy is off" in m for m in warnings)

    from hsmpace.core.simulate import simulate_piece

    res = simulate_piece(case, case.products[0], coiler=case.line.get("DC1"))
    assert all(o.equipment_id != "E1" for o in res.occupancy)
    usage = analyse_utilities(case, [res])
    assert usage.empty


def test_unknown_equipment_and_invalid_kind_are_rejected():
    bad_eq = replace(
        example_case(),
        utilities=(UtilityRecipe("NOPE", UTILITY_WATER, 1.0, WHEN_OCCUPY),),
    )
    bad_kind = replace(
        example_case(),
        utilities=(UtilityRecipe("DS1", "steam", 1.0, WHEN_OCCUPY),),
    )
    bad_rate = replace(
        example_case(),
        utilities=(UtilityRecipe("DS1", UTILITY_WATER, -1.0, WHEN_OCCUPY),),
    )
    assert any("unknown equipment" in p.message for p in validate_case(bad_eq))
    assert any("steam" in p.message for p in validate_case(bad_kind))
    assert any("negative" in p.message for p in validate_case(bad_rate))


def test_rolling_power_on_stands_integrates_to_kwh():
    case = replace(
        example_case(),
        utilities=(UtilityRecipe("R1", UTILITY_POWER, 7200.0, WHEN_ROLLING),),
    )
    piece = _dummy_result(
        "#1", [Occupancy("R1", 1, t_in=0.0, t_out=1800.0, piece_id="#1")]
    )
    usage = analyse_utilities(case, [piece])
    # 7200 kW for 1800 s = 3600 kWh
    assert usage.power_kwh == pytest.approx(3600.0)
    assert usage.water_m3 == 0.0
    assert usage.draws[0].when == WHEN_ROLLING


def test_json_report_carries_utility_totals():
    case, deviations = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    analyses = analyse_sequence(results, case.settings.gap_min, case.line)
    report = report_to_dict(case, results, analyses, deviations)

    assert report["utilities"]["water_m3"] > 0.0
    assert report["utilities"]["power_kwh"] > 0.0
    draws = report["utilities"]["draws"]
    assert any(d["equipment_id"] == "DS1" and d["utility"] == "water" for d in draws)
    assert any(d["equipment_id"] == "F1" and d["utility"] == "power" for d in draws)


def test_analyse_utilities_does_not_need_the_simulator():
    """Recipes attach to occupancy already computed; the event loop is untouched."""
    case = replace(
        example_case(),
        utilities=(UtilityRecipe("DS1", UTILITY_WATER, 50.0, WHEN_OCCUPY),),
    )
    piece = _dummy_result(
        "A", [Occupancy("DS1", 1, t_in=2.0, t_out=4.0, piece_id="A")]
    )
    usage = analyse_utilities(case, [piece])
    assert usage.draws[0].quantity == pytest.approx(50.0 * 2.0 / 3600.0)
    assert usage.water_m3 == pytest.approx(50.0 * 2.0 / 3600.0)


def test_blocked_coiler_does_not_consume_water_or_power():
    """Passage on an unassigned mandrel stays busy but is skipped by utilities."""
    case = replace(
        example_case(),
        utilities=(
            UtilityRecipe("DC1", UTILITY_WATER, 432.0, WHEN_OCCUPY),
            UtilityRecipe("DC2", UTILITY_WATER, 432.0, WHEN_OCCUPY),
            UtilityRecipe("DC1", UTILITY_POWER, 1000.0, WHEN_OCCUPY),
            UtilityRecipe("DC2", UTILITY_POWER, 1000.0, WHEN_OCCUPY),
        ),
    )
    from hsmpace.core.simulate import simulate_piece

    res = simulate_piece(case, case.products[0], coiler=case.line.get("DC2"))
    assert any(o.equipment_id == "DC1" and not o.working for o in res.occupancy)
    assert any(o.equipment_id == "DC2" and o.working for o in res.occupancy)
    usage = analyse_utilities(case, [res])
    assert usage.draws
    assert all(d.equipment_id != "DC1" for d in usage.draws)
    assert any(d.equipment_id == "DC2" and d.utility == UTILITY_WATER for d in usage.draws)
    assert any(d.equipment_id == "DC2" and d.utility == UTILITY_POWER for d in usage.draws)


def test_working_false_span_is_ignored_even_without_the_simulator():
    case = replace(
        example_case(),
        utilities=(UtilityRecipe("DC1", UTILITY_WATER, 432.0, WHEN_OCCUPY),),
    )
    piece = _dummy_result(
        "#1",
        [Occupancy("DC1", 1, t_in=0.0, t_out=10.0, piece_id="#1", working=False)],
    )
    usage = analyse_utilities(case, [piece])
    assert usage.empty
    assert usage.water_m3 == 0.0
    assert usage.power_kwh == 0.0


# --- consumer names: the label of the row, else the Layout label ---------------


def _labelled(*recipes: UtilityRecipe):
    return replace(example_case(), utilities=tuple(recipes))


def _span(equipment_id: str, t_in: float, t_out: float, piece_id: str = "#1") -> Occupancy:
    return Occupancy(equipment_id, 1, t_in=t_in, t_out=t_out, piece_id=piece_id)


def test_an_empty_label_keeps_the_layout_label():
    case = _labelled(UtilityRecipe("DS1", UTILITY_WATER, 432.0, WHEN_OCCUPY))
    usage = analyse_utilities(case, [_dummy_result("#1", [_span("DS1", 0.0, 10.0)])])

    assert case.line.get("DS1").label == "Primary descaler"
    assert [d.consumer for d in usage.draws] == ["Primary descaler"]
    assert [c.consumer for c in usage.consumers] == ["Primary descaler"]


def test_an_empty_label_falls_back_to_the_id_without_a_layout_label():
    from hsmpace.core.model import Line

    base = example_case()
    equipment = tuple(
        replace(e, label="") if e.id == "DS1" else e for e in base.line.equipment
    )
    case = replace(
        base,
        line=Line(equipment, base.line.sections),
        utilities=(UtilityRecipe("DS1", UTILITY_WATER, 432.0, WHEN_OCCUPY),),
    )
    usage = analyse_utilities(case, [_dummy_result("#1", [_span("DS1", 0.0, 10.0)])])
    assert [c.consumer for c in usage.consumers] == ["DS1"]


def test_a_label_replaces_the_layout_label():
    case = _labelled(
        UtilityRecipe("R1", UTILITY_WATER, 180.0, WHEN_ROLLING, label="On-board descaler")
    )
    usage = analyse_utilities(case, [_dummy_result("#1", [_span("R1", 0.0, 10.0)])])

    assert [d.consumer for d in usage.draws] == ["On-board descaler"]
    assert usage.draws[0].equipment_id == "R1"
    assert all("Roughing stand" not in c.consumer for c in usage.consumers)


def test_rows_on_the_same_equipment_with_different_labels_stay_separate():
    case = _labelled(
        UtilityRecipe("R1", UTILITY_POWER, 8000.0, WHEN_ROLLING, label="R1 main drive"),
        UtilityRecipe("R1", UTILITY_POWER, 600.0, WHEN_ROLLING, label="Edger E1 drive"),
        UtilityRecipe("R1", UTILITY_WATER, 180.0, WHEN_ROLLING, label="On-board descaler"),
    )
    usage = analyse_utilities(case, [_dummy_result("#1", [_span("R1", 0.0, 3600.0)])])

    by_name = {(c.consumer, c.utility): c for c in usage.consumers}
    assert set(by_name) == {
        ("R1 main drive", UTILITY_POWER),
        ("Edger E1 drive", UTILITY_POWER),
        ("On-board descaler", UTILITY_WATER),
    }
    assert by_name[("R1 main drive", UTILITY_POWER)].quantity == pytest.approx(8000.0)
    assert by_name[("Edger E1 drive", UTILITY_POWER)].quantity == pytest.approx(600.0)
    assert by_name[("R1 main drive", UTILITY_POWER)].peak == pytest.approx(8000.0)
    assert by_name[("Edger E1 drive", UTILITY_POWER)].peak == pytest.approx(600.0)
    assert all(c.equipment_ids == ("R1",) for c in usage.consumers)
    # the total of the utility is still the sum of the two
    assert usage.power_kwh == pytest.approx(8600.0)
    assert usage.peak(UTILITY_POWER).rate == pytest.approx(8600.0)


def test_rows_with_the_same_label_and_utility_are_one_entry():
    case = _labelled(
        UtilityRecipe("R1", UTILITY_WATER, 180.0, WHEN_ROLLING, label="On-board descaler"),
        UtilityRecipe("R2", UTILITY_WATER, 120.0, WHEN_ROLLING, label="On-board descaler"),
    )
    piece = _dummy_result("#1", [_span("R1", 0.0, 20.0), _span("R2", 10.0, 40.0)])
    usage = analyse_utilities(case, [piece])

    assert len(usage.consumers) == 1
    entry = usage.consumers[0]
    assert entry.consumer == "On-board descaler"
    assert entry.equipment_ids == ("R1", "R2")
    assert entry.quantity == pytest.approx((180.0 * 20.0 + 120.0 * 30.0) / 3600.0)
    by_t = {p.t: p.rate for p in entry.series}
    assert by_t == pytest.approx({0.0: 180.0, 10.0: 300.0, 20.0: 120.0, 40.0: 0.0})
    assert entry.peak == pytest.approx(300.0)
    # the draws keep one row per span, under the shared name
    assert [(d.equipment_id, d.consumer) for d in usage.draws] == [
        ("R1", "On-board descaler"),
        ("R2", "On-board descaler"),
    ]


def test_two_unlabelled_rows_on_one_equipment_add_up_under_the_layout_label():
    case = _labelled(
        UtilityRecipe("DS1", UTILITY_WATER, 400.0, WHEN_OCCUPY),
        UtilityRecipe("DS1", UTILITY_WATER, 32.0, WHEN_OCCUPY),
    )
    usage = analyse_utilities(case, [_dummy_result("#1", [_span("DS1", 0.0, 10.0)])])
    assert [(c.consumer, c.peak) for c in usage.consumers] == [("Primary descaler", 432.0)]


def test_a_label_equal_to_a_layout_label_joins_that_consumer():
    case = _labelled(
        UtilityRecipe("DS1", UTILITY_WATER, 432.0, WHEN_OCCUPY),
        UtilityRecipe("DS2", UTILITY_WATER, 288.0, WHEN_OCCUPY, label="Primary descaler"),
    )
    piece = _dummy_result("#1", [_span("DS1", 0.0, 10.0), _span("DS2", 5.0, 15.0)])
    usage = analyse_utilities(case, [piece])
    assert [(c.consumer, c.equipment_ids, c.peak) for c in usage.consumers] == [
        ("Primary descaler", ("DS1", "DS2"), 720.0)
    ]


def test_the_same_label_on_water_and_power_gives_one_entry_each():
    case = _labelled(
        UtilityRecipe("R1", UTILITY_WATER, 180.0, WHEN_ROLLING, label="Rougher"),
        UtilityRecipe("R1", UTILITY_POWER, 8000.0, WHEN_ROLLING, label="Rougher"),
    )
    usage = analyse_utilities(case, [_dummy_result("#1", [_span("R1", 0.0, 10.0)])])
    assert [(c.consumer, c.utility) for c in usage.consumers] == [
        ("Rougher", UTILITY_WATER),
        ("Rougher", UTILITY_POWER),
    ]


def test_labels_are_compared_exactly_after_trimming():
    case = _labelled(
        UtilityRecipe("R1", UTILITY_WATER, 100.0, WHEN_ROLLING, label="  Descaler "),
        UtilityRecipe("R2", UTILITY_WATER, 100.0, WHEN_ROLLING, label="Descaler"),
        UtilityRecipe("R2", UTILITY_WATER, 100.0, WHEN_ROLLING, label="descaler"),
    )
    piece = _dummy_result("#1", [_span("R1", 0.0, 10.0), _span("R2", 0.0, 10.0)])
    usage = analyse_utilities(case, [piece])
    assert [(c.consumer, c.peak) for c in usage.consumers] == [
        ("Descaler", 200.0),
        ("descaler", 100.0),
    ]


def test_consumer_series_share_the_instants_and_add_up_to_the_total():
    case, _ = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    usage = analyse_utilities(case, results)

    for utility in (UTILITY_WATER, UTILITY_POWER):
        total = usage.series(utility)
        entries = usage.consumers_of(utility)
        assert entries and total
        for entry in entries:
            assert [p.t for p in entry.series] == [p.t for p in total]
        for i, point in enumerate(total):
            assert point.rate == pytest.approx(sum(e.series[i].rate for e in entries))
        assert total[-1].rate == 0.0
        assert usage.total(utility) == pytest.approx(sum(e.quantity for e in entries))


def test_the_example_shows_the_labels_and_keeps_the_layout_label_elsewhere():
    case, _ = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    usage = analyse_utilities(case, results)

    names = {(c.consumer, c.utility): c for c in usage.consumers}
    assert names[("On-board descaler", UTILITY_WATER)].equipment_ids == ("R1", "R2")
    assert names[("R1 main drive", UTILITY_POWER)].equipment_ids == ("R1",)
    assert names[("Edger E1 drive", UTILITY_POWER)].equipment_ids == ("R1",)
    assert ("Primary descaler", UTILITY_WATER) in names
    assert ("Roughing stand R2", UTILITY_POWER) in names
    assert not any(name == "Roughing stand R1" for name, _utility in names)


def test_the_peak_names_the_consumers_drawing_at_that_instant():
    case = _labelled(
        UtilityRecipe("DS1", UTILITY_WATER, 432.0, WHEN_OCCUPY),
        UtilityRecipe("R1", UTILITY_WATER, 180.0, WHEN_ROLLING, label="On-board descaler"),
    )
    piece = _dummy_result("#1", [_span("DS1", 0.0, 10.0), _span("R1", 8.0, 20.0)])
    peak = analyse_utilities(case, [piece]).peak(UTILITY_WATER)

    assert peak.rate == pytest.approx(612.0)
    assert peak.t == pytest.approx(8.0)
    assert peak.contributions == (("Primary descaler", 432.0), ("On-board descaler", 180.0))
    assert analyse_utilities(case, [piece]).peak(UTILITY_POWER).rate == 0.0


def test_json_report_lists_the_consumers_by_name():
    case, deviations = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    analyses = analyse_sequence(results, case.settings.gap_min, case.line)
    report = report_to_dict(case, results, analyses, deviations)

    draws = report["utilities"]["draws"]
    assert any(
        d["equipment_id"] == "R1" and d["consumer"] == "On-board descaler" for d in draws
    )
    entry = next(
        c for c in report["utilities"]["consumers"] if c["consumer"] == "On-board descaler"
    )
    assert entry["utility"] == "water"
    assert entry["equipment_ids"] == ["R1", "R2"]
    assert entry["rate_unit"] == "m³/h" and entry["quantity_unit"] == "m³"
    assert entry["quantity"] > 0.0
