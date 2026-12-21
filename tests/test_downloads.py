"""Tests para espera de descargas (.crdownload) y renombrado inmediato."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import sys
import threading
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from bonificaciones.date_blocks import DateBlock  # noqa: E402
from bonificaciones.downloads import (  # noqa: E402
    DownloadTimeoutError,
    NoRecordsFoundError,
    move_and_rename_download,
    snapshot_downloads,
    wait_for_new_download,
)


def test_wait_for_new_download_waits_for_crdownload_to_finish(tmp_path: Path) -> None:
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    existing = downloads_dir / "old.xlsx"
    existing.write_bytes(b"old-data")
    before = snapshot_downloads(downloads_dir)

    temp_file = downloads_dir / "reporte.xlsx.crdownload"
    final_file = downloads_dir / "reporte.xlsx"
    temp_file.write_bytes(b"partial")

    def _finish_download() -> None:
        time.sleep(0.35)
        temp_file.rename(final_file)
        final_file.write_bytes(b"complete-xlsx-content")

    worker = threading.Thread(target=_finish_download, daemon=True)
    worker.start()

    result = wait_for_new_download(
        downloads_dir=downloads_dir,
        before_snapshot=before,
        timeout_seconds=3.0,
        stability_seconds=0.15,
        poll_interval=0.05,
    )
    worker.join(timeout=2.0)

    assert result == final_file


def test_wait_for_new_download_abort_check_raises_no_records(tmp_path: Path) -> None:
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    before = snapshot_downloads(downloads_dir)

    with pytest.raises(NoRecordsFoundError, match="Sin registros"):
        wait_for_new_download(
            downloads_dir=downloads_dir,
            before_snapshot=before,
            timeout_seconds=5.0,
            poll_interval=0.05,
            abort_check=lambda: "Sin registros en el período",
        )


def test_wait_for_new_download_times_out(tmp_path: Path) -> None:
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    before = snapshot_downloads(downloads_dir)

    with pytest.raises(DownloadTimeoutError):
        wait_for_new_download(
            downloads_dir=downloads_dir,
            before_snapshot=before,
            timeout_seconds=0.2,
            poll_interval=0.05,
        )


def test_move_and_rename_download(tmp_path: Path) -> None:
    src_file = tmp_path / "ReporteBonificaciones (1).xlsx"
    src_file.write_bytes(b"xlsx-bytes")

    dest_dir = tmp_path / "Reportes_Bonificaciones" / "R200-Clínica Iquique S.A"
    block = DateBlock(start=date(2025, 5, 1), end=date(2025, 6, 30))

    target = move_and_rename_download(src_file, dest_dir, "R200-Clínica Iquique S.A.", block)
    assert not src_file.exists()
    assert target == (
        dest_dir / "bonificaciones_R200-Clínica Iquique S.A._2025-05-01_a_2025-06-30.xlsx"
    )
    assert target.read_bytes() == b"xlsx-bytes"
