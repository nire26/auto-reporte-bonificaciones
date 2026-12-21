"""Tests para cálculo de bloques de fechas y helpers de rutas."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from bonificaciones.date_blocks import (  # noqa: E402
    block_filename,
    consolidated_filename,
    find_existing_block_file,
    generate_date_blocks,
    org_output_dir,
    parse_date_dmy,
    sanitize_dir_name,
)


def _assert_gapless_and_non_overlapping(blocks, start: date, end: date) -> None:
    assert blocks, "Debe existir al menos un bloque"
    assert blocks[0].start == start
    assert blocks[-1].end == end
    for idx, blk in enumerate(blocks):
        assert blk.start <= blk.end
        if idx > 0:
            assert blk.start == blocks[idx - 1].end + timedelta(days=1)


def test_confirmed_plan_iquique_10_blocks() -> None:
    blocks = generate_date_blocks(date(2025, 5, 1), date(2026, 11, 30), max_months=2)
    expected = [
        ("01/05/2025", "30/06/2025"),
        ("01/07/2025", "31/08/2025"),
        ("01/09/2025", "31/10/2025"),
        ("01/11/2025", "31/12/2025"),
        ("01/01/2026", "28/02/2026"),
        ("01/03/2026", "30/04/2026"),
        ("01/05/2026", "30/06/2026"),
        ("01/07/2026", "31/08/2026"),
        ("01/09/2026", "31/10/2026"),
        ("01/11/2026", "30/11/2026"),
    ]
    assert [(b.start_his, b.end_his) for b in blocks] == expected
    _assert_gapless_and_non_overlapping(blocks, date(2025, 5, 1), date(2026, 11, 30))


def test_confirmed_plan_elqui_4_blocks() -> None:
    blocks = generate_date_blocks(date(2026, 4, 1), date(2026, 11, 30), max_months=2)
    expected = [
        ("01/04/2026", "31/05/2026"),
        ("01/06/2026", "31/07/2026"),
        ("01/08/2026", "30/09/2026"),
        ("01/10/2026", "30/11/2026"),
    ]
    assert [(b.start_his, b.end_his) for b in blocks] == expected
    _assert_gapless_and_non_overlapping(blocks, date(2026, 4, 1), date(2026, 11, 30))


def test_confirmed_plan_magallanes_1_block() -> None:
    blocks = generate_date_blocks(date(2026, 11, 1), date(2026, 11, 30), max_months=2)
    assert [(b.start_his, b.end_his) for b in blocks] == [("01/11/2026", "30/11/2026")]
    _assert_gapless_and_non_overlapping(blocks, date(2026, 11, 1), date(2026, 11, 30))


def test_leap_year_and_edge_cases() -> None:
    leap_blocks = generate_date_blocks(date(2024, 1, 1), date(2024, 3, 15), max_months=2)
    assert [(b.start_his, b.end_his) for b in leap_blocks] == [
        ("01/01/2024", "29/02/2024"),
        ("01/03/2024", "15/03/2024"),
    ]
    _assert_gapless_and_non_overlapping(leap_blocks, date(2024, 1, 1), date(2024, 3, 15))

    mid_month = generate_date_blocks(date(2026, 1, 15), date(2026, 5, 20), max_months=2)
    assert [(b.start_his, b.end_his) for b in mid_month] == [
        ("15/01/2026", "14/03/2026"),
        ("15/03/2026", "14/05/2026"),
        ("15/05/2026", "20/05/2026"),
    ]
    _assert_gapless_and_non_overlapping(mid_month, date(2026, 1, 15), date(2026, 5, 20))

    single_day = generate_date_blocks(date(2026, 11, 30), date(2026, 11, 30), max_months=2)
    assert [(b.start_his, b.end_his) for b in single_day] == [("30/11/2026", "30/11/2026")]


def test_invalid_date_inputs() -> None:
    with pytest.raises(ValueError):
        parse_date_dmy("2026-11-30")
    with pytest.raises(ValueError):
        generate_date_blocks(date(2026, 12, 1), date(2026, 11, 30))
    with pytest.raises(ValueError):
        generate_date_blocks(date(2026, 1, 1), date(2026, 2, 1), max_months=0)


def test_names_and_sanitization(tmp_path: Path) -> None:
    org = "R200-Clínica Iquique S.A."
    assert sanitize_dir_name(org) == "R200-Clínica Iquique S.A"
    assert org_output_dir(tmp_path, org) == tmp_path / "R200-Clínica Iquique S.A"
    assert consolidated_filename(org, date(2026, 11, 30)) == (
        "consolidado R200-Clínica Iquique S.A. 30-11-2026.xlsx"
    )

    blk = generate_date_blocks(date(2025, 5, 1), date(2025, 6, 30))[0]
    assert block_filename(org, blk, ".xlsx") == (
        "bonificaciones_R200-Clínica Iquique S.A._2025-05-01_a_2025-06-30.xlsx"
    )

    org_dir = org_output_dir(tmp_path, org)
    org_dir.mkdir(parents=True)
    temp_file = org_dir / block_filename(org, blk, "crdownload")
    temp_file.write_text("partial", encoding="utf-8")
    assert find_existing_block_file(org_dir, org, blk) is None

    final_file = org_dir / block_filename(org, blk, "csv")
    final_file.write_text("ok", encoding="utf-8")
    assert find_existing_block_file(org_dir, org, blk) == final_file
