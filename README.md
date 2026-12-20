# ShotSync

ShotSync synchronises the audio and subtitles of one version of a video (the **source**) with another
version of the same video (the **reference**): a different edit, a different frame rate (e.g. PAL 25 fps vs
23.976 fps), a different master or an analogue capture.

It compares both versions frame by frame, finds the segments they share, measures the audio offset of each
segment by its waveform and builds a synchronised audio track that fills the unmatched ranges with the
reference audio (loudness-matched).

**[Español](#español)** · **[English](#download-and-run)**

> **Test version (beta).** This is the first public version: it may still have errors. Please report anything
> that goes wrong in **[Issues](../../issues)** (see [Reporting a problem](#reporting-a-problem)).

## Download and run

Download your system's file from the **[Releases](../../releases)** page. Everything the program needs is
inside (Python, the libraries, Qt, ffmpeg/ffprobe and MKVToolNix), so nothing else has to be installed.

| System | File | To start it |
|---|---|---|
| Windows 10/11 (64-bit), **installer** | `ShotSync-Windows-Setup.exe` | run it; ShotSync is then in the Start menu |
| Windows 10/11 (64-bit), portable | `ShotSync-Windows.zip` | unzip and double-click `ShotSync.bat` |
| macOS, Apple Silicon (M1 and later) | `ShotSync-macOS-AppleSilicon.zip` | unzip, right-click `ShotSync.command` → **Open** (the first time) |
| macOS, Intel | `ShotSync-macOS-Intel.zip` | the same |
| Linux (x86-64, glibc 2.34 or later: Ubuntu 22.04, Debian 12, Fedora 35 or later) | `ShotSync-Linux.zip` | unzip and run `./ShotSync.sh` |

ShotSync opens in its own window. Your videos never leave the computer: the only connection is a check, at most
once a day, for new versions on GitHub (it can be turned off in *Advanced settings → Performance*). The portable folders can be moved
anywhere, also to an external drive. The installer installs for your user only (no administrator needed), and
ShotSync can be uninstalled from Windows' *Apps* settings.

**New versions:** when there is a newer version, a bar in the window says so. The copy installed with the Windows
installer updates itself (**Download** → **Update**); the others open the page to download it.

**Linux:** Qt needs the usual desktop libraries, among them `libva` (video), already there in any desktop system.

**Windows:** the program is not signed, so the first time Windows may show "Windows protected your PC".
Click **More info** → **Run anyway**.

**NVIDIA graphics cards (Windows, Linux):** the first time, ShotSync offers to download an optional component
(about 1.3 GB) that speeds up the analysis on the card. It can also be installed later in *Advanced settings →
Performance*. Without it everything works the same, on the processor.

**macOS:** the programs are not signed by Apple, so the first time macOS says that `ShotSync.command`
"cannot be opened". Right-click it and choose **Open** (or *System Settings → Privacy & Security → Open
Anyway*). After that it starts with a double click.

## Español

ShotSync sincroniza el audio y los subtítulos de una versión de una película (la **fuente**) con otra
versión de la misma película (la **referencia**): otro montaje, otra velocidad (PAL 25 fps frente a 23,976 fps),
otro máster o una captura analógica.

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

El programa se abre en su propia ventana y se puede usar en español o en inglés. Tus vídeos nunca salen del
ordenador: la única conexión es una consulta, como mucho una vez al día, para ver si hay versiones nuevas en
GitHub (se puede desactivar en *Ajustes avanzados › Rendimiento*). Las carpetas portables se pueden mover a cualquier sitio, también a un disco externo. El instalador
instala solo para tu usuario (no pide administrador) y ShotSync se desinstala desde *Aplicaciones* de Windows.

**Versiones nuevas:** cuando hay una versión más nueva, una barra en la ventana lo avisa. La copia instalada con
el instalador de Windows se actualiza sola (**Descargar** → **Actualizar**); las demás abren la página para
descargarla.

**Linux:** Qt necesita las librerías habituales de escritorio, entre ellas `libva` (vídeo), que ya vienen en
cualquier Linux de escritorio.

**Windows:** el programa no está firmado, así que la primera vez Windows puede decir «Windows protegió tu PC».
Pulsa **Más información** → **Ejecutar de todas formas**.

**Tarjetas gráficas NVIDIA (Windows, Linux):** la primera vez, ShotSync ofrece descargar un componente opcional
(unos 1,3 GB) que acelera el análisis en la tarjeta. También se puede instalar más tarde en *Ajustes avanzados ›
Rendimiento*. Sin él todo funciona igual, con el procesador.

**macOS:** los programas no están firmados por Apple, así que la primera vez macOS dice que `ShotSync.command`
"no se puede abrir". Haz clic derecho sobre él y elige **Abrir** (o *Ajustes del Sistema → Privacidad y
seguridad → Abrir igualmente*). Después ya se abre con doble clic.

### Cómo se usa

1. Elige la **fuente** (el vídeo del que quieres el audio o los subtítulos) y la **referencia** (la versión a la
   que los quieres llevar).
2. Pulsa **Analizar**. La barra de sincronía muestra qué partes coinciden, y «Para revisar» los puntos que
   conviene mirar (un clic te lleva a cada uno).
3. Si quieres, pulsa **Editar** para corregir algo a mano, con los fotogramas de las dos versiones lado a lado.
4. Elige las salidas (MKV, audio, subtítulos o proyecto para un programa de edición) y pulsa **Exportar**.

El análisis se guarda junto al vídeo de referencia, así que puedes exportar más tarde sin analizar otra vez.

### Avisar de un problema

Abre una **[Issue](../../issues)** y cuenta qué hiciste, qué esperabas y qué pasó. Ayuda mucho adjuntar el
fichero de registro del programa (no contiene tus vídeos):

- Windows: `%LOCALAPPDATA%\ShotSync\shotsync.log`
- macOS: `~/Library/Logs/ShotSync/shotsync.log`
- Linux: `~/.local/state/shotsync/shotsync.log`

### Licencia

ShotSync es software libre bajo la licencia GPL-3.0. Los programas de terceros que incluyen los zips y sus
licencias están en `THIRD_PARTY_NOTICES.md`.

## Outputs

- **MKV**: the reference with the synchronised audio and subtitles added (requires MKVToolNix).
- **Synchronised audio**: WAV, FLAC, AC-3, E-AC-3, AAC, Opus or MP3.
- **Synchronised subtitles**: SRT/ASS retimed to the reference.
- **Project for editing applications**: Final Cut Pro 7 XML, FCPXML 1.9, OpenTimelineIO or AAF, with the
  media prepared next to it (copied without re-encoding when possible).
- **Report**: on screen and as CSV, plus snapshots of each difference.

The analysis is saved in a folder next to the reference (`<reference>.shotsync`), so outputs can be generated
later without analysing again (`--analysis`).

## Reporting a problem

Open an **[Issue](../../issues)** and say what you did, what you expected and what happened. Attaching the
program's log file helps a lot (it does not contain your videos):

- Windows: `%LOCALAPPDATA%\ShotSync\shotsync.log`
- macOS: `~/Library/Logs/ShotSync/shotsync.log`
- Linux: `~/.local/state/shotsync/shotsync.log`

## Running from the source code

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

The AAF export uses [pyaaf2](https://github.com/markreidvfx/pyaaf2) (MIT license), bundled in
`shotsync/vendor/aaf2`.

## Usage

The program window (Qt): the two versions, the sync bar, what to review, the outputs with every option, the
advanced settings, the editor and the live output of the program:

```
python -m shotsync.launcher
```

`ShotSync.bat` (Windows), `ShotSync.command` (macOS) and `ShotSync.sh` (Linux) do the same. The window can be switched between English and Spanish.

Command line:

```
python -m shotsync SOURCE REFERENCE [options]
python -m shotsync source.mkv reference.mkv --mkv --project --project-format otio
python -m shotsync --help
```

`--lang es` shows the program messages in Spanish (also `SHOTSYNC_LANG=es`).

## Project layout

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
  locale/es.json     Spanish translation of the messages
  vendor/aaf2        bundled pyaaf2
tests/
  test_units.py      fast unit tests
  test_engines.py    end-to-end checks on a generated synthetic case
  test_ui.py         the windows, without a screen (open, read, edit, save, play)
  test_editmodel.py, test_options.py, test_syncmodel.py
                     the window's logic against results recorded before (tests/fixtures)
  test_*.py          the rest: audio level, equalization, fades, sync choice, project effects, subtitles…
  test_stills.py     the open decoders give the same frames as ffmpeg
  test_applog.py     the log file
```

## Tests

```
pip install pytest
pytest                                  # unit tests and the synthetic end-to-end case
python tests/test_engines.py FOLDER     # end-to-end checks with a detailed report
```


## Development

Code style: `black` and `ruff` (configured in `pyproject.toml`, line length 110).

## Building the portable versions

`.github/workflows/build.yml` builds them on GitHub for each system, runs the tests with them and, when a
version tag is pushed (`git tag v2.0.0 && git push --tags`), publishes the zips and the Windows installer
(`installer/ShotSync.iss`, Inno Setup) in the Releases. A tag with a "-" (`v2.0.0-beta.1`) is published as a
pre-release.

## Licence

ShotSync is free software under the GNU General Public License v3.0 (`LICENSE`). The third-party programs
carried by the portable versions, and their licences, are listed in `THIRD_PARTY_NOTICES.md`.
