"""Automatización reutilizable de descarga y consolidación del Reporte de Bonificaciones HIS."""

from .config import (
    AppConfig,
    BrowserConfig,
    OrganizationConfig,
    SelectorConfig,
    TimeoutConfig,
    load_config,
)
from .consolidator import ConsolidationResult, consolidate_organization, read_report_rows
from .date_blocks import (
    DateBlock,
    block_filename,
    consolidated_filename,
    generate_date_blocks,
    org_output_dir,
    parse_date_dmy,
)

__all__ = [
    "AppConfig",
    "BrowserConfig",
    "ConsolidationResult",
    "DateBlock",
    "OrganizationConfig",
    "SelectorConfig",
    "TimeoutConfig",
    "block_filename",
    "consolidate_organization",
    "consolidated_filename",
    "generate_date_blocks",
    "load_config",
    "org_output_dir",
    "parse_date_dmy",
    "read_report_rows",
]
