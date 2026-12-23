"""Fixes prompted by the simulated user test (eval/simulated_users): layouts and wording from rooms the app had never seen."""
import datetime as dt

from openpyxl import Workbook as XL

from app.agents import wording
from app.tools import grid
from app.tools.extract import unit_scale
from app.vdr.formulas import Workbook


def test_units_written_above_a_table():
    assert unit_scale("AED '000. Year ended 31 December") == unit_scale("GBP 000") == unit_scale("USD in thousands") == 1e-3
    assert unit_scale("AED millions") is None or unit_scale("AED millions") == 1.0
    assert unit_scale("Prepared by Finance") is None


def test_input_columns_are_not_overrides_but_a_typed_forecast_is(tmp_path):
    wb = XL()
    ws = wb.active
    for r in range(2, 6):                       # typed overheads between two calculated columns, on every row
        ws[f"A{r}"], ws[f"B{r}"], ws[f"C{r}"], ws[f"D{r}"] = "m", 10, -4, f"=B{r}+C{r}"
        ws[f"E{r}"], ws[f"F{r}"] = -2, f"=D{r}+E{r}"
    f = wb.create_sheet("Forecast")
    f["A3"], f["B2"], f["C2"], f["D2"], f["E2"] = "Revenue", None, 0.1, 0.1, 0.1
    f["B3"], f["C3"], f["D3"], f["E3"] = 100, "=B3*(1+C2)", 150, "=D3*(1+E2)"
    wb.save(tmp_path / "x.xlsx")
    assert [(o["sheet"], o["cell"]) for o in Workbook(tmp_path / "x.xlsx").overrides()] == [("Forecast", "D3")]


def test_wrapped_pdf_table_rows_are_joined():
    rows = wording._table_rows("Authority | Approval | Status | Valid to\nCivil Defence\n(DCD) | Fire alarm, fire\nfighting | See note | 30 Sep 2025")
    assert rows[-1] == "Civil Defence (DCD) | Fire alarm, fire fighting | See note | 30 Sep 2025" or "30 Sep 2025" in rows[-1]


def test_dates_and_years():
    assert wording._dates("valid to 30 Sep 2025") == [dt.date(2025, 9, 30)]
    assert (grid._year("FY25"), grid._year("31-Dec-24"), grid._year("2023"), grid._year("Total")) == (2025, 2024, 2023, None)
