"""Checks that the web application starts and renders without exceptions.

`streamlit run` executes the file as a standalone script, with no package
context: in that mode a relative import fails with "attempted relative import
with no known parent package", and the error **is not visible by probing the
port**, because the server still answers 200 and the message only shows up in
the browser. These tests reproduce that very same start-up mode.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import hsmpace

SCRIPT = Path(hsmpace.__file__).parent / "app" / "streamlit_app.py"


@pytest.fixture(scope="module")
def app() -> AppTest:
    at = AppTest.from_file(str(SCRIPT), default_timeout=180)
    at.run()
    return at


def test_the_app_starts_without_exceptions(app: AppTest):
    assert not app.exception, [e.value for e in app.exception]


def test_the_summary_metrics_are_present(app: AppTest):
    labels = {m.label for m in app.metric}
    assert {
        "Minimum gap",
        "Outcome",
        "Minimum feasible pacing",
        "Margin on the pacing",
        "Water over the sequence",
        "Electrical energy over the sequence",
    } <= labels


def test_the_main_charts_are_drawn(app: AppTest):
    # space-time, gap, pacing, Gantt, water rate, power rate, peak versus pacing
    assert len(app.get("plotly_chart")) >= 7


def _consumer_table(at: AppTest):
    """The per-consumer table of the utilities block."""
    return next(
        d.value for d in at.dataframe if {"consumer", "peak rate"} <= set(d.value.columns)
    )


def _scan_table(at: AppTest):
    """The table behind the peak versus pacing chart."""
    return next(d.value for d in at.dataframe if "pieces in the regime" in d.value.columns)


def _minimum_pacing(at: AppTest) -> float:
    """The "Minimum feasible pacing" metric, shown rounded to the second."""
    shown = next(m for m in at.metric if m.label == "Minimum feasible pacing").value
    return float(shown.split()[0])


def _number_input(at: AppTest, label: str):
    return next(n for n in at.number_input if n.label == label)


def test_the_utilities_show_the_consumers_under_their_labels(app: AppTest):
    table = _consumer_table(app)
    names = list(table["consumer"])
    assert "On-board descaler" in names
    assert "R1 main drive" in names and "Edger E1 drive" in names
    assert "Primary descaler" in names, "an empty label keeps the Layout label"
    assert "Roughing stand R1" not in names
    merged = table[table["consumer"] == "On-board descaler"].iloc[0]
    assert merged["equipment"] == "R1, R2"
    assert merged["rate unit"] == "m³/h"

    draws = next(
        d.value for d in app.dataframe if {"piece", "consumer", "when"} <= set(d.value.columns)
    )
    on_r1 = set(draws[draws["equipment"] == "R1"]["consumer"])
    assert on_r1 == {"On-board descaler", "R1 main drive", "Edger E1 drive"}


def test_the_peak_study_starts_at_the_minimum_feasible_pacing(app: AppTest):
    assert "Peak simultaneous consumption versus pacing" in [s.value for s in app.subheader]
    upper = _number_input(app, "Upper bound of the scan [s]")
    points = _number_input(app, "Points in the scan")
    # defaults: pacing_scan_max_s and pacing_scan_steps of the example workbook
    assert upper.value == 300.0
    assert points.value == 106

    scan = _scan_table(app)
    assert len(scan) == 106
    assert scan["pacing [s]"].iloc[0] == pytest.approx(_minimum_pacing(app), abs=0.6)
    assert scan["pacing [s]"].iloc[-1] == 300.0
    assert {"peak water [m³/h]", "peak power [kW]"} <= set(scan.columns)
    assert scan["peak water [m³/h]"].iloc[0] > scan["peak water [m³/h]"].iloc[-1]
    assert "On-board descaler" in scan["water consumers at the peak"].iloc[0]


def test_the_peak_study_bounds_are_adjustable():
    at = AppTest.from_file(str(SCRIPT), default_timeout=180)
    at.run()
    _number_input(at, "Upper bound of the scan [s]").set_value(200.0).run()
    _number_input(at, "Points in the scan").set_value(24).run()
    assert not at.exception, [e.value for e in at.exception]
    scan = _scan_table(at)
    assert len(scan) == 24
    assert scan["pacing [s]"].iloc[-1] == 200.0

    _number_input(at, "Upper bound of the scan [s]").set_value(50.0).run()
    assert not at.exception, [e.value for e in at.exception]
    assert any("single point" in w.value for w in at.warning)
    assert len(_scan_table(at)) == 1


def test_the_peak_study_follows_the_scenario():
    at = AppTest.from_file(str(SCRIPT), default_timeout=180)
    at.run()
    before = _scan_table(at)["pacing [s]"].iloc[0]

    at.sidebar.selectbox[0].select("P2").run()
    assert not at.exception, [e.value for e in at.exception]
    after = _scan_table(at)["pacing [s]"].iloc[0]
    assert after == pytest.approx(_minimum_pacing(at), abs=0.6)
    assert after != before, "the scan starts at the minimum pacing of the chosen product"


def test_a_tight_pacing_produces_a_violation():
    at = AppTest.from_file(str(SCRIPT), default_timeout=180)
    at.run()
    at.sidebar.slider[0].set_value(75.0).run()
    assert not at.exception, [e.value for e in at.exception]
    outcome = next(m for m in at.metric if m.label == "Outcome")
    assert outcome.value == "violation"


def _piece_table(at: AppTest):
    """The "Piece assignment" table of the Data and checks tab."""
    return next(
        d.value for d in at.dataframe if {"piece", "product", "coiler"} <= set(d.value.columns)
    )


def test_the_product_selector_defaults_to_the_workbook_sequence(app: AppTest):
    selector = app.sidebar.selectbox[0]
    assert selector.label == "Product"
    assert selector.options[0] == "Workbook sequence"
    assert [o.split(" — ")[0] for o in selector.options[1:]] == ["P1", "P2"]
    assert selector.value is None
    # piece_products of the example workbook is P1,P2,P1
    assert list(_piece_table(app)["product"]) == ["P1", "P2", "P1"]


def test_choosing_a_product_runs_every_piece_with_it():
    at = AppTest.from_file(str(SCRIPT), default_timeout=180)
    at.run()
    before = next(m for m in at.metric if m.label == "Minimum feasible pacing").value

    at.sidebar.selectbox[0].select("P2").run()
    assert not at.exception, [e.value for e in at.exception]
    table = _piece_table(at)
    assert list(table["product"]) == ["P2", "P2", "P2"]
    assert list(table["coiler"]) == ["DC1", "DC2", "DC3"]
    after = next(m for m in at.metric if m.label == "Minimum feasible pacing").value
    assert after != before, "the studies must follow the chosen product"

    pieces = next(s for s in at.sidebar.slider if s.label == "Pieces in sequence")
    pieces.set_value(5).run()
    assert list(_piece_table(at)["product"]) == ["P2"] * 5

    at.sidebar.selectbox[0].select(None).run()
    assert list(_piece_table(at)["product"]) == ["P1", "P2", "P1", "P1", "P2"]


def test_the_scenario_products_follow_the_workbook_unless_one_is_chosen():
    from hsmpace.app.streamlit_app import _piece_products

    assert _piece_products(("P1", "P2", "P1"), 5, None) == ("P1", "P2", "P1", "P1", "P2")
    assert _piece_products(("P1", "P2", "P1"), 2, None) == ("P1", "P2")
    # an empty piece_products cell stays empty: the model repeats the first product
    assert _piece_products((), 4, None) == ()
    assert _piece_products(("P1", "P2", "P1"), 4, "P2") == ("P2",) * 4
    assert _piece_products((), 3, "P7") == ("P7",) * 3


def _example_workbook_without_coiler_pattern(tmp_path) -> bytes:
    from dataclasses import replace

    from hsmpace.example import example_case
    from hsmpace.io.excel import write_case

    case = example_case()
    case = replace(case, settings=replace(case.settings, coiler_pattern=()))
    return write_case(case, tmp_path / "no_pattern.xlsx").read_bytes()


def test_a_workbook_without_a_coiler_pattern_loads_with_every_coiler(tmp_path):
    from hsmpace.app.streamlit_app import _load_from_bytes

    payload = _example_workbook_without_coiler_pattern(tmp_path)
    case, _deviations, base = _load_from_bytes(payload, "no_pattern.xlsx")
    assert case.settings.coiler_pattern == ()
    assert {coiler for _product, coiler in base} == {"DC1", "DC2", "DC3"}
    assert {product for product, _coiler in base} == {"P1", "P2"}


def test_the_app_notes_the_default_coiler_cycle(app: AppTest, tmp_path):
    def assignment(at: AppTest) -> str:
        return next(c.value for c in at.caption if c.value.startswith("Coiler assignment"))

    note = (
        "coiler_pattern is empty: all coilers are used in turn, in Layout order "
        "(DC1, DC2, DC3)."
    )
    assert "repeating cycle from the workbook" in assignment(app)
    assert note not in [i.value for i in app.info]

    at = AppTest.from_file(str(SCRIPT), default_timeout=180)
    at.run()
    uploader = at.sidebar.get("file_uploader")
    if not uploader or not hasattr(uploader[0], "set_value"):
        pytest.skip("this Streamlit cannot upload a file in AppTest")
    payload = _example_workbook_without_coiler_pattern(tmp_path)
    uploader[0].set_value(("no_pattern.xlsx", payload, "application/octet-stream")).run()

    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    assert "Coiler assignment (default cycle): #1→DC1, #2→DC2, #3→DC3." in assignment(at)
    assert note in [i.value for i in at.info]
    assert list(_piece_table(at)["coiler"]) == ["DC1", "DC2", "DC3"]


def test_xml_is_mapped_to_a_workbook_without_simulating():
    from hsmpace.app.streamlit_app import _workbook_from_xml_bytes

    xml = Path(__file__).parent / "data" / "troll_cbx.xml"
    payload, summary = _workbook_from_xml_bytes(xml.read_bytes(), "troll_cbx.xml")
    assert payload[:2] == b"PK"
    assert summary["n_products"] == 1
    assert any(row["id"] == "CBX" and row["kind"] == "coilbox" for row in summary["equipment"])
    assert any("troll_cbx.xml" in w for w in summary["warnings"])
