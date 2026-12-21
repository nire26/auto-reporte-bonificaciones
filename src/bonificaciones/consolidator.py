"""Consolidación de reportes por organización evitando notación científica."""

from __future__ import annotations

import csv
import io
import logging
import math
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell

from .date_blocks import TEMP_EXTENSIONS, consolidated_filename, sanitize_filename_part

logger = logging.getLogger(__name__)

_ZIP_MAGIC = b"PK\x03\x04"
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_HTML_HINT_RE = re.compile(r"^\s*(?:<!doctype\s+html|<html\b|<table\b|<head\b|<meta\b)", re.IGNORECASE)


@dataclass(frozen=True)
class ConsolidationResult:
    org_name: str
    output_path: Path | None
    files_merged: int
    total_data_rows: int
    skipped_empty_files: int


def format_value_as_text(val: Any) -> str:
    """Convierte cualquier valor a texto exacto sin usar notación científica."""
    if val is None:
        return ""
    if isinstance(val, str):
        return val
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return ""
        dec = Decimal(str(val))
        if dec == 0:
            return "0"
        if val.is_integer():
            return format(dec, ".0f")
        text = format(dec, "f").rstrip("0").rstrip(".")
        return "0" if text in {"", "-0"} else text
    if isinstance(val, Decimal):
        if val.is_nan() or val.is_infinite():
            return ""
        if val == 0:
            return "0"
        text = format(val, "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text in {"", "-0"} else text
    if isinstance(val, datetime):
        if val.hour == 0 and val.minute == 0 and val.second == 0 and val.microsecond == 0:
            return val.strftime("%d/%m/%Y")
        return val.strftime("%d/%m/%Y %H:%M:%S")
    if isinstance(val, date):
        return val.strftime("%d/%m/%Y")
    return str(val)


def _detect_file_kind(path: Path) -> str:
    """Detecta el formato real del archivo inspeccionando sus primeros bytes."""
    with path.open("rb") as fh:
        head = fh.read(2048)

    if head.startswith(_ZIP_MAGIC):
        return "xlsx"
    if head.startswith(_OLE2_MAGIC):
        return "xls_biff"

    sample_text = head.decode("utf-8", errors="ignore").lstrip("\ufeff")
    if _HTML_HINT_RE.match(sample_text):
        return "html"
    if sample_text.startswith("<?xml") and any(
        tag in sample_text for tag in ("Workbook", "Worksheet", "urn:schemas-microsoft-com:office:spreadsheet")
    ):
        return "xml_spreadsheet"
    if "<table" in sample_text.lower() and "<tr" in sample_text.lower():
        return "html"

    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        return "xlsx"
    if suffix == ".xls":
        return "xls_biff"
    return "csv"


def _decode_text_file(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _detect_csv_delimiter(sample: str) -> str:
    lines = [line for line in sample.splitlines()[:20] if line.strip()]
    snippet = "\n".join(lines)
    if snippet:
        try:
            dialect = csv.Sniffer().sniff(snippet, delimiters=";\t,|")
            return dialect.delimiter
        except csv.Error:
            pass
    counts = {delim: snippet.count(delim) for delim in (";", "\t", ",")}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ";"


def _read_csv(path: Path) -> list[list[str]]:
    text = _decode_text_file(path)
    if not text.strip():
        return []
    delimiter = _detect_csv_delimiter(text)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    return [[str(cell) for cell in row] for row in reader]


def _read_xlsx(path: Path) -> list[list[str]]:
    wb = load_workbook(filename=path, read_only=True, data_only=True)
    try:
        ws = wb.active
        rows: list[list[str]] = []
        for row in ws.iter_rows(values_only=True):
            rows.append([format_value_as_text(cell) for cell in row])
        return rows
    finally:
        wb.close()


def _read_xls_biff(path: Path) -> list[list[str]]:
    try:
        import xlrd
    except ImportError as exc:
        raise RuntimeError(
            "Se requiere la librería 'xlrd' para leer archivos .xls binarios. "
            "Instala dependencias con: pip install -r requirements.txt"
        ) from exc

    book = xlrd.open_workbook(filename=str(path))
    sheet = book.sheet_by_index(0)
    rows: list[list[str]] = []
    for row_idx in range(sheet.nrows):
        row_values: list[str] = []
        for col_idx in range(sheet.ncols):
            cell = sheet.cell(row_idx, col_idx)
            if cell.ctype == xlrd.XL_CELL_EMPTY or cell.ctype == xlrd.XL_CELL_BLANK:
                row_values.append("")
            elif cell.ctype == xlrd.XL_CELL_DATE:
                dt = xlrd.xldate_as_datetime(cell.value, book.datemode)
                row_values.append(format_value_as_text(dt))
            elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                row_values.append("TRUE" if cell.value else "FALSE")
            elif cell.ctype == xlrd.XL_CELL_NUMBER:
                row_values.append(format_value_as_text(cell.value))
            else:
                row_values.append(str(cell.value))
        rows.append(row_values)
    return rows


class _HtmlTableParser(HTMLParser):
    """Extrae filas y celdas de tablas HTML preservando texto literal."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._current_row: list[str] | None = None
        self._in_cell = False
        self._cell_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "tr":
            self._current_row = []
        elif t in {"td", "th"} and self._current_row is not None:
            self._in_cell = True
            self._cell_parts = []
        elif t == "br" and self._in_cell:
            self._cell_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"td", "th"} and self._in_cell and self._current_row is not None:
            text = "".join(self._cell_parts).strip()
            self._current_row.append(text)
            self._in_cell = False
            self._cell_parts = []
        elif t == "tr" and self._current_row is not None:
            if any(cell != "" for cell in self._current_row):
                self.rows.append(self._current_row)
            self._current_row = None


def _read_html_table(path: Path) -> list[list[str]]:
    text = _decode_text_file(path)
    parser = _HtmlTableParser()
    parser.feed(text)
    parser.close()
    return parser.rows


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _read_xml_spreadsheet(path: Path) -> list[list[str]]:
    text = _decode_text_file(path)
    root = ET.fromstring(text)
    rows: list[list[str]] = []

    for elem in root.iter():
        if _local_name(elem.tag) != "Row":
            continue
        row: list[str] = []
        for child in elem:
            if _local_name(child.tag) != "Cell":
                continue
            ss_index: str | None = None
            for attr_key, attr_val in child.attrib.items():
                if _local_name(attr_key) == "Index":
                    ss_index = attr_val
                    break
            if ss_index is not None:
                try:
                    target_idx = int(ss_index) - 1
                    while len(row) < target_idx:
                        row.append("")
                except ValueError:
                    pass

            cell_text = ""
            for data_elem in child:
                if _local_name(data_elem.tag) == "Data":
                    cell_text = "".join(data_elem.itertext())
                    break
            row.append(cell_text)
        rows.append(row)

    return rows


def _trim_empty_rows(rows: list[list[str]]) -> list[list[str]]:
    """Elimina filas completamente vacías al inicio y al final."""
    start = 0
    end = len(rows)
    while start < end and all(c.strip() == "" for c in rows[start]):
        start += 1
    while end > start and all(c.strip() == "" for c in rows[end - 1]):
        end -= 1
    return rows[start:end]


def read_report_rows(path: Path) -> list[list[str]]:
    """Lee un archivo de reporte de bonificaciones devolviendo todas las celdas como texto."""
    kind = _detect_file_kind(path)
    if kind == "xlsx":
        rows = _read_xlsx(path)
    elif kind == "xls_biff":
        rows = _read_xls_biff(path)
    elif kind == "html":
        rows = _read_html_table(path)
    elif kind == "xml_spreadsheet":
        rows = _read_xml_spreadsheet(path)
    else:
        rows = _read_csv(path)
    return _trim_empty_rows(rows)


def _normalize_header(row: list[str]) -> list[str]:
    return [cell.strip().lower() for cell in row]


def list_org_report_files(org_dir: Path, org_name: str | None = None) -> list[Path]:
    """Lista los archivos de bloques descargados en orden cronológico."""
    if not org_dir.is_dir():
        return []
    prefix = f"bonificaciones_{sanitize_filename_part(org_name)}_" if org_name else "bonificaciones_"
    files: list[Path] = []
    for entry in org_dir.iterdir():
        if not entry.is_file():
            continue
        if entry.suffix.lower() in TEMP_EXTENSIONS:
            continue
        if entry.name.lower().startswith("consolidado "):
            continue
        if entry.name.startswith(prefix):
            files.append(entry)
    return sorted(files, key=lambda p: p.name)


def _make_text_cell(ws: Any, value: Any) -> WriteOnlyCell:
    """Crea una celda forzada como texto ('s') con formato '@' (sin notación científica)."""
    text = format_value_as_text(value)
    cell = WriteOnlyCell(ws, value=text)
    # Importante: reasignar data_type después de value para que cadenas como '=1+1'
    # no se interpreten como fórmulas.
    cell.data_type = "s"
    cell.number_format = "@"
    return cell


def _align_row(row: list[str], mapping: list[int] | None, target_len: int) -> list[str]:
    if mapping is not None:
        aligned = [row[idx] if idx < len(row) else "" for idx in mapping]
    else:
        aligned = list(row)
    if len(aligned) < target_len:
        aligned.extend([""] * (target_len - len(aligned)))
    return aligned


def consolidate_organization(
    org_name: str,
    org_dir: Path,
    output_dir: Path,
    end_date: date,
) -> ConsolidationResult:
    """Consolida todos los archivos de una organización en un .xlsx 100% en formato Texto."""
    files = list_org_report_files(org_dir, org_name)
    if not files:
        logger.warning("No hay archivos de bloques para consolidar en '%s'.", org_dir)
        return ConsolidationResult(
            org_name=org_name,
            output_path=None,
            files_merged=0,
            total_data_rows=0,
            skipped_empty_files=0,
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / consolidated_filename(org_name, end_date)

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title="Bonificaciones")

    canonical_header: list[str] | None = None
    canonical_norm: list[str] = []
    files_merged = 0
    total_data_rows = 0
    skipped_empty_files = 0

    for file_path in files:
        rows = read_report_rows(file_path)
        if not rows:
            logger.info("Archivo vacío omitido al consolidar: %s", file_path.name)
            skipped_empty_files += 1
            continue

        file_header = rows[0]
        data_rows = rows[1:]
        col_mapping: list[int] | None = None

        if canonical_header is None:
            canonical_header = file_header
            canonical_norm = _normalize_header(file_header)
            ws.append([_make_text_cell(ws, cell) for cell in canonical_header])
        else:
            file_norm = _normalize_header(file_header)
            if file_norm == canonical_norm:
                pass
            elif len(file_norm) == len(canonical_norm) and set(file_norm) == set(canonical_norm) and len(set(file_norm)) == len(file_norm):
                index_by_name = {name: idx for idx, name in enumerate(file_norm)}
                col_mapping = [index_by_name[name] for name in canonical_norm]
                logger.info(
                    "Reordenando columnas en '%s' para coincidir con el encabezado principal.",
                    file_path.name,
                )
            else:
                logger.warning(
                    "El encabezado de '%s' difiere del principal; se anexan filas respetando orden.",
                    file_path.name,
                )

        target_len = len(canonical_header)
        for data_row in data_rows:
            if all(cell.strip() == "" for cell in data_row):
                continue
            aligned = _align_row(data_row, col_mapping, target_len)
            ws.append([_make_text_cell(ws, cell) for cell in aligned])
            total_data_rows += 1

        files_merged += 1

    if canonical_header is None:
        wb.close()
        logger.warning(
            "Todos los archivos de '%s' estaban vacíos; no se generó consolidado.", org_name
        )
        return ConsolidationResult(
            org_name=org_name,
            output_path=None,
            files_merged=0,
            total_data_rows=0,
            skipped_empty_files=skipped_empty_files,
        )

    wb.save(output_path)
    wb.close()
    logger.info(
        "Consolidado generado: %s (%d archivo(s), %d filas de datos).",
        output_path,
        files_merged,
        total_data_rows,
    )
    return ConsolidationResult(
        org_name=org_name,
        output_path=output_path,
        files_merged=files_merged,
        total_data_rows=total_data_rows,
        skipped_empty_files=skipped_empty_files,
    )
