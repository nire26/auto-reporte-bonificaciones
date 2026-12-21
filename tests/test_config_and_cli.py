"""Tests para carga de configuración y comandos CLI (--plan, --only-consolidate)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import sys

from openpyxl import load_workbook
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from bonificaciones.cli import main  # noqa: E402
from bonificaciones.config import load_config  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_load_repo_config_reads_url_file() -> None:
    cfg = load_config(REPO_ROOT / "config.yaml")
    assert cfg.url == "https://his.redsalud.cl/trakcare/csp/system.Home.cls#/Workflow"
    assert cfg.fecha_fin_global == date(2026, 11, 30)
    assert cfg.max_meses_por_bloque == 2
    assert [o.nombre for o in cfg.organizaciones] == [
        "R200-Clínica Iquique S.A.",
        "R154-Clínica Regional de Elqui SpA",
        "R552-CLÍNICA MAGALLANES SPA",
    ]


def test_cli_plan_prints_all_15_blocks(capsys) -> None:
    exit_code = main(["--config", str(REPO_ROOT / "config.yaml"), "--plan"])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "Total bloques     : 15 descargas en 3 organizaciones" in captured.out
    assert "R200-Clínica Iquique S.A." in captured.out
    assert "R154-Clínica Regional de Elqui SpA" in captured.out
    assert "R552-CLÍNICA MAGALLANES SPA" in captured.out
    assert "consolidado R200-Clínica Iquique S.A. 30-11-2026.xlsx" in captured.out
    assert "01/05/2025 -> 30/06/2025" in captured.out
    assert "01/11/2026 -> 30/11/2026" in captured.out


def test_cli_only_consolidate_end_to_end(tmp_path: Path) -> None:
    url_file = tmp_path / "url"
    url_file.write_text("https://example.invalid/his\n", encoding="utf-8")

    out_dir = tmp_path / "salida"
    org_name = "R552-CLÍNICA MAGALLANES SPA"
    org_dir = out_dir / org_name
    org_dir.mkdir(parents=True)
    (org_dir / f"bonificaciones_{org_name}_2026-11-01_a_2026-11-30.csv").write_text(
        "Folio;RUT\n99999999999999999999;01234567-8\n", encoding="utf-8"
    )

    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "url": "",
                "url_file": "url",
                "fecha_fin_global": "30/11/2026",
                "max_meses_por_bloque": 2,
                "carpeta_salida": str(out_dir),
                "organizaciones": [
                    {"nombre": org_name, "fecha_inicio": "01/11/2026"}
                ],
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )

    exit_code = main(["--config", str(cfg_path), "--only-consolidate"])
    assert exit_code == 0

    consolidated = out_dir / f"consolidado {org_name} 30-11-2026.xlsx"
    assert consolidated.is_file()
    wb = load_workbook(consolidated)
    values = [list(r) for r in wb.active.iter_rows(values_only=True)]
    wb.close()
    assert values == [["Folio", "RUT"], ["99999999999999999999", "01234567-8"]]
