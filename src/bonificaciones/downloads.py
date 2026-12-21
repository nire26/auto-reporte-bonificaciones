"""Gestión segura de espera, verificación y renombrado de descargas de Chrome."""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Callable

from .date_blocks import TEMP_EXTENSIONS, DateBlock, block_filename


class DownloadTimeoutError(TimeoutError):
    """Se lanza cuando la descarga no finaliza dentro del tiempo configurado."""


class NoRecordsFoundError(RuntimeError):
    """Se lanza cuando el portal informa que el bloque no contiene registros."""


def snapshot_downloads(downloads_dir: Path) -> dict[str, tuple[int, int]]:
    """Registra nombre -> (size, mtime_ns) de los archivos existentes antes de descargar."""
    snapshot: dict[str, tuple[int, int]] = {}
    if not downloads_dir.is_dir():
        return snapshot
    for entry in downloads_dir.iterdir():
        if not entry.is_file():
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        snapshot[entry.name] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


def has_active_temp_downloads(downloads_dir: Path) -> bool:
    """Devuelve True si existe algún archivo temporal de descarga (.crdownload, etc.)."""
    if not downloads_dir.is_dir():
        return False
    for entry in downloads_dir.iterdir():
        if entry.is_file() and entry.suffix.lower() in TEMP_EXTENSIONS:
            return True
    return False


def _pick_candidate(
    downloads_dir: Path, before_snapshot: dict[str, tuple[int, int]]
) -> tuple[Path, tuple[int, int]] | None:
    """Devuelve el archivo nuevo o modificado más reciente que no sea temporal."""
    candidates: list[tuple[int, Path, tuple[int, int]]] = []
    if not downloads_dir.is_dir():
        return None
    for entry in downloads_dir.iterdir():
        if not entry.is_file():
            continue
        if entry.suffix.lower() in TEMP_EXTENSIONS:
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        sig = (stat.st_size, stat.st_mtime_ns)
        if entry.name not in before_snapshot or before_snapshot[entry.name] != sig:
            candidates.append((stat.st_mtime_ns, entry, sig))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, path, sig = candidates[0]
    return path, sig


def wait_for_new_download(
    downloads_dir: Path,
    before_snapshot: dict[str, tuple[int, int]],
    timeout_seconds: float,
    stability_seconds: float = 1.5,
    poll_interval: float = 0.5,
    abort_check: Callable[[], str | None] | None = None,
) -> Path:
    """Espera hasta que aparezca un archivo nuevo completo (sin .crdownload) y estable."""
    deadline = time.monotonic() + timeout_seconds
    stable_path: Path | None = None
    stable_sig: tuple[int, int] | None = None
    stable_since: float | None = None

    while time.monotonic() <= deadline:
        if abort_check is not None:
            reason = abort_check()
            if reason:
                raise NoRecordsFoundError(reason)

        if has_active_temp_downloads(downloads_dir):
            stable_path = None
            stable_sig = None
            stable_since = None
            time.sleep(poll_interval)
            continue

        candidate = _pick_candidate(downloads_dir, before_snapshot)
        if candidate is None:
            stable_path = None
            stable_sig = None
            stable_since = None
            time.sleep(poll_interval)
            continue

        path, sig = candidate
        if sig[0] <= 0:
            stable_path = None
            stable_sig = None
            stable_since = None
            time.sleep(poll_interval)
            continue

        now = time.monotonic()
        if path == stable_path and sig == stable_sig:
            if stable_since is not None and (now - stable_since) >= stability_seconds:
                return path
        else:
            stable_path = path
            stable_sig = sig
            stable_since = now
            if stability_seconds <= 0:
                return path

        time.sleep(poll_interval)

    raise DownloadTimeoutError(
        f"Tiempo de espera agotado ({timeout_seconds:.0f}s) esperando descarga en '{downloads_dir}'."
    )


def move_and_rename_download(
    downloaded_file: Path,
    dest_dir: Path,
    org_name: str,
    block: DateBlock,
) -> Path:
    """Mueve y renombra el archivo descargado al formato estándar dentro de dest_dir."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    ext = downloaded_file.suffix.lstrip(".") or "dat"
    target = dest_dir / block_filename(org_name, block, ext)
    if target.exists():
        target.unlink()
    shutil.move(str(downloaded_file), str(target))
    return target
