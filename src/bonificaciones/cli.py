"""Interfaz de línea de comandos para la automatización de Reporte de Bonificaciones."""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Sequence

from .config import AppConfig, load_config
from .consolidator import ConsolidationResult, consolidate_organization
from .date_blocks import (
    DateBlock,
    find_existing_block_file,
    format_plan_table,
    generate_date_blocks,
    org_output_dir,
)

logger = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run.py",
        description=(
            "Automatiza en Google Chrome la descarga del Reporte de Bonificaciones "
            "desde el portal HIS y consolida los archivos por organización sin notación científica."
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("config.yaml"),
        help="Ruta al archivo de configuración YAML (default: config.yaml).",
    )
    parser.add_argument(
        "--plan",
        "--dry-run",
        dest="plan_only",
        action="store_true",
        help="Muestra el plan completo con los bloques de fechas calculados y termina.",
    )
    parser.add_argument(
        "--only-consolidate",
        action="store_true",
        help="Omite las descargas y solo consolida los archivos ya descargados.",
    )
    parser.add_argument(
        "--org",
        dest="orgs",
        action="append",
        help="Filtra la ejecución a una organización específica (puede repetirse).",
    )
    parser.add_argument(
        "--cdp-url",
        type=str,
        default=None,
        help="Conecta a un Google Chrome ya abierto en esta URL CDP (ej. http://127.0.0.1:9222).",
    )
    parser.add_argument(
        "--downloads-dir",
        type=Path,
        default=None,
        help="Sobrescribe la carpeta de Descargas de Chrome.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Sobrescribe la carpeta de salida (default: Reportes_Bonificaciones).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Vuelve a descargar bloques aunque ya exista el archivo en la carpeta de salida.",
    )
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="No solicita confirmación interactiva tras mostrar el plan.",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Activa logs de depuración.",
    )
    return parser


def _configure_logging(verbose: bool, log_file: Path | None) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))

    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
        force=True,
    )


def _apply_overrides(config: AppConfig, args: argparse.Namespace) -> AppConfig:
    updated = config
    if args.orgs:
        wanted = {name.strip().lower() for name in args.orgs}
        selected = tuple(o for o in config.organizaciones if o.nombre.lower() in wanted)
        if not selected:
            available = ", ".join(o.nombre for o in config.organizaciones)
            raise ValueError(
                f"Ninguna organización coincidió con --org {args.orgs}. Disponibles: {available}"
            )
        updated = replace(updated, organizaciones=selected)

    if args.cdp_url:
        updated = replace(
            updated,
            navegador=replace(updated.navegador, modo="cdp", cdp_url=args.cdp_url.strip()),
        )

    if args.downloads_dir:
        updated = replace(
            updated, carpeta_descargas=args.downloads_dir.expanduser().resolve()
        )

    if args.output_dir:
        updated = replace(updated, carpeta_salida=args.output_dir.expanduser().resolve())

    return updated


def _confirm_plan() -> bool:
    try:
        answer = input("¿Confirmas el plan para iniciar la ejecución? [s/N]: ").strip().lower()
    except EOFError:
        return False
    return answer in {"s", "si", "sí", "y", "yes"}


def _print_summary(
    downloaded: int,
    skipped: int,
    no_records: list[str],
    failed: list[str],
    consolidations: list[ConsolidationResult],
) -> None:
    print("\n" + "=" * 78)
    print("RESUMEN FINAL")
    print("=" * 78)
    print(f"Bloques descargados : {downloaded}")
    print(f"Bloques ya existían : {skipped}")
    print(f"Bloques sin datos   : {len(no_records)}")
    print(f"Bloques con error   : {len(failed)}")

    if no_records:
        print("\nBloques sin registros:")
        for item in no_records:
            print(f"  - {item}")

    if failed:
        print("\nBloques con error:")
        for item in failed:
            print(f"  - {item}")

    print("\nArchivos consolidados:")
    for res in consolidations:
        if res.output_path is not None:
            print(
                f"  - {res.org_name}: {res.output_path} "
                f"({res.files_merged} archivo(s), {res.total_data_rows} filas)"
            )
        else:
            print(f"  - {res.org_name}: sin archivos para consolidar")
    print("=" * 78)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    config = load_config(args.config)
    config = _apply_overrides(config, args)

    blocks_by_org: dict[str, list[DateBlock]] = {
        org.nombre: generate_date_blocks(
            org.fecha_inicio, config.fecha_fin_global, config.max_meses_por_bloque
        )
        for org in config.organizaciones
    }

    plan_text = format_plan_table(config, blocks_by_org)
    print(plan_text)

    if args.plan_only:
        return 0

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = config.carpeta_salida / "logs" / f"ejecucion_{timestamp}.log"
    _configure_logging(args.verbose, log_file)
    logger.info("Log de ejecución: %s", log_file)

    if not args.only_consolidate and not args.yes:
        if not _confirm_plan():
            print("Ejecución cancelada por el usuario.")
            return 0

    downloaded_count = 0
    skipped_count = 0
    no_records: list[str] = []
    failed: list[str] = []
    consolidations: list[ConsolidationResult] = []

    if args.only_consolidate:
        for org in config.organizaciones:
            dest_dir = org_output_dir(config.carpeta_salida, org.nombre)
            res = consolidate_organization(
                org.nombre, dest_dir, config.carpeta_salida, config.fecha_fin_global
            )
            consolidations.append(res)
        _print_summary(downloaded_count, skipped_count, no_records, failed, consolidations)
        return 0

    from .portal import TrakCareAutomation

    with TrakCareAutomation(config) as portal:
        portal.wait_for_session_ready()
        portal.navigate_initial_menu()

        for org in config.organizaciones:
            blocks = blocks_by_org[org.nombre]
            dest_dir = org_output_dir(config.carpeta_salida, org.nombre)
            dest_dir.mkdir(parents=True, exist_ok=True)
            logger.info(
                "=== Iniciando organización: %s (%d bloques) ===",
                org.nombre,
                len(blocks),
            )

            for idx, block in enumerate(blocks, start=1):
                if not args.force:
                    existing = find_existing_block_file(dest_dir, org.nombre, block)
                    if existing is not None:
                        logger.info(
                            "[%d/%d] Ya existe, omitiendo: %s",
                            idx,
                            len(blocks),
                            existing.name,
                        )
                        skipped_count += 1
                        continue

                result = portal.download_block_with_retry(org.nombre, block, dest_dir)
                label = f"{org.nombre} ({block.start_his} -> {block.end_his})"
                if result.status == "downloaded":
                    downloaded_count += 1
                elif result.status == "no_records":
                    no_records.append(f"{label}: {result.message}")
                else:
                    failed.append(f"{label}: {result.message}")

            # Fase C: consolidar al finalizar las descargas de cada organización.
            res = consolidate_organization(
                org.nombre, dest_dir, config.carpeta_salida, config.fecha_fin_global
            )
            consolidations.append(res)

    _print_summary(downloaded_count, skipped_count, no_records, failed, consolidations)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
