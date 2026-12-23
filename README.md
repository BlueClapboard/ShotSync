# ShotSync

**[English](#english)** · **[Español](#español)**

## English

ShotSync synchronises the audio and subtitles of one version of a video (the **source**) with another
version of the same video (the **reference**): a different edit, a different frame rate (e.g. PAL 25 fps vs
23.976 fps), a different master or an analogue capture.

It compares both versions frame by frame, finds the segments they share, measures the audio offset of each
segment by its waveform and builds a synchronised audio track that fills the unmatched ranges with the
reference audio (loudness-matched).

> **Test version (beta).** This is the first public version: it may still have errors. Please report anything
> that goes wrong in **[Issues](../../issues)** (see [Reporting a problem](#reporting-a-problem)).

### Download and run

Download your system's file from the **[Releases](../../releases)** page. Everything the program needs is
inside (Python, the libraries, Qt, ffmpeg/ffprobe and MKVToolNix), so nothing else has to be installed.

| System | File | To start it |
|---|---|---|
| Windows 10/11 (64-bit), **installer** | `ShotSync-Windows-Setup.exe` | run it; ShotSync is then in the Start menu |
| Windows 10/11 (64-bit), portable | `ShotSync-Windows.zip` | unzip and double-click `ShotSync.bat` |
| macOS, Apple Silicon (M1 and later) | `ShotSync-macOS-AppleSilicon.zip` | unzip, right-click `ShotSync.command` → **Open** (the first time) |
| macOS, Intel | `ShotSync-macOS-Intel.zip` | the same |
| Linux (x86-64, glibc 2.34 or later: Ubuntu 22.04, Debian 12, Fedora 35 or later) | `ShotSync-Linux.zip` | unzip and run `./ShotSync.sh` |

ShotSync opens in its own window, in English or Spanish. Your videos never leave the computer: the only
connection is a check, at most once a day, for new versions on GitHub (it can be turned off in *Advanced
settings → Performance*). The portable folders can be moved anywhere, also to an external drive. The installer
installs for your user only (no administrator needed), and ShotSync can be uninstalled from Windows' *Apps*
settings.

**New versions:** when there is a newer version, a bar in the window says so. The copy installed with the Windows
installer updates itself (**Download** → **Update**); the others open the page to download it.

**Windows:** the program is not signed, so the first time Windows may show "Windows protected your PC".
Click **More info** → **Run anyway**.

**macOS:** the programs are not signed by Apple, so the first time macOS says that `ShotSync.command`
"cannot be opened". Right-click it and choose **Open** (or *System Settings → Privacy & Security → Open
Anyway*). After that it starts with a double click.

**Linux:** Qt needs the usual desktop libraries, among them `libva` (video), already there in any desktop system.

**NVIDIA graphics cards (Windows, Linux):** the first time, ShotSync offers to download an optional component
(about 1.3 GB) that speeds up the analysis on the card. It can also be installed later in *Advanced settings →
Performance*. Without it everything works the same, on the processor.

### How to use it

1. Choose the **source** (the video whose audio or subtitles you want) and the **reference** (the version you
   want to take them to).
2. Click **Analyse**. The sync bar shows which parts match, and "To review" lists the points worth looking at
   (one click takes you to each one).
3. If you want, click **Edit** to correct something by hand, with the frames of both versions side by side.
4. Choose the outputs and click **Export**.

### Outputs

- **MKV**: the reference with the synchronised audio and subtitles added (requires MKVToolNix).
- **Synchronised audio**: WAV, FLAC, AC-3, E-AC-3, AAC, Opus or MP3.
- **Synchronised subtitles**: SRT/ASS retimed to the reference.
- **Project for editing applications**: Final Cut Pro 7 XML, FCPXML 1.9, OpenTimelineIO or AAF, with the
  media prepared next to it (copied without re-encoding when possible).
- **Report**: on screen and as CSV, plus snapshots of each difference.

The analysis is saved in a folder next to the reference (`<reference>.shotsync`), so outputs can be generated
later without analysing again (`--analysis` on the command line).

### Reporting a problem

Open an **[Issue](../../issues)** and say what you did, what you expected and what happened. Attaching the
program's log file helps a lot (it does not contain your videos):

- Windows: `%LOCALAPPDATA%\ShotSync\shotsync.log`
- macOS: `~/Library/Logs/ShotSync/shotsync.log`
- Linux: `~/.local/state/shotsync/shotsync.log`

### Running from the source code

The portable versions need nothing else. To run the code directly instead:

- Python 3.12 or later
- ffmpeg and ffprobe in the `PATH`
- MKVToolNix (`mkvmerge`) for the MKV output
- Python packages: `pip install -r requirements.txt` (numpy, scipy, OpenCV and PySide6, the Qt library of
  the program window; on Linux, Qt needs the usual desktop libraries, already there in any desktop system)
- PyAV (`av`, in `requirements.txt`): the editor and the preview keep one decoder open per video, on the
  graphics card when it can (Windows, macOS), so playing starts at once and the pictures follow the playhead
  while it is dragged. The program does not open without it, and says how to install it. A video PyAV cannot
  read (an unusual format) is read with ffmpeg instead.

If a folder `tools/` exists next to `shotsync/` (as in the portable versions), the programs inside it are
used before the ones in the `PATH`.

The program window:

```
python -m shotsync.launcher
```

`ShotSync.bat` (Windows), `ShotSync.command` (macOS) and `ShotSync.sh` (Linux) do the same.

Command line:

```
python -m shotsync SOURCE REFERENCE [options]
python -m shotsync source.mkv reference.mkv --mkv --project --project-format otio
python -m shotsync --help
```

`--lang es` shows the program messages in Spanish (also `SHOTSYNC_LANG=es`).

### Performance and the graphics card

*Advanced settings → Performance* sets how ShotSync uses the computer (the same options exist on the command
line: `--hw-decode`, `--gpu-compute`, `--priority`):

- **Hardware decoding** (automatic by default): long runs of video (the analysis, playback) are decoded by the
  graphics card's video decoder when it supports the format (NVIDIA, AMD, Intel, Apple), otherwise by the
  processor. The frames are identical either way, so the analysis does not depend on the computer.
- **GPU calculations (CUDA)**: the audio measurement and the signature search run on an NVIDIA card when the
  optional CUDA component is installed. It is not in the zips (more than 1 GB, and only for NVIDIA): on
  Windows and Linux with an NVIDIA card, the Performance tab offers to download it into the program folder
  (`addons/cuda`, CuPy with NVIDIA's CUDA libraries). From the source code: `pip install "cupy-cuda12x[ctk]"`.
- **Analysis priority**: normal by default; low makes the analysis give way to the other programs.

### Project layout

```
shotsync/
  main.py            program flow and report
  cli.py             command-line options
  state.py           run state shared between modules
  analysis_store.py  saved analysis
  video/             decoding, shot detection, segment matching, global alignment
  audio/             extraction, delay measurement, waveform sync, mixing
  output/            encoded audio, subtitles, MKV, snapshots
  project/           FCP7 XML, FCPXML, OTIO and AAF export, project media
  ui/                the program window (Qt)
    analysis/        the main window: videos, sync bar, points to review, outputs and their options
    editor/          the editor screen: pictures, tools, playing, saving
    timeline/        the editor's timeline: tracks, drawing, mouse, keys, waveforms
    data.py          what the window reads from the videos and the saved analysis
    editing.py       saving the edits in the analysis
  playback/          the players: audio graph, open decoders, the editor's viewer, the preview window
  launcher/          the start of the program window (python -m shotsync.launcher)
  applog.py          the log file (errors and warnings)
  updates.py         new versions on GitHub (the program window asks at most once a day)
  locale/            Spanish translation of the messages and of the window
  vendor/aaf2        bundled pyaaf2
tests/
  test_units.py      fast unit tests
  test_engines.py    end-to-end checks on a generated synthetic case
  test_ui.py         the windows, without a screen (open, read, edit, save, play)
  test_editmodel.py, test_options.py, test_syncmodel.py
                     the window's logic against results recorded before (tests/fixtures)
  test_stills.py     the open decoders give the same frames as ffmpeg
  test_applog.py     the log file
  test_*.py          the rest: audio level, equalization, fades, sync choice, project effects, subtitles…
```

### Tests

```
pip install pytest
pytest                                  # unit tests and the synthetic end-to-end case
python tests/test_engines.py FOLDER     # end-to-end checks with a detailed report
```

### Development

Code style: `black` and `ruff` (configured in `pyproject.toml`, line length 110).

`.github/workflows/build.yml` builds the portable versions on GitHub for each system, runs the tests with them
and, when a version tag is pushed (`git tag v2.0.0 && git push --tags`), publishes the zips and the Windows
installer (`installer/ShotSync.iss`, Inno Setup) in the Releases. A tag with a "-" (`v2.0.0-beta.1`) is
published as a pre-release.

The AAF export uses [pyaaf2](https://github.com/markreidvfx/pyaaf2) (MIT licence), bundled in
`shotsync/vendor/aaf2`.

### Licence

ShotSync is free software under the GNU General Public License v3.0 (`LICENSE`). The third-party programs
carried by the portable versions, and their licences, are listed in `THIRD_PARTY_NOTICES.md`.

---

## Español

ShotSync sincroniza el audio y los subtítulos de una versión de un vídeo (la **fuente**) con otra versión del
mismo vídeo (la **referencia**): otro montaje, otra velocidad (por ejemplo PAL 25 fps frente a 23,976 fps),
otro máster o una captura analógica.

Compara las dos versiones fotograma a fotograma, encuentra los segmentos que comparten, mide el desfase del
audio de cada segmento por su forma de onda y crea una pista de audio sincronizada que rellena los tramos sin
coincidencia con el audio de la referencia (con el volumen igualado).

> **Versión de prueba (beta).** Es la primera versión pública y aún puede tener errores. Si algo falla,
> avisa en **[Issues](../../issues)** (mira [Avisar de un problema](#avisar-de-un-problema)).

### Descargar y usar

Descarga el fichero de tu sistema en **[Releases](../../releases)**. Lleva dentro todo lo que necesita el
programa (Python, las librerías, Qt, ffmpeg/ffprobe y MKVToolNix), así que no hay que instalar nada más.

| Sistema | Fichero | Para abrirlo |
|---|---|---|
| Windows 10/11 (64 bits), **instalador** | `ShotSync-Windows-Setup.exe` | ejecutarlo; después ShotSync está en el menú Inicio |
| Windows 10/11 (64 bits), portable | `ShotSync-Windows.zip` | descomprimir y doble clic en `ShotSync.bat` |
| macOS, Apple Silicon (M1 y posteriores) | `ShotSync-macOS-AppleSilicon.zip` | descomprimir, clic derecho en `ShotSync.command` → **Abrir** (la primera vez) |
| macOS, Intel | `ShotSync-macOS-Intel.zip` | igual |
| Linux (x86-64, glibc 2.34 o posterior: Ubuntu 22.04, Debian 12, Fedora 35 o posteriores) | `ShotSync-Linux.zip` | descomprimir y ejecutar `./ShotSync.sh` |

ShotSync se abre en su propia ventana, en español o en inglés. Tus vídeos nunca salen del ordenador: la única
conexión es una consulta, como mucho una vez al día, para ver si hay versiones nuevas en GitHub (se puede
desactivar en *Ajustes avanzados → Rendimiento*). Las carpetas portables se pueden mover a cualquier sitio,
también a un disco externo. El instalador instala solo para tu usuario (no pide administrador) y ShotSync se
desinstala desde *Aplicaciones* en la configuración de Windows.

**Versiones nuevas:** cuando hay una versión más nueva, una barra en la ventana lo avisa. La copia instalada con
el instalador de Windows se actualiza sola (**Descargar** → **Actualizar**); las demás abren la página para
descargarla.

**Windows:** el programa no está firmado, así que la primera vez Windows puede decir «Windows protegió tu PC».
Pulsa **Más información** → **Ejecutar de todas formas**.

**macOS:** los programas no están firmados por Apple, así que la primera vez macOS dice que `ShotSync.command`
«no se puede abrir». Haz clic derecho sobre él y elige **Abrir** (o *Ajustes del Sistema → Privacidad y
seguridad → Abrir igualmente*). Después ya se abre con doble clic.

**Linux:** Qt necesita las librerías habituales de escritorio, entre ellas `libva` (vídeo), que ya vienen en
cualquier Linux de escritorio.

**Tarjetas gráficas NVIDIA (Windows, Linux):** la primera vez, ShotSync ofrece descargar un componente opcional
(unos 1,3 GB) que acelera el análisis en la tarjeta. También se puede instalar más tarde en *Ajustes avanzados →
Rendimiento*. Sin él todo funciona igual, con el procesador.

### Cómo se usa

1. Elige la **fuente** (el vídeo del que quieres el audio o los subtítulos) y la **referencia** (la versión a la
   que los quieres llevar).
2. Pulsa **Analizar**. La barra de sincronía muestra qué partes coinciden, y «Para revisar» los puntos que
   conviene mirar (un clic te lleva a cada uno).
3. Si quieres, pulsa **Editar** para corregir algo a mano, con los fotogramas de las dos versiones lado a lado.
4. Elige las salidas y pulsa **Exportar**.

### Salidas

- **MKV**: la referencia con el audio y los subtítulos sincronizados añadidos (necesita MKVToolNix).
- **Audio sincronizado**: WAV, FLAC, AC-3, E-AC-3, AAC, Opus o MP3.
- **Subtítulos sincronizados**: SRT/ASS ajustados a la referencia.
- **Proyecto para programas de edición**: Final Cut Pro 7 XML, FCPXML 1.9, OpenTimelineIO o AAF, con los
  medios preparados al lado (copiados sin recodificar cuando se puede).
- **Informe**: en pantalla y en CSV, con capturas de cada diferencia.

El análisis se guarda en una carpeta junto a la referencia (`<referencia>.shotsync`), así que las salidas se
pueden generar más tarde sin analizar otra vez (`--analysis` en la línea de comandos).

### Avisar de un problema

Abre una **[Issue](../../issues)** y cuenta qué hiciste, qué esperabas y qué pasó. Ayuda mucho adjuntar el
fichero de registro del programa (no contiene tus vídeos):

- Windows: `%LOCALAPPDATA%\ShotSync\shotsync.log`
- macOS: `~/Library/Logs/ShotSync/shotsync.log`
- Linux: `~/.local/state/shotsync/shotsync.log`

### Usar el código fuente

Las versiones portables no necesitan nada más. Para usar el código directamente:

- Python 3.12 o posterior
- ffmpeg y ffprobe en el `PATH`
- MKVToolNix (`mkvmerge`) para la salida MKV
- Paquetes de Python: `pip install -r requirements.txt` (numpy, scipy, OpenCV y PySide6, la librería Qt de la
  ventana del programa; en Linux, Qt necesita las librerías habituales de escritorio, que ya vienen en
  cualquier Linux de escritorio)
- PyAV (`av`, en `requirements.txt`): el editor y la vista previa mantienen un decodificador abierto por vídeo,
  en la tarjeta gráfica cuando se puede (Windows, macOS), así que la reproducción empieza al momento y las
  imágenes siguen al cabezal mientras se arrastra. El programa no se abre sin él, y dice cómo instalarlo. Un
  vídeo que PyAV no puede leer (un formato poco habitual) se lee con ffmpeg.

Si hay una carpeta `tools/` junto a `shotsync/` (como en las versiones portables), se usan los programas que
hay dentro antes que los del `PATH`.

La ventana del programa:

```
python -m shotsync.launcher
```

`ShotSync.bat` (Windows), `ShotSync.command` (macOS) y `ShotSync.sh` (Linux) hacen lo mismo.

Línea de comandos:

```
python -m shotsync FUENTE REFERENCIA [opciones]
python -m shotsync fuente.mkv referencia.mkv --mkv --project --project-format otio
python -m shotsync --help
```

`--lang es` muestra los mensajes del programa en español (también `SHOTSYNC_LANG=es`).

### Rendimiento y tarjeta gráfica

*Ajustes avanzados → Rendimiento* decide cómo usa ShotSync el ordenador (las mismas opciones existen en la
línea de comandos: `--hw-decode`, `--gpu-compute`, `--priority`):

- **Decodificación por hardware** (automática por defecto): los tramos largos de vídeo (el análisis, la
  reproducción) los decodifica el decodificador de vídeo de la tarjeta gráfica cuando admite el formato
  (NVIDIA, AMD, Intel, Apple); si no, el procesador. Los fotogramas son idénticos en los dos casos, así que el
  análisis no depende del ordenador.
- **Cálculos en la GPU (CUDA)**: la medida del audio y la búsqueda de firmas se hacen en una tarjeta NVIDIA
  cuando está instalado el componente CUDA opcional. No va en los zips (más de 1 GB, y solo sirve para NVIDIA):
  en Windows y Linux con tarjeta NVIDIA, la pestaña Rendimiento ofrece descargarlo en la carpeta del programa
  (`addons/cuda`, CuPy con las librerías CUDA de NVIDIA). Desde el código fuente:
  `pip install "cupy-cuda12x[ctk]"`.
- **Prioridad del análisis**: normal por defecto; baja hace que el análisis deje paso a los demás programas.

### Organización del código

```
shotsync/
  main.py            flujo del programa e informe
  cli.py             opciones de la línea de comandos
  state.py           estado de la ejecución compartido entre módulos
  analysis_store.py  análisis guardado
  video/             decodificación, detección de planos, emparejado de segmentos, alineación global
  audio/             extracción, medida del retardo, sincronía por forma de onda, mezcla
  output/            audio codificado, subtítulos, MKV, capturas
  project/           exportación a FCP7 XML, FCPXML, OTIO y AAF, medios del proyecto
  ui/                la ventana del programa (Qt)
    analysis/        la ventana principal: vídeos, barra de sincronía, puntos a revisar, salidas y sus opciones
    editor/          la pantalla del editor: imágenes, herramientas, reproducción, guardado
    timeline/        la línea de tiempo del editor: pistas, dibujo, ratón, teclas, formas de onda
    data.py          lo que la ventana lee de los vídeos y del análisis guardado
    editing.py       guardar las ediciones en el análisis
  playback/          los reproductores: grafo de audio, decodificadores abiertos, visor del editor, vista previa
  launcher/          el arranque de la ventana del programa (python -m shotsync.launcher)
  applog.py          el fichero de registro (errores y avisos)
  updates.py         versiones nuevas en GitHub (la ventana pregunta como mucho una vez al día)
  locale/            traducción al español de los mensajes y de la ventana
  vendor/aaf2        pyaaf2 incluido
tests/
  test_units.py      pruebas unitarias rápidas
  test_engines.py    comprobaciones de principio a fin con un caso sintético generado
  test_ui.py         las ventanas, sin pantalla (abrir, leer, editar, guardar, reproducir)
  test_editmodel.py, test_options.py, test_syncmodel.py
                     la lógica de la ventana frente a resultados grabados antes (tests/fixtures)
  test_stills.py     los decodificadores abiertos dan los mismos fotogramas que ffmpeg
  test_applog.py     el fichero de registro
  test_*.py          el resto: nivel de audio, ecualización, fundidos, elección de sincronía, efectos de proyecto, subtítulos…
```

### Pruebas

```
pip install pytest
pytest                                  # pruebas unitarias y el caso sintético de principio a fin
python tests/test_engines.py CARPETA    # comprobaciones de principio a fin con un informe detallado
```

### Desarrollo

Estilo del código: `black` y `ruff` (configurados en `pyproject.toml`, líneas de 110 caracteres).

`.github/workflows/build.yml` crea las versiones portables en GitHub para cada sistema, pasa las pruebas con
ellas y, cuando se sube una etiqueta de versión (`git tag v2.0.0 && git push --tags`), publica los zips y el
instalador de Windows (`installer/ShotSync.iss`, Inno Setup) en Releases. Una etiqueta con «-»
(`v2.0.0-beta.1`) se publica como versión preliminar (pre-release).

La exportación AAF usa [pyaaf2](https://github.com/markreidvfx/pyaaf2) (licencia MIT), incluido en
`shotsync/vendor/aaf2`.

### Licencia

ShotSync es software libre bajo la licencia GNU General Public License v3.0 (`LICENSE`). Los programas de
terceros que incluyen las versiones portables, y sus licencias, están en `THIRD_PARTY_NOTICES.md`.
