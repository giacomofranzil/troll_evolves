"""Checks on the Plotly figures, including axis scaling."""

from __future__ import annotations

import pytest

from hsmpace.core.analysis import analyse_sequence
from hsmpace.core.kinematics import Segment, Trajectory
from hsmpace.core.model import harmonise_tandem_speeds
from hsmpace.core.simulate import CoilboxMaterialKinematics, PieceResult
from hsmpace.core.studies import base_results, sequence, utility_peaks_vs_pacing
from hsmpace.example import example_case
from hsmpace.core.utilities import UtilityReport, analyse_utilities
from hsmpace.viz.figures import (
    TRACE_POINT_CHOICES,
    gantt_figure,
    gap_figure,
    space_time_figure,
    utility_peak_figure,
    utility_rate_figure,
)


def test_the_gap_chart_y_axis_follows_the_data_not_a_million_metres():
    """A violation band from y=-1e6 used to squash every curve onto the zero line."""
    case, _ = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    analyses = analyse_sequence(results, case.settings.gap_min, case.line)
    assert analyses

    fig = gap_figure(analyses, case.settings.gap_min)
    y_lo, y_hi = fig.layout.yaxis.range
    assert y_lo > -50
    assert y_hi < 5_000
    assert y_hi - y_lo > 10

    mins = [a.min_gap for a in analyses]
    assert y_lo < min(mins)
    assert y_hi > max(mins)


def test_the_gantt_includes_occupied_markers():
    case, _ = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    fig = gantt_figure(case, results)
    labels = set()
    for trace in fig.data:
        labels.update(trace.y)
    assert any("Primary descaler" in str(v) for v in labels)
    assert fig.layout.title.text == "Occupancy"


def test_extra_material_points_add_traces():
    case, _ = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    fig2 = space_time_figure(case, results, n_points=2)
    fig5 = space_time_figure(case, results, n_points=5)
    assert TRACE_POINT_CHOICES[0] == 2
    assert 21 in TRACE_POINT_CHOICES
    assert len(fig5.data) > len(fig2.data)


def test_material_points_in_a_15_point_figure_reach_the_coiler_at_strip_speed():
    case, _ = harmonise_tandem_speeds(example_case())
    head_virtual = Trajectory([Segment(0.0, 15.0, 100.0, 10.0, 0.0)])
    tail_virtual = Trajectory([Segment(0.0, 15.0, 0.0, 10.0, 0.0)])
    result = PieceResult(
        piece_id="P1",
        product_id="P",
        t_release=0.0,
        head=head_virtual.clamp_max(120.0),
        tail=tail_virtual.clamp_max(120.0),
        head_virtual=head_virtual,
        x_coiler=120.0,
        coiler_id="DC1",
    )

    fig = space_time_figure(case, [result], n_points=15)

    midpoint = next(trace for trace in fig.data if trace.name == "P1 7/14")
    first_coiler_time = next(
        t for t, x in zip(midpoint.y, midpoint.x) if x == pytest.approx(120.0)
    )
    assert first_coiler_time == pytest.approx(7.0)
    assert max(midpoint.x) <= 120.0


def test_material_points_in_a_15_point_figure_cross_the_coilbox_at_strip_speed():
    case, _ = harmonise_tandem_speeds(example_case())
    head = Trajectory(
        [
            Segment(0.0, 2.0, 80.0, 10.0),
            Segment(2.0, 14.0, 100.0, 0.0),
            Segment(14.0, 30.0, 100.0, 10.0),
        ]
    )
    tail = Trajectory(
        [
            Segment(0.0, 12.0, -20.0, 10.0),
            Segment(12.0, 24.0, 100.0, 0.0),
            Segment(24.0, 30.0, 100.0, 10.0),
        ]
    )
    result = PieceResult(
        piece_id="P1",
        product_id="P",
        t_release=0.0,
        head=head,
        tail=tail,
        head_virtual=head,
        coilbox_material=CoilboxMaterialKinematics(
            x=100.0,
            inbound_head=Trajectory([Segment(2.0, 12.0, 100.0, 10.0)]),
            outbound_tail=Trajectory([Segment(14.0, 24.0, 0.0, 10.0)]),
        ),
    )

    fig = space_time_figure(case, [result], n_points=15)

    midpoint = next(trace for trace in fig.data if trace.name == "P1 7/14")
    vertices = {float(t): float(x) for t, x in zip(midpoint.y, midpoint.x)}
    assert vertices[2.0] == pytest.approx(50.0)
    assert vertices[7.0] == pytest.approx(100.0)
    assert vertices[19.0] == pytest.approx(100.0)
    assert vertices[24.0] == pytest.approx(150.0)


def test_material_point_figure_has_a_knot_at_every_finishing_stand():
    case, _ = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)

    fig = space_time_figure(case, results, n_points=15)

    first = results[0]
    midpoint = next(
        trace for trace in fig.data if trace.name == f"{first.piece_id} 7/14"
    )
    finishing_stands = [
        case.line.get(rolling_pass.equipment_id).x
        for rolling_pass in case.product(first.product_id).passes
        if rolling_pass.equipment_id.startswith("F")
    ]
    assert len(finishing_stands) == 7
    for x_stand in finishing_stands:
        assert any(x == pytest.approx(x_stand) for x in midpoint.x)


def test_utility_rate_figure_plots_the_step_series():
    case, _ = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    usage = analyse_utilities(case, results)
    assert not usage.empty

    water = utility_rate_figure(usage, "water")
    power = utility_rate_figure(usage, "power")
    assert water.data
    assert power.data
    assert water.layout.yaxis.title.text == "Water [m³/h]"
    assert power.layout.yaxis.title.text == "Power [kW]"
    assert water.data[0].line.shape == "hv"

    empty = utility_rate_figure(UtilityReport((), (), (), 0.0, 0.0), "water")
    assert empty.layout.annotations
    assert "No consumption" in empty.layout.annotations[0].text


def test_utility_rate_figure_stacks_the_consumers_under_their_names():
    case, _ = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    usage = analyse_utilities(case, results)

    water = utility_rate_figure(usage, "water")
    assert [t.name for t in water.data] == [
        "Primary descaler",
        "Finishing descaler",
        "On-board descaler",
        "Total",
    ]
    power = utility_rate_figure(usage, "power")
    names = [t.name for t in power.data]
    assert names[:3] == ["R1 main drive", "Edger E1 drive", "Roughing stand R2"]
    assert names[-1] == "Total"
    assert "Roughing stand R1" not in names

    stacked = [t for t in water.data if t.name != "Total"]
    assert all(t.stackgroup == "consumers" and t.line.shape == "hv" for t in stacked)
    total = water.data[-1]
    assert total.stackgroup is None
    assert list(total.x) == list(stacked[0].x), "stacking needs shared instants"
    for i, value in enumerate(total.y):
        assert value == pytest.approx(sum(t.y[i] for t in stacked))
    # one hover label per instant, on the total: the consumers drawing then, by name
    assert all(t.hoverinfo == "skip" for t in stacked)
    assert "m³/h" in total.hovertemplate and "kW" in power.data[-1].hovertemplate
    texts = list(total.customdata)
    assert "Primary descaler: 432 m³/h" in texts
    assert any(
        "Finishing descaler: 288 m³/h" in text and "On-board descaler: 180 m³/h" in text
        for text in texts
    )
    assert texts[-1] == "no consumer"
    assert any(
        "R1 main drive: 8000 kW<br>Edger E1 drive: 600 kW" in text
        for text in power.data[-1].customdata
    )
    assert water.layout.legend.traceorder == "normal", "legend in the order of the sheet"


def test_utility_peak_figure_has_one_panel_per_utility():
    case, _ = harmonise_tandem_speeds(example_case())
    base = base_results(case)
    study = utility_peaks_vs_pacing(case, base, steps=30)
    fig = utility_peak_figure(study, current_pacing=100.0)

    assert [t.name for t in fig.data] == ["Water", "Power"]
    water, power = fig.data
    assert list(water.x) == [p.pacing for p in study.points]
    assert list(water.y) == [p.peak("water").rate for p in study.points]
    assert list(power.y) == [p.peak("power").rate for p in study.points]
    assert (water.yaxis, power.yaxis) == ("y", "y2"), "different units, separate axes"
    assert fig.layout.yaxis.title.text == "Peak water [m³/h]"
    assert fig.layout.yaxis2.title.text == "Peak power [kW]"
    assert fig.layout.xaxis2.title.text == "Pacing [s]"
    assert "On-board descaler: 180 m³/h" in water.customdata[0]
    assert "R1 main drive: 8000 kW" in power.customdata[0]
    notes = {a.text: a for a in fig.layout.annotations}
    minimum = next(a for text, a in notes.items() if text.startswith("minimum pacing"))
    current = notes["current pacing 100 s"]
    assert minimum.x == pytest.approx(study.pacing_min) and current.x == 100.0
    # above the top panel and on two levels: they cover neither the curves nor each other
    assert minimum.yref == current.yref == "paper" and minimum.y == current.y == 1.0
    assert minimum.yshift != current.yshift

    outside = utility_peak_figure(study, current_pacing=50.0)
    assert not any("current pacing" in a.text for a in outside.layout.annotations)


def test_utility_peak_figure_of_a_single_utility_has_one_panel():
    from dataclasses import replace

    case, _ = harmonise_tandem_speeds(example_case())
    water_only = replace(
        case, utilities=tuple(r for r in case.utilities if r.utility == "water")
    )
    study = utility_peaks_vs_pacing(water_only, base_results(water_only), steps=10)
    fig = utility_peak_figure(study)
    assert [t.name for t in fig.data] == ["Water"]
    assert fig.layout.xaxis.title.text == "Pacing [s]"


def test_utility_peak_figure_without_a_study_says_so():
    from dataclasses import replace

    case, _ = harmonise_tandem_speeds(example_case())
    study = utility_peaks_vs_pacing(replace(case, utilities=()), base_results(case))
    fig = utility_peak_figure(study)
    assert not fig.data
    assert "No peak to show" in fig.layout.annotations[0].text


def test_blocked_coiler_bars_are_translucent_with_passaggio_hover():
    case, _ = harmonise_tandem_speeds(example_case())
    results = sequence(case, base_results(case), case.settings.pacing)
    fig = gantt_figure(case, results)

    found_passaggio = False
    found_avvolgimento = False
    blocked_colors: list[str] = []
    working_colors: list[str] = []
    for trace in fig.data:
        hover = list(trace.hovertext or [])
        if any("passaggio (mandrino non assegnato)" in str(h) for h in hover):
            found_passaggio = True
            blocked_colors.append(str(trace.marker.color))
        if any("avvolgimento" in str(h) for h in hover):
            found_avvolgimento = True
            working_colors.append(str(trace.marker.color))

    assert found_passaggio
    assert found_avvolgimento
    assert any("0.4" in c and "rgba" in c for c in blocked_colors)
    assert working_colors
    assert all("0.4" not in c for c in working_colors)
