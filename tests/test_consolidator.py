"""Tests para consolidación multi-formato sin notación científica."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import sys
import zipfile

from openpyxl import Workbook, load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from bonificaciones.consolidator import (  # noqa: E402
    consolidate_organization,
    format_value_as_text,
)


def test_format_value_as_text_no_scientific_notation() -> None:
    assert format_value_as_text(1e16) == "10000000000000000"
    assert format_value_as_text(1.23456e12) == "1234560000000"
    assert format_value_as_text(12345678901234567890) == "12345678901234567890"
    assert format_value_as_text(0.000001) == "0.000001"
    assert format_value_as_text(-0.0) == "0"
    assert format_value_as_text("000123456") == "000123456"
    assert format_value_as_text("=1+1") == "=1+1"
    assert format_value_as_text(None) == ""
    assert format_value_as_text(date(2026, 11, 30)) == "30/11/2026"


def test_consolidate_mixed_formats_preserves_exact_text(tmp_path: Path) -> None:
    org_name = "R200-Clínica Iquique S.A."
    org_dir = tmp_path / "Reportes_Bonificaciones" / "R200-Clínica Iquique S.A"
    out_dir = tmp_path / "Reportes_Bonificaciones"
    org_dir.mkdir(parents=True)

    # 1. CSV UTF-8-SIG con delimitador ';'
    csv1 = org_dir / f"bonificaciones_{org_name}_2025-05-01_a_2025-06-30.csv"
    csv1.write_text(
        "Folio;Codigo;RUT;Monto;Nota\n"
        "12345678901234567890;000123456;01234567-K;150000;=1+1\n",
        encoding="utf-8-sig",
    )

    # 2. XLSX con float grande (1e16) y string muy largo
    xlsx_path = org_dir / f"bonificaciones_{org_name}_2025-07-01_a_2025-08-31.xlsx"
    wb_in = Workbook()
    ws_in = wb_in.active
    ws_in.append(["Folio", "Codigo", "RUT", "Monto", "Nota"])
    ws_in.append(["999999999999999999", "000987654", "09876543-2", 1e16, "Clinica Iquique"])
    wb_in.save(xlsx_path)
    wb_in.close()

    # 3. Tabla HTML disfrazada de .xls (típico de reportes TrakCare/Excel antiguos)
    html_xls = org_dir / f"bonificaciones_{org_name}_2025-09-01_a_2025-10-31.xls"
    html_xls.write_text(
        "<html><body><table>"
        "<tr><th>Folio</th><th>Codigo</th><th>RUT</th><th>Monto</th><th>Nota</th></tr>"
        "<tr><td>88888888888888888888</td><td>0011223344</td><td>11222333-4</td><td>25000</td><td>HTML</td></tr>"
        "</table></body></html>",
        encoding="cp1252",
    )

    # 4. XML Spreadsheet 2003 disfrazado de .xls con ss:Index
    xml_xls = org_dir / f"bonificaciones_{org_name}_2025-11-01_a_2025-12-31.xls"
    xml_xls.write_text(
        '<?xml version="1.0"?>'
        '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
        'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">'
        '<Worksheet ss:Name="Sheet1"><Table>'
        '<Row><Cell><Data ss:Type="String">Folio</Data></Cell>'
        '<Cell><Data ss:Type="String">Codigo</Data></Cell>'
        '<Cell><Data ss:Type="String">RUT</Data></Cell>'
        '<Cell><Data ss:Type="String">Monto</Data></Cell>'
        '<Cell><Data ss:Type="String">Nota</Data></Cell></Row>'
        '<Row><Cell><Data ss:Type="String">77777777777777777777</Data></Cell>'
        '<Cell><Data ss:Type="String">0000000099</Data></Cell>'
        '<Cell><Data ss:Type="String">05555666-7</Data></Cell>'
        '<Cell ss:Index="5"><Data ss:Type="String">XML</Data></Cell></Row>'
        '</Table></Worksheet></Workbook>',
        encoding="utf-8",
    )

    result = consolidate_organization(org_name, org_dir, out_dir, date(2026, 11, 30))

    assert result.output_path == out_dir / "consolidado R200-Clínica Iquique S.A. 30-11-2026.xlsx"
    assert result.files_merged == 4
    assert result.total_data_rows == 4
    assert result.skipped_empty_files == 0

    wb_out = load_workbook(result.output_path, data_only=False)
    ws_out = wb_out.active
    rows = list(ws_out.iter_rows())
    assert len(rows) == 5  # 1 encabezado + 4 filas de datos

    values = [["" if cell.value is None else cell.value for cell in row] for row in rows]
    assert values == [
        ["Folio", "Codigo", "RUT", "Monto", "Nota"],
        ["12345678901234567890", "000123456", "01234567-K", "150000", "=1+1"],
        ["999999999999999999", "000987654", "09876543-2", "10000000000000000", "Clinica Iquique"],
        ["88888888888888888888", "0011223344", "11222333-4", "25000", "HTML"],
        ["77777777777777777777", "0000000099", "05555666-7", "", "XML"],
    ]

    for row in rows:
        for cell in row:
            assert cell.data_type in {"s", "inlineStr"}, (
                f"Celda {cell.coordinate} no es texto: {cell.data_type}"
            )
            assert cell.number_format == "@", f"Formato incorrecto en {cell.coordinate}: {cell.number_format}"
            if cell.value is not None:
                assert "e+" not in str(cell.value).lower()
    wb_out.close()

    # Verificar también el XML crudo dentro del .xlsx (sin etiquetas de fórmula <f>).
    with zipfile.ZipFile(result.output_path, "r") as zf:
        sheet_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert "<f>" not in sheet_xml
        assert "12345678901234567890" in sheet_xml
        assert "10000000000000000" in sheet_xml
        assert "000123456" in sheet_xml


def test_consolidate_reorders_permuted_headers(tmp_path: Path) -> None:
    org_name = "R552-CLÍNICA MAGALLANES SPA"
    org_dir = tmp_path / org_name
    out_dir = tmp_path
    org_dir.mkdir()

    (org_dir / f"bonificaciones_{org_name}_2026-10-01_a_2026-10-31.csv").write_text(
        "A,B,C\n1,2,3\n", encoding="utf-8"
    )
    (org_dir / f"bonificaciones_{org_name}_2026-11-01_a_2026-11-30.csv").write_text(
        "C,A,B\n6,4,5\n", encoding="utf-8"
    )

    result = consolidate_organization(org_name, org_dir, out_dir, date(2026, 11, 30))
    assert result.files_merged == 2
    assert result.total_data_rows == 2

    wb = load_workbook(result.output_path)
    values = [list(r) for r in wb.active.iter_rows(values_only=True)]
    wb.close()
    assert values == [["A", "B", "C"], ["1", "2", "3"], ["4", "5", "6"]]
