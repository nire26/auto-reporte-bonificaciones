"""Automatización del portal HIS (TrakCare) mediante Playwright + Google Chrome."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .config import AppConfig
from .date_blocks import DateBlock, block_filename
from .downloads import (
    DownloadTimeoutError,
    NoRecordsFoundError,
    has_active_temp_downloads,
    move_and_rename_download,
    snapshot_downloads,
    wait_for_new_download,
)

logger = logging.getLogger(__name__)


class PortalElementNotFoundError(RuntimeError):
    """Se lanza cuando no se encuentra un elemento esperado en el portal HIS."""


@dataclass(frozen=True)
class BlockDownloadResult:
    status: str  # "downloaded" | "no_records" | "failed"
    file_path: Path | None = None
    message: str = ""


def _build_regex(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


def _find_visible_in_frames(
    page: Any,
    builders: list[Callable[[Any], Any]],
    timeout_ms: int,
    poll_seconds: float = 0.25,
) -> tuple[Any, Any] | None:
    """Busca el primer locator visible recorriendo main_frame y todos los iframes."""
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() <= deadline:
        for frame in page.frames:
            for build in builders:
                try:
                    locator = build(frame)
                    count = locator.count()
                    for idx in range(min(count, 5)):
                        candidate = locator.nth(idx)
                        if candidate.is_visible():
                            return frame, candidate
                except Exception:
                    continue
        time.sleep(poll_seconds)
    return None


def _require_visible(
    page: Any,
    description: str,
    builders: list[Callable[[Any], Any]],
    timeout_ms: int,
) -> tuple[Any, Any]:
    found = _find_visible_in_frames(page, builders, timeout_ms)
    if found is None:
        raise PortalElementNotFoundError(
            f"No se encontró el elemento '{description}' en el portal HIS "
            f"(ni en sus iframes) tras {timeout_ms} ms. Puedes ajustar su selector en config.yaml."
        )
    return found


def _input_builders_for_labels(
    explicit_selector: str | None,
    label_patterns: list[str],
    name_hints: list[str],
) -> list[Callable[[Any], Any]]:
    builders: list[Callable[[Any], Any]] = []
    if explicit_selector:
        builders.append(lambda f, sel=explicit_selector: f.locator(sel))
    for pat in label_patterns:
        rx = _build_regex(pat)
        builders.append(lambda f, r=rx: f.get_by_label(r))
    accent_map = str.maketrans("ÁÉÍÓÚáéíóú", "AEIOUaeiou")
    for pat in label_patterns:
        pat_norm = pat.translate(accent_map).lower()
        builders.append(
            lambda f, p=pat_norm: f.locator(
                "xpath=.//*[self::label or self::td or self::th or self::span]"
                f"[contains(translate(normalize-space(.), 'ÁÉÍÓÚáéíóú', 'AEIOUaeiou'), '{p}')]"
                "/following::*[self::input or self::select or self::textarea][not(@type='hidden')][1]"
            )
        )
    for hint in name_hints:
        builders.append(
            lambda f, h=hint: f.locator(
                f"input[name*='{h}' i]:not([type='hidden']), "
                f"input[id*='{h}' i]:not([type='hidden']), "
                f"select[name*='{h}' i], select[id*='{h}' i], "
                f"[placeholder*='{h}' i]"
            )
        )
    return builders


class TrakCareAutomation:
    """Controla Google Chrome (modo persistent o CDP) para descargar bloques desde HIS."""

    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self._dialogs: list[str] = []

    def __enter__(self) -> "TrakCareAutomation":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def start(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise RuntimeError(
                "Playwright no está instalado. Ejecuta: pip install -r requirements.txt"
            ) from exc

        self._pw = sync_playwright().start()
        nav = self.config.navegador
        downloads_dir = self.config.carpeta_descargas
        downloads_dir.mkdir(parents=True, exist_ok=True)

        if nav.modo == "cdp":
            logger.info("Conectando a Google Chrome existente en %s ...", nav.cdp_url)
            self._browser = self._pw.chromium.connect_over_cdp(nav.cdp_url)
            if self._browser.contexts:
                self._context = self._browser.contexts[0]
            else:
                self._context = self._browser.new_context(accept_downloads=True)
            self._page = self._select_or_open_page()
        else:
            nav.user_data_dir.mkdir(parents=True, exist_ok=True)
            logger.info(
                "Abriendo Google Chrome (channel=%s, perfil=%s) ...",
                nav.channel,
                nav.user_data_dir,
            )
            self._context = self._pw.chromium.launch_persistent_context(
                user_data_dir=str(nav.user_data_dir),
                channel=nav.channel,
                headless=nav.headless,
                accept_downloads=True,
                downloads_path=str(downloads_dir),
            )
            self._page = (
                self._context.pages[0] if self._context.pages else self._context.new_page()
            )

        self._page.set_default_timeout(self.config.timeouts.accion_ms)
        self._page.on("dialog", self._handle_dialog)

    def _select_or_open_page(self) -> Any:
        target_host = self.config.url.split("/", 3)[2] if "://" in self.config.url else ""
        for p in self._context.pages:
            if target_host and target_host.lower() in (p.url or "").lower():
                logger.info("Reutilizando pestaña abierta: %s", p.url)
                return p
        return self._context.new_page()

    def _handle_dialog(self, dialog: Any) -> None:
        message = ""
        try:
            message = str(dialog.message or "").strip()
        except Exception:
            pass
        if message:
            logger.info("Diálogo del portal detectado: %s", message)
            self._dialogs.append(message)
        try:
            dialog.accept()
        except Exception:
            try:
                dialog.dismiss()
            except Exception:
                pass

    def close(self) -> None:
        if self.config.navegador.modo == "cdp":
            # No cerrar el Chrome del usuario al desconectarse de CDP.
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
        else:
            try:
                if self._context is not None:
                    self._context.close()
            except Exception:
                pass
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:
                pass
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None

    def _main_menu_builders(self) -> list[Callable[[Any], Any]]:
        sel = self.config.selectores.main_menu
        return [
            lambda f, s=sel: f.locator(s),
            lambda f: f.locator('[aria-label*="Main Menu" i]'),
        ]

    def wait_for_session_ready(self) -> None:
        """Navega a la URL del HIS si hace falta y espera a que el usuario inicie sesión."""
        current_url = (self._page.url or "").lower()
        target_host = self.config.url.split("/", 3)[2].lower() if "://" in self.config.url else ""
        if not target_host or target_host not in current_url:
            logger.info("Navegando a %s ...", self.config.url)
            self._page.goto(self.config.url, wait_until="domcontentloaded")

        login_timeout_ms = int(self.config.timeouts.login_segundos * 1000)
        if _find_visible_in_frames(self._page, self._main_menu_builders(), timeout_ms=4000):
            logger.info("Sesión activa detectada en el portal HIS.")
            return

        print(
            "\n>>> Inicia sesión en Google Chrome en el portal HIS.\n"
            f">>> Esperando a que aparezca el menú principal ({self.config.selectores.main_menu}) "
            f"hasta {int(self.config.timeouts.login_segundos)}s...\n"
        )
        _require_visible(
            self._page,
            f"Menú principal ({self.config.selectores.main_menu})",
            self._main_menu_builders(),
            timeout_ms=login_timeout_ms,
        )
        logger.info("Sesión iniciada correctamente.")

    def navigate_initial_menu(self) -> None:
        """Fase A: Main Menu -> caja -> marcar checkbox 'expandir arbol' (una sola vez)."""
        timeout_ms = self.config.timeouts.accion_ms
        sel = self.config.selectores

        logger.info("Fase A.1: Clic en Main Menu (%s)", sel.main_menu)
        _, menu_btn = _require_visible(
            self._page, "Main Menu", self._main_menu_builders(), timeout_ms
        )
        menu_btn.click()

        logger.info("Fase A.2: Clic en 'caja'")
        caja_builders: list[Callable[[Any], Any]] = []
        if sel.caja:
            caja_builders.append(lambda f, s=sel.caja: f.locator(s))
        caja_builders.extend(
            [
                lambda f: f.get_by_role("link", name=_build_regex(r"^\s*caja\s*$")),
                lambda f: f.get_by_role("button", name=_build_regex(r"^\s*caja\s*$")),
                lambda f: f.get_by_text(_build_regex(r"^\s*caja\s*$")),
                lambda f: f.get_by_text(_build_regex(r"\bcaja\b")),
            ]
        )
        _, caja_btn = _require_visible(self._page, "caja", caja_builders, timeout_ms)
        caja_btn.click()

        logger.info("Fase A.3: Marcar checkbox 'expandir arbol'")
        expand_builders: list[Callable[[Any], Any]] = []
        if sel.expandir_arbol:
            expand_builders.append(lambda f, s=sel.expandir_arbol: f.locator(s))
        expand_builders.extend(
            [
                lambda f: f.get_by_role("checkbox", name=_build_regex(r"expandir\s+[aá]rbol")),
                lambda f: f.get_by_label(_build_regex(r"expandir\s+[aá]rbol")),
                lambda f: f.locator(
                    "xpath=.//*[self::label or self::span or self::td]"
                    "[contains(translate(normalize-space(.), 'ÁÉÍÓÚáéíóú', 'AEIOUaeiou'), 'expandir arbol')]"
                    "/preceding::input[@type='checkbox'][1]"
                ),
                lambda f: f.locator(
                    "xpath=.//*[self::label or self::span or self::td]"
                    "[contains(translate(normalize-space(.), 'ÁÉÍÓÚáéíóú', 'AEIOUaeiou'), 'expandir arbol')]"
                    "/following::input[@type='checkbox'][1]"
                ),
            ]
        )
        _, expand_cb = _require_visible(
            self._page, "expandir arbol", expand_builders, timeout_ms
        )
        if not expand_cb.is_checked():
            expand_cb.check()
        else:
            logger.info("El checkbox 'expandir arbol' ya estaba marcado.")

    def _check_no_records_message(self) -> str | None:
        patterns = self.config.selectores.sin_registros_patrones
        for msg in self._dialogs:
            low = msg.lower()
            for pat in patterns:
                if pat in low:
                    return f"Aviso del portal: {msg}"

        for frame in self._page.frames:
            try:
                body_text = frame.evaluate(
                    "() => (document.body && document.body.innerText) ? document.body.innerText : ''"
                )
            except Exception:
                continue
            low = str(body_text).lower()
            for pat in patterns:
                if pat in low:
                    return f"Portal mostró '{pat}' en pantalla."
        return None

    def _click_reporte_bonificaciones(self) -> None:
        timeout_ms = self.config.timeouts.accion_ms
        sel = self.config.selectores
        builders: list[Callable[[Any], Any]] = []
        if sel.reporte_bonificaciones:
            builders.append(lambda f, s=sel.reporte_bonificaciones: f.locator(s))
        builders.extend(
            [
                lambda f: f.get_by_role(
                    "link", name=_build_regex(r"descargar\s+reporte\s+de\s+bonificaciones")
                ),
                lambda f: f.get_by_role(
                    "button", name=_build_regex(r"descargar\s+reporte\s+de\s+bonificaciones")
                ),
                lambda f: f.get_by_text(
                    _build_regex(r"descargar\s+reporte\s+de\s+bonificaciones")
                ),
                lambda f: f.get_by_role(
                    "link", name=_build_regex(r"reporte\s+de\s+bonificaciones")
                ),
                lambda f: f.get_by_text(_build_regex(r"reporte\s+de\s+bonificaciones")),
            ]
        )
        _, report_btn = _require_visible(
            self._page, "Descargar Reporte de Bonificaciones", builders, timeout_ms
        )
        report_btn.click()

    def _select_organizacion(self, org_name: str) -> None:
        timeout_ms = self.config.timeouts.accion_ms
        builders = _input_builders_for_labels(
            self.config.selectores.organizacion,
            label_patterns=["organizacion", "organización"],
            name_hints=["organizacion", "organiz", "hospital", "clinica", "org"],
        )
        frame, field = _require_visible(self._page, "Organizacion", builders, timeout_ms)
        tag = field.evaluate("el => el.tagName.toLowerCase()")

        if tag == "select":
            try:
                field.select_option(label=org_name)
                return
            except Exception:
                options = field.evaluate(
                    "el => Array.from(el.options).map(o => ({v: o.value, t: o.text.trim()}))"
                )
                target_low = org_name.strip().lower()
                for opt in options:
                    if opt["t"].lower() == target_low or target_low in opt["t"].lower():
                        field.select_option(value=opt["v"])
                        return
                raise PortalElementNotFoundError(
                    f"No se encontró la opción '{org_name}' en el menú desplegable 'Organizacion'."
                )

        # Input / combobox / lookup de TrakCare
        field.click()
        field.fill("")
        field.fill(org_name)
        time.sleep(0.5)

        option_builders: list[Callable[[Any], Any]] = [
            lambda f, name=org_name: f.get_by_role("option", name=name, exact=True),
            lambda f, name=org_name: f.get_by_text(name, exact=True),
            lambda f, name=org_name: f.locator(
                f"xpath=.//*[self::li or self::div or self::td or self::a]"
                f"[normalize-space(.)='{name}']"
            ),
        ]
        found_opt = _find_visible_in_frames(self._page, option_builders, timeout_ms=3000)
        if found_opt is not None:
            found_opt[1].click()
        else:
            field.press("ArrowDown")
            field.press("Enter")
            field.press("Tab")
        _ = frame

    def _fill_date_field(
        self,
        description: str,
        value_dmy: str,
        explicit_selector: str | None,
        label_patterns: list[str],
        name_hints: list[str],
    ) -> None:
        timeout_ms = self.config.timeouts.accion_ms
        builders = _input_builders_for_labels(explicit_selector, label_patterns, name_hints)
        _, field = _require_visible(self._page, description, builders, timeout_ms)
        field.click()
        field.press("Control+a")
        field.fill(value_dmy)
        field.press("Tab")

    def _click_ok(self) -> None:
        timeout_ms = self.config.timeouts.accion_ms
        sel = self.config.selectores
        builders: list[Callable[[Any], Any]] = []
        if sel.ok:
            builders.append(lambda f, s=sel.ok: f.locator(s))
        builders.extend(
            [
                lambda f: f.get_by_role("button", name=_build_regex(r"^\s*ok\s*$")),
                lambda f: f.locator("input[type='submit'][value='Ok' i], input[type='button'][value='Ok' i]"),
                lambda f: f.get_by_text(_build_regex(r"^\s*ok\s*$")),
            ]
        )
        _, ok_btn = _require_visible(self._page, "Ok", builders, timeout_ms)
        ok_btn.click()

    def download_block(
        self,
        org_name: str,
        block: DateBlock,
        dest_dir: Path,
    ) -> BlockDownloadResult:
        """Ejecuta Fase B para un bloque y mueve/renombra el archivo inmediatamente."""
        downloads_dir = self.config.carpeta_descargas
        downloads_dir.mkdir(parents=True, exist_ok=True)
        sel = self.config.selectores

        logger.info(
            "Descargando [%s] %s -> %s", org_name, block.start_his, block.end_his
        )
        self._click_reporte_bonificaciones()
        self._select_organizacion(org_name)
        self._fill_date_field(
            "fecha Inicio",
            block.start_his,
            sel.fecha_inicio,
            label_patterns=["fecha inicio", "f. inicio"],
            name_hints=["fechainicio", "startdate", "datefrom", "inicio", "from"],
        )
        self._fill_date_field(
            "fecha final",
            block.end_his,
            sel.fecha_final,
            label_patterns=["fecha final", "fecha fin", "f. final"],
            name_hints=["fechafinal", "fechafin", "enddate", "dateto", "final", "hasta"],
        )

        self._dialogs.clear()
        before_snapshot = snapshot_downloads(downloads_dir)
        captured_downloads: list[Any] = []

        def _on_download(dl: Any) -> None:
            captured_downloads.append(dl)

        self._page.on("download", _on_download)
        try:
            self._click_ok()

            # Dar un breve margen para que Playwright dispare el evento 'download' si aplica.
            wait_deadline = time.monotonic() + self.config.timeouts.descarga_segundos
            while time.monotonic() <= wait_deadline:
                if captured_downloads:
                    dl = captured_downloads[0]
                    failure = dl.failure()
                    if failure:
                        raise RuntimeError(f"Error en descarga de Chrome: {failure}")
                    suggested = dl.suggested_filename or "reporte.dat"
                    ext = Path(suggested).suffix.lstrip(".") or "dat"
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    target_path = dest_dir / block_filename(org_name, block, ext)
                    if target_path.exists():
                        target_path.unlink()
                    dl.save_as(str(target_path))
                    # Esperar a que no queden temporales .crdownload en Descargas.
                    temp_deadline = time.monotonic() + 30.0
                    while has_active_temp_downloads(downloads_dir) and time.monotonic() < temp_deadline:
                        time.sleep(0.5)
                    logger.info("Descarga guardada: %s", target_path)
                    return BlockDownloadResult(status="downloaded", file_path=target_path)

                reason = self._check_no_records_message()
                if reason:
                    logger.info("Sin registros para [%s] %s->%s: %s", org_name, block.start_his, block.end_his, reason)
                    return BlockDownloadResult(status="no_records", message=reason)

                # Si no llegó por evento Playwright pero ya apareció archivo en Descargas:
                remaining = max(1.0, wait_deadline - time.monotonic())
                try:
                    downloaded = wait_for_new_download(
                        downloads_dir=downloads_dir,
                        before_snapshot=before_snapshot,
                        timeout_seconds=min(3.0, remaining),
                        stability_seconds=self.config.timeouts.estabilidad_archivo_segundos,
                        poll_interval=0.5,
                        abort_check=self._check_no_records_message,
                    )
                    target_path = move_and_rename_download(downloaded, dest_dir, org_name, block)
                    logger.info("Descarga movida y renombrada: %s", target_path)
                    return BlockDownloadResult(status="downloaded", file_path=target_path)
                except NoRecordsFoundError as exc:
                    return BlockDownloadResult(status="no_records", message=str(exc))
                except DownloadTimeoutError:
                    continue

            raise DownloadTimeoutError(
                f"Tiempo de espera agotado ({self.config.timeouts.descarga_segundos:.0f}s) "
                f"para [{org_name}] {block.start_his}->{block.end_his}."
            )
        finally:
            try:
                self._page.remove_listener("download", _on_download)
            except Exception:
                pass

    def download_block_with_retry(
        self,
        org_name: str,
        block: DateBlock,
        dest_dir: Path,
    ) -> BlockDownloadResult:
        """Ejecuta download_block reintentando ante errores de red/timeout según configuración."""
        max_attempts = 1 + self.config.timeouts.reintentos_por_bloque
        last_error: Exception | None = None

        for attempt in range(1, max_attempts + 1):
            try:
                return self.download_block(org_name, block, dest_dir)
            except NoRecordsFoundError as exc:
                return BlockDownloadResult(status="no_records", message=str(exc))
            except Exception as exc:
                last_error = exc
                if attempt < max_attempts:
                    logger.warning(
                        "Error en intento %d/%d para [%s] %s->%s: %s. Reintentando...",
                        attempt,
                        max_attempts,
                        org_name,
                        block.start_his,
                        block.end_his,
                        exc,
                    )
                    time.sleep(2.0)
                else:
                    logger.error(
                        "Falló bloque [%s] %s->%s tras %d intento(s): %s",
                        org_name,
                        block.start_his,
                        block.end_his,
                        max_attempts,
                        exc,
                    )

        return BlockDownloadResult(status="failed", message=str(last_error))
