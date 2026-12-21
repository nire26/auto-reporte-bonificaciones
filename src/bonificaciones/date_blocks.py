"""Cálculo de bloques de fechas y helpers de nombres de archivo/carpeta."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .config import AppConfig

ILLEGAL_PATH_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
TEMP_EXTENSIONS = {".crdownload", ".tmp", ".part", ".opdownload"}


@dataclass(frozen=True)
class DateBlock:
    """Representa un bloque inclusivo [start, end] de fechas."""

    start: date
    end: date

    @property
    def start_his(self) -> str:
        return format_date_dmy(self.start)

    @property
    def end_his(self) -> str:
        return format_date_dmy(self.end)

    @property
    def start_iso(self) -> str:
        return self.start.strftime("%Y-%m-%d")

    @property
    def end_iso(self) -> str:
        return self.end.strftime("%Y-%m-%d")


def parse_date_dmy(value: str) -> date:
    """Parsea una fecha en formato estricto dd/mm/aaaa."""
    text = value.strip()
    try:
        return datetime.strptime(text, "%d/%m/%Y").date()
    except ValueError as exc:
        raise ValueError(
            f"Formato de fecha inválido: '{value}'. Se requiere dd/mm/aaaa."
        ) from exc


def format_date_dmy(d: date) -> str:
    """Formatea una fecha como dd/mm/aaaa para los campos del portal HIS."""
    return d.strftime("%d/%m/%Y")


def format_date_filename(d: date) -> str:
    """Formatea una fecha como dd-mm-aaaa para nombres de archivo consolidados."""
    return d.strftime("%d-%m-%Y")


def add_months(d: date, months: int) -> date:
    """Suma meses calendario ajustando el día al último día válido del mes destino."""
    total_months = (d.month - 1) + months
    target_year = d.year + total_months // 12
    target_month = total_months % 12 + 1
    last_day = calendar.monthrange(target_year, target_month)[1]
    return date(target_year, target_month, min(d.day, last_day))


def generate_date_blocks(
    start_date: date, end_date: date, max_months: int = 2
) -> list[DateBlock]:
    """Divide [start_date, end_date] en bloques consecutivos sin solapar ni dejar huecos."""
    if start_date > end_date:
        raise ValueError(
            f"La fecha inicial ({format_date_dmy(start_date)}) no puede ser "
            f"posterior a la fecha final ({format_date_dmy(end_date)})."
        )
    if max_months < 1:
        raise ValueError(f"max_months debe ser >= 1, se recibió {max_months}.")

    blocks: list[DateBlock] = []
    current = start_date
    while current <= end_date:
        next_start = add_months(current, max_months)
        block_end = min(next_start - timedelta(days=1), end_date)
        blocks.append(DateBlock(start=current, end=block_end))
        current = block_end + timedelta(days=1)

    return blocks


def sanitize_filename_part(text: str) -> str:
    """Reemplaza únicamente caracteres inválidos para nombres de archivo."""
    return ILLEGAL_PATH_CHARS_RE.sub("_", text).strip()


def sanitize_dir_name(org_name: str) -> str:
    """Sanitiza el nombre de subcarpeta (compatibilidad Windows/NTFS: sin punto final)."""
    cleaned = sanitize_filename_part(org_name)
    cleaned = cleaned.rstrip(". ")
    return cleaned or "organizacion"


def org_output_dir(base_output_dir: Path, org_name: str) -> Path:
    """Ruta de la subcarpeta donde se almacenan los bloques de una organización."""
    return base_output_dir / sanitize_dir_name(org_name)


def block_filename(org_name: str, block: DateBlock, extension: str) -> str:
    """Genera: bonificaciones_[Organizacion]_[AAAA-MM-DD]_a_[AAAA-MM-DD].[extension]."""
    org_safe = sanitize_filename_part(org_name)
    ext = extension.lstrip(".").strip() or "dat"
    return f"bonificaciones_{org_safe}_{block.start_iso}_a_{block.end_iso}.{ext}"


def consolidated_filename(org_name: str, end_date: date) -> str:
    """Genera: consolidado [nombre organizacion] [dd-mm-aaaa].xlsx."""
    org_safe = sanitize_filename_part(org_name)
    return f"consolidado {org_safe} {format_date_filename(end_date)}.xlsx"


def find_existing_block_file(
    org_dir: Path, org_name: str, block: DateBlock
) -> Path | None:
    """Busca un archivo ya descargado para el bloque dado (ignorando temporales)."""
    if not org_dir.is_dir():
        return None
    org_safe = sanitize_filename_part(org_name)
    prefix = f"bonificaciones_{org_safe}_{block.start_iso}_a_{block.end_iso}."
    for entry in sorted(org_dir.iterdir()):
        if not entry.is_file():
            continue
        if entry.suffix.lower() in TEMP_EXTENSIONS:
            continue
        if entry.name.startswith(prefix):
            return entry
    return None


def format_plan_table(
    config: AppConfig, blocks_by_org: dict[str, list[DateBlock]]
) -> str:
    """Construye un resumen legible en español del plan completo de descargas."""
    total_blocks = sum(len(blocks) for blocks in blocks_by_org.values())
    lines: list[str] = [
        "=" * 78,
        "PLAN DE DESCARGA Y CONSOLIDACIÓN - REPORTE DE BONIFICACIONES",
        "=" * 78,
        f"Portal HIS        : {config.url}",
        f"Fecha fin global  : {format_date_dmy(config.fecha_fin_global)}",
        f"Tamaño de bloque  : máximo {config.max_meses_por_bloque} meses calendario",
        f"Carpeta descargas : {config.carpeta_descargas}",
        f"Carpeta salida    : {config.carpeta_salida}",
        f"Modo navegador    : {config.navegador.modo}"
        + (f" ({config.navegador.cdp_url})" if config.navegador.modo == "cdp" else ""),
        f"Total bloques     : {total_blocks} descargas en {len(blocks_by_org)} organizaciones",
        "",
    ]

    for org in config.organizaciones:
        blocks = blocks_by_org.get(org.nombre)
        if blocks is None:
            continue
        lines.append(
            f"Organización: {org.nombre} "
            f"({format_date_dmy(org.fecha_inicio)} -> {format_date_dmy(config.fecha_fin_global)}) "
            f"[{len(blocks)} bloque{'s' if len(blocks) != 1 else ''}]"
        )
        lines.append(f"  Subcarpeta : {org_output_dir(config.carpeta_salida, org.nombre)}")
        lines.append(
            f"  Consolidado: {consolidated_filename(org.nombre, config.fecha_fin_global)}"
        )
        for idx, blk in enumerate(blocks, start=1):
            fname = block_filename(org.nombre, blk, "[ext]")
            lines.append(
                f"  {idx:>2}. {blk.start_his} -> {blk.end_his}  |  {fname}"
            )
        lines.append("")

    lines.append("=" * 78)
    return "\n".join(lines)
