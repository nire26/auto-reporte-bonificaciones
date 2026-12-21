# auto-reporte-bonificaciones

Automatización reutilizable en Python + Playwright para descargar el **Reporte de Bonificaciones** desde el portal HIS (TrakCare) para múltiples clínicas/organizaciones, renombrar cada bloque de 2 meses y consolidar los resultados de cada organización en un `.xlsx` **sin conversión a notación científica**.

## Requisitos e instalación

- Python 3.10+
- Google Chrome instalado

```bash
python3 -m venv .venv
source .venv/bin/activate      # En Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

> No es necesario ejecutar `playwright install`, ya que la herramienta usa Google Chrome directamente (`channel: "chrome"`).

## Configuración

- **`url`**: contiene la URL del portal HIS (`https://his.redsalud.cl/trakcare/csp/system.Home.cls#/Workflow`). Si dejas `url: ""` en `config.yaml`, se lee automáticamente desde este archivo.
- **`config.yaml`**: define:
  - `fecha_fin_global` (`dd/mm/aaaa`)
  - `max_meses_por_bloque` (por defecto `2`)
  - `organizaciones` (texto exacto del menú desplegable y `fecha_inicio`)
  - `carpeta_salida` (por defecto `Reportes_Bonificaciones`)
  - `carpeta_descargas` (`null` para autodetectar `~/Downloads` o `~/Descargas`)
  - `navegador.modo` (`persistent` o `cdp`)
  - `selectores` (opcionales, en caso de que el portal cambie algún ID/label)

## Uso

### 1. Verificar el plan de bloques de fechas (sin abrir el navegador)

```bash
python run.py --plan
```

### 2. Ejecutar con perfil persistente de Google Chrome (inicias sesión una vez)

```bash
python run.py
```

### 3. Ejecutar conectado a tu sesión de Google Chrome ya abierta (modo CDP)

Abre Chrome con puerto de depuración remoto:

- **Windows (PowerShell):**
  ```powershell
  & "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222
  ```
- **Linux:**
  ```bash
  google-chrome --remote-debugging-port=9222
  ```
- **macOS:**
  ```bash
  /Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome --remote-debugging-port=9222
  ```

Luego ejecuta:

```bash
python run.py --cdp-url http://127.0.0.1:9222
```

### 4. Re-consolidar archivos ya descargados (sin abrir el navegador)

```bash
python run.py --only-consolidate
```

### Opciones útiles

- `--org "R200-Clínica Iquique S.A."`: procesa solo esa organización (puede repetirse).
- `--force`: vuelve a descargar bloques aunque ya existan en la subcarpeta.
- `--downloads-dir /ruta/descargas`: sobrescribe la carpeta de Descargas.
- `--output-dir /ruta/salida`: sobrescribe la carpeta de salida.
- `--yes` / `-y`: omite la pregunta de confirmación tras imprimir el plan.
- `--verbose` / `-v`: muestra logs detallados.

## Garantía contra notación científica

Al consolidar (`.csv`, `.xlsx`, `.xls`, tablas HTML o XML Spreadsheet 2003):
- Todos los valores se leen y convierten a texto exacto (`format_value_as_text`, evitando `e+` en floats largos).
- Cada celda del archivo final `consolidado <Organización> <dd-mm-aaaa>.xlsx` se escribe con `data_type = "s"` (texto literal, incluso si empieza por `=`) y `number_format = "@"`.

## Pruebas

```bash
pip install pytest
pytest -v
```
