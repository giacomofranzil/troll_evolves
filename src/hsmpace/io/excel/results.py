"""Writing the results to a separate workbook.

The input file always stays read only: results are never written inside the
file the user fills in, to avoid workbooks floating around with new inputs and
stale results.
"""

from __future__ import annotations

import math
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import Reference, ScatterChart, Series
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ...core.analysis import GapAnalysis, mass_balance
from ...core.model import UTILITY_POWER, UTILITY_WATER, Case, MassFlowDeviation
from ...core.simulate import PieceResult
from ...core.studies import MonteCarloResult, PacingPoint, UtilityPeakStudy
from ...core.utilities import analyse_utilities

_HEADER_FILL = PatternFill("solid", fgColor="1F3864")
_HEADER_FONT = Font(color="FFFFFF", bold=True)

# plain ASCII units, as in the rest of the workbook
_RATE_UNITS = {UTILITY_WATER: "m3/h", UTILITY_POWER: "kW"}
_QUANTITY_UNITS = {UTILITY_WATER: "m3", UTILITY_POWER: "kWh"}


def _table(wb: Workbook, title: str, header: list[str], rows: list[list]) -> Worksheet:
    ws = wb.create_sheet(title)
    for col, name in enumerate(header, start=1):
        cell = ws.cell(row=1, column=col, value=name)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col)].width = max(12, min(34, len(name) + 6))
    for r, row in enumerate(rows, start=2):
        for c, value in enumerate(row, start=1):
            ws.cell(row=r, column=c, value=value)
    ws.freeze_panes = "A2"
    return ws


def _utility_peaks(wb: Workbook, study: UtilityPeakStudy) -> None:
    """Peak simultaneous rate versus pacing: the table, then one chart per utility.

    The charts sit on a sheet of their own: next to the table they would cover
    the list of consumers, which is longer than its column.
    """
    units = {u: _RATE_UNITS.get(u, "") for u in study.utilities}
    header = ["pacing [s]", "pieces in the regime"]
    header += [f"peak {u} [{units[u]}]" for u in study.utilities]
    header += [f"{u} consumers at the peak" for u in study.utilities]
    rows = []
    for point in study.points:
        peaks = [point.peak(u) for u in study.utilities]
        rows.append(
            [round(point.pacing, 2), point.n_pieces]
            + [round(peak.rate, 3) for peak in peaks]
            + [
                " + ".join(f"{name} {rate:g}" for name, rate in peak.contributions)
                for peak in peaks
            ]
        )
    ws = _table(wb, "UtilityPeaks", header, rows)
    for i in range(len(study.utilities)):
        ws.column_dimensions[get_column_letter(3 + len(study.utilities) + i)].width = 70

    charts = wb.create_sheet("UtilityPeakCharts")
    last = len(rows) + 1
    for i, utility in enumerate(study.utilities):
        chart = ScatterChart()
        chart.title = f"Peak simultaneous {utility} versus pacing"
        chart.style = 13
        chart.scatterStyle = "lineMarker"
        chart.height = 9
        chart.width = 22
        chart.legend = None
        chart.x_axis.title = "Pacing [s]"
        chart.y_axis.title = f"Peak {utility} [{units[utility]}]"
        chart.x_axis.delete = False
        chart.y_axis.delete = False
        chart.x_axis.scaling.min = float(math.floor(study.points[0].pacing / 10) * 10)
        chart.x_axis.scaling.max = float(math.ceil(study.points[-1].pacing / 10) * 10)
        chart.y_axis.scaling.min = 0.0
        series = Series(
            Reference(ws, min_col=3 + i, min_row=2, max_row=last),
            Reference(ws, min_col=1, min_row=2, max_row=last),
            title=f"peak {utility}",
        )
        series.marker.symbol = "none"
        # straight segments: a smoothed line overshoots at every step of the curve
        series.smooth = False
        chart.series.append(series)
        charts.add_chart(chart, f"A{1 + 19 * i}")


def write_results(
    path: str | Path,
    case: Case,
    results: list[PieceResult],
    analyses: list[GapAnalysis],
    deviations: tuple[MassFlowDeviation, ...] = (),
    curve: list[PacingPoint] | None = None,
    min_pacing: PacingPoint | None = None,
    mc: MonteCarloResult | None = None,
    utility_peaks: UtilityPeakStudy | None = None,
) -> Path:
    path = Path(path)
    wb = Workbook()
    wb.remove(wb.active)

    summary: list[list] = [
        ["Mill", case.info.get("mill_name", "")],
        ["Nominal pacing [s]", case.settings.pacing],
        ["Minimum gap required [m]", case.settings.gap_min],
        ["Pieces simulated", len(results)],
        ["Product sequence", ", ".join(case.piece_products)],
        ["Coiler sequence", ", ".join(cid or "-" for cid in case.piece_coiler_ids)],
    ]
    if analyses:
        worst = min(analyses, key=lambda a: a.min_gap)
        summary += [
            ["Minimum gap of the sequence [m]", round(worst.min_gap, 2)],
            ["Critical pair", f"{worst.front_id} / {worst.rear_id}"],
            ["Critical position [m]", round(worst.critical.x, 1) if worst.critical else ""],
            ["Critical instant [s]", round(worst.critical.t, 1) if worst.critical else ""],
            ["Critical section", worst.critical.section if worst.critical else ""],
            ["Time gap at the critical point [s]", round(worst.headway, 1) if worst.headway else ""],
            ["Outcome", "feasible" if worst.ok else "VIOLATION"],
        ]
    else:
        summary.append(["Outcome", "the pieces never interact"])
    if min_pacing is not None:
        summary += [
            ["Minimum feasible pacing [s]", round(min_pacing.pacing, 1)],
            ["Binding constraint at the minimum pacing", min_pacing.section or min_pacing.equipment],
        ]
    if mc is not None:
        summary += [
            ["Monte Carlo: runs", mc.runs],
            ["Monte Carlo: violations", mc.violations],
            ["Monte Carlo: violation rate [%]", round(100 * mc.violation_rate, 2)],
            ["Monte Carlo: mean gap [m]", round(mc.mean, 2)],
            ["Monte Carlo: 5th percentile gap [m]", round(mc.percentile(0.05), 2)],
        ]
    _table(wb, "Summary", ["Item", "Value"], summary)

    _table(
        wb,
        "Events",
        ["piece", "t [s]", "event", "equipment", "x [m]", "detail"],
        [
            [r.piece_id, round(e.t, 3), e.kind, e.equipment_id, round(e.x, 2), e.detail]
            for r in results
            for e in r.events
        ],
    )

    _table(
        wb,
        "Occupancy",
        ["piece", "equipment", "pass", "in [s]", "out [s]", "duration [s]"],
        [
            [r.piece_id, o.equipment_id, o.pass_no, round(o.t_in, 2), round(o.t_out, 2), round(o.duration, 2)]
            for r in results
            for o in r.occupancy
        ],
    )

    usage = analyse_utilities(case, results)
    if usage.draws:
        _table(
            wb,
            "Utilities",
            [
                "piece",
                "equipment",
                "consumer",
                "utility",
                "when",
                "in [s]",
                "out [s]",
                "duration [s]",
                "rate",
                "quantity",
            ],
            [
                [
                    d.piece_id,
                    d.equipment_id,
                    d.consumer,
                    d.utility,
                    d.when,
                    round(d.t_in, 2),
                    round(d.t_out, 2),
                    round(d.duration, 2),
                    round(d.rate, 3),
                    round(d.quantity, 4),
                ]
                for d in usage.draws
            ]
            + [
                ["TOTAL", "", "", "water", "", "", "", "", "m3", round(usage.water_m3, 4)],
                ["TOTAL", "", "", "power", "", "", "", "", "kWh", round(usage.power_kwh, 4)],
            ],
        )
        _table(
            wb,
            "UtilityConsumers",
            [
                "consumer",
                "utility",
                "equipment",
                "peak rate",
                "rate unit",
                "quantity",
                "quantity unit",
            ],
            [
                [
                    c.consumer,
                    c.utility,
                    ", ".join(c.equipment_ids),
                    round(c.peak, 3),
                    _RATE_UNITS.get(c.utility, ""),
                    round(c.quantity, 4),
                    _QUANTITY_UNITS.get(c.utility, ""),
                ]
                for c in usage.consumers
            ],
        )
    if utility_peaks is not None and not utility_peaks.empty:
        _utility_peaks(wb, utility_peaks)

    _table(
        wb,
        "Gap",
        [
            "front piece",
            "rear piece",
            "minimum gap [m]",
            "t [s]",
            "x [m]",
            "section",
            "equipment",
            "time gap [s]",
            "first violation [s]",
            "outcome",
        ],
        [
            [
                a.front_id,
                a.rear_id,
                round(a.min_gap, 2),
                round(a.critical.t, 2) if a.critical else "",
                round(a.critical.x, 2) if a.critical else "",
                a.critical.section if a.critical else "",
                a.critical.equipment if a.critical else "",
                round(a.headway, 2) if a.headway is not None else "",
                round(a.t_first_violation, 2) if a.t_first_violation is not None else "",
                "ok" if a.ok else "VIOLATION",
            ]
            for a in analyses
        ],
    )

    if curve:
        _table(
            wb,
            "PacingCurve",
            ["pacing [s]", "minimum gap [m]", "feasible", "critical t [s]", "critical x [m]", "section", "pair"],
            [
                [
                    round(p.pacing, 2),
                    round(p.min_gap, 2) if p.min_gap != float("inf") else "no interaction",
                    "yes" if p.feasible else "no",
                    round(p.t_critical, 2) if p.t_critical is not None else "",
                    round(p.x_critical, 2) if p.x_critical is not None else "",
                    p.section,
                    p.pair,
                ]
                for p in curve
            ],
        )

    _table(
        wb,
        "MassBalance",
        ["product", "kinematic length [m]", "geometric length [m]", "deviation [%]", "outcome"],
        [
            [c.piece_id, round(c.length_kinematic, 2), round(c.length_geometric, 2), round(c.error_pct, 4), "ok" if c.ok else "WARNING"]
            for c in mass_balance(results)
        ],
    )

    if deviations:
        _table(
            wb,
            "MassFlowTandem",
            ["product", "pass", "stand", "v entered [m/s]", "v from balance [m/s]", "deviation [%]"],
            [
                [d.product_id, d.pass_no, d.equipment_id, round(d.v_input, 4), round(d.v_massflow, 4), round(d.deviation_pct, 3)]
                for d in deviations
            ],
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path
