"""Carga y validación de configuración para la automatización de bonificaciones."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from .date_blocks import parse_date_dmy

DEFAULT_NO_RECORDS_PATTERNS = [
    "sin registros",
    "no se encontraron registros",
    "no existen registros",
    "sin datos",
    "no se encontraron datos",
    "no data",
]


@dataclass(frozen=True)
class OrganizationConfig:
    nombre: str
    fecha_inicio: date


@dataclass(frozen=True)
class BrowserConfig:
    modo: str = "persistent"
    cdp_url: str = "http://127.0.0.1:9222"
    channel: str = "chrome"
    user_data_dir: Path = Path(".chrome-profile")
    headless: bool = False


@dataclass(frozen=True)
class TimeoutConfig:
    login_segundos: float = 300.0
    descarga_segundos: float = 600.0
    accion_ms: int = 30000
    estabilidad_archivo_segundos: float = 1.5
    reintentos_por_bloque: int = 1


@dataclass(frozen=True)
class SelectorConfig:
    main_menu: str = '[title="Main Menu"]'
    caja: str | None = None
    expandir_arbol: str | None = None
    reporte_bonificaciones: str | None = None
    organizacion: str | None = None
    fecha_inicio: str | None = None
    fecha_final: str | None = None
    ok: str | None = None
    sin_registros_patrones: tuple[str, ...] = field(
        default_factory=lambda: tuple(DEFAULT_NO_RECORDS_PATTERNS)
    )


@dataclass(frozen=True)
class AppConfig:
    base_dir: Path
    url: str
    fecha_fin_global: date
    max_meses_por_bloque: int
    carpeta_salida: Path
    carpeta_descargas: Path
    organizaciones: tuple[OrganizationConfig, ...]
    navegador: BrowserConfig
    timeouts: TimeoutConfig
    selectores: SelectorConfig


def detect_downloads_dir() -> Path:
    """Detecta la carpeta de Descargas de Chrome en Linux/macOS/Windows."""
    home = Path.home()
    candidates = [home / "Downloads", home / "Descargas"]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return home / "Downloads"


def _resolve_path(base_dir: Path, raw_path: str) -> Path:
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    return path


def _clean_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _resolve_url(base_dir: Path, data: dict[str, Any]) -> str:
    explicit_url = _clean_optional_str(data.get("url"))
    if explicit_url:
        return explicit_url

    url_file_name = _clean_optional_str(data.get("url_file")) or "url"
    url_file = _resolve_path(base_dir, url_file_name)
    if not url_file.is_file():
        raise ValueError(
            f"No se encontró la URL en config.yaml ni en el archivo '{url_file}'."
        )
    content = url_file.read_text(encoding="utf-8").strip()
    first_line = next((line.strip() for line in content.splitlines() if line.strip()), "")
    if not first_line:
        raise ValueError(f"El archivo de URL '{url_file}' está vacío.")
    return first_line


def load_config(config_path: Path | str = "config.yaml") -> AppConfig:
    """Carga y valida config.yaml devolviendo un AppConfig."""
    path = Path(config_path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"No se encontró el archivo de configuración: {path}")

    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    if not isinstance(raw, dict):
        raise ValueError("El archivo de configuración debe ser un objeto YAML válido.")

    base_dir = path.parent
    url = _resolve_url(base_dir, raw)

    fecha_fin_raw = raw.get("fecha_fin_global")
    if not fecha_fin_raw:
        raise ValueError("Falta 'fecha_fin_global' en config.yaml.")
    fecha_fin_global = parse_date_dmy(str(fecha_fin_raw))

    max_meses = int(raw.get("max_meses_por_bloque", 2))
    if max_meses < 1:
        raise ValueError("'max_meses_por_bloque' debe ser >= 1.")

    raw_orgs = raw.get("organizaciones")
    if not isinstance(raw_orgs, list) or not raw_orgs:
        raise ValueError("Debe definir al menos una organización en 'organizaciones'.")

    organizaciones: list[OrganizationConfig] = []
    for idx, item in enumerate(raw_orgs, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Entrada inválida en 'organizaciones' (índice {idx}).")
        nombre = str(item.get("nombre", "")).strip()
        if not nombre:
            raise ValueError(f"Falta 'nombre' en la organización #{idx}.")
        inicio_raw = item.get("fecha_inicio")
        if not inicio_raw:
            raise ValueError(f"Falta 'fecha_inicio' para la organización '{nombre}'.")
        fecha_inicio = parse_date_dmy(str(inicio_raw))
        if fecha_inicio > fecha_fin_global:
            raise ValueError(
                f"La fecha_inicio ({inicio_raw}) de '{nombre}' es posterior a "
                f"fecha_fin_global ({fecha_fin_raw})."
            )
        organizaciones.append(OrganizationConfig(nombre=nombre, fecha_inicio=fecha_inicio))

    salida_raw = _clean_optional_str(raw.get("carpeta_salida")) or "Reportes_Bonificaciones"
    carpeta_salida = _resolve_path(base_dir, salida_raw)

    descargas_raw = _clean_optional_str(raw.get("carpeta_descargas"))
    carpeta_descargas = (
        Path(descargas_raw).expanduser().resolve() if descargas_raw else detect_downloads_dir()
    )

    nav_raw = raw.get("navegador") or {}
    modo = str(nav_raw.get("modo", "persistent")).strip().lower()
    if modo not in {"persistent", "cdp"}:
        raise ValueError(f"navegador.modo inválido: '{modo}'. Use 'persistent' o 'cdp'.")
    user_data_raw = _clean_optional_str(nav_raw.get("user_data_dir")) or ".chrome-profile"
    navegador = BrowserConfig(
        modo=modo,
        cdp_url=str(nav_raw.get("cdp_url", "http://127.0.0.1:9222")).strip(),
        channel=str(nav_raw.get("channel", "chrome")).strip() or "chrome",
        user_data_dir=_resolve_path(base_dir, user_data_raw),
        headless=bool(nav_raw.get("headless", False)),
    )

    t_raw = raw.get("timeouts") or {}
    timeouts = TimeoutConfig(
        login_segundos=float(t_raw.get("login_segundos", 300.0)),
        descarga_segundos=float(t_raw.get("descarga_segundos", 600.0)),
        accion_ms=int(t_raw.get("accion_ms", 30000)),
        estabilidad_archivo_segundos=float(t_raw.get("estabilidad_archivo_segundos", 1.5)),
        reintentos_por_bloque=max(0, int(t_raw.get("reintentos_por_bloque", 1))),
    )

    s_raw = raw.get("selectores") or {}
    patrones_raw = s_raw.get("sin_registros_patrones")
    if isinstance(patrones_raw, list) and patrones_raw:
        patrones = tuple(str(p).strip().lower() for p in patrones_raw if str(p).strip())
    else:
        patrones = tuple(DEFAULT_NO_RECORDS_PATTERNS)

    selectores = SelectorConfig(
        main_menu=_clean_optional_str(s_raw.get("main_menu")) or '[title="Main Menu"]',
        caja=_clean_optional_str(s_raw.get("caja")),
        expandir_arbol=_clean_optional_str(s_raw.get("expandir_arbol")),
        reporte_bonificaciones=_clean_optional_str(s_raw.get("reporte_bonificaciones")),
        organizacion=_clean_optional_str(s_raw.get("organizacion")),
        fecha_inicio=_clean_optional_str(s_raw.get("fecha_inicio")),
        fecha_final=_clean_optional_str(s_raw.get("fecha_final")),
        ok=_clean_optional_str(s_raw.get("ok")),
        sin_registros_patrones=patrones,
    )

    return AppConfig(
        base_dir=base_dir,
        url=url,
        fecha_fin_global=fecha_fin_global,
        max_meses_por_bloque=max_meses,
        carpeta_salida=carpeta_salida,
        carpeta_descargas=carpeta_descargas,
        organizaciones=tuple(organizaciones),
        navegador=navegador,
        timeouts=timeouts,
        selectores=selectores,
    )
