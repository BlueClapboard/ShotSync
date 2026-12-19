# ShotSync

ShotSync synchronises the audio and subtitles of one version of a video (the **source**) with another
version of the same video (the **reference**): a different edit, a different frame rate (e.g. PAL 25 fps vs
23.976 fps), a different master or an analogue capture.

It compares both versions frame by frame, finds the segments they share, measures the audio offset of each
segment by its waveform and builds a synchronised audio track that fills the unmatched ranges with the
reference audio (loudness-matched).

**[Español](#español)** · **[English](#download-and-run)**

## Download and run

Download the zip for your system from the **[Releases](../../releases/latest)** page. Each one is portable:
it carries Python, the libraries (Qt included), ffmpeg/ffprobe and MKVToolNix, so nothing else has to be installed.

| System | File | To start it |
|---|---|---|
| Windows 10/11 (64-bit) | `ShotSync-Windows.zip` | unzip and double-click `ShotSync.bat` |
| macOS, Apple Silicon (M1 and later) | `ShotSync-macOS-AppleSilicon.zip` | unzip, right-click `ShotSync.command` → **Open** (the first time) |
| macOS, Intel | `ShotSync-macOS-Intel.zip` | the same |
| Linux (x86-64, glibc 2.28 or later) | `ShotSync-Linux.zip` | unzip and run `./ShotSync.sh` |

ShotSync opens in its own window (nothing leaves the computer). The folder can be moved
anywhere, also to an external drive.

**macOS:** the programs are not signed by Apple, so the first time macOS says that `ShotSync.command`
"cannot be opened". Right-click it and choose **Open** (or *System Settings → Privacy & Security → Open
Anyway*). After that it starts with a double click.

## Español

ShotSync sincroniza el audio y los subtítulos de una versión de una película (el **origen**) con otra
versión de la misma película (el **destino**): otro montaje, otra velocidad (PAL 25 fps frente a 23,976 fps),
otro máster o una captura analógica.

### Descargar y usar

Descarga el zip de tu sistema en **[Releases](../../releases/latest)**. Es portable: lleva dentro Python,
las librerías (Qt incluido), ffmpeg/ffprobe y MKVToolNix, así que no hay que instalar nada más.

| Sistema | Fichero | Para abrirlo |
|---|---|---|
| Windows 10/11 (64 bits) | `ShotSync-Windows.zip` | descomprimir y doble clic en `ShotSync.bat` |
| macOS, Apple Silicon (M1 y posteriores) | `ShotSync-macOS-AppleSilicon.zip` | descomprimir, clic derecho en `ShotSync.command` → **Abrir** (la primera vez) |
| macOS, Intel | `ShotSync-macOS-Intel.zip` | igual |
| Linux (x86-64, glibc 2.28 o posterior) | `ShotSync-Linux.zip` | descomprimir y ejecutar `./ShotSync.sh` |

El programa se abre en su propia ventana (nada sale del ordenador) y se puede usar en español o
en inglés. La carpeta se puede mover a cualquier sitio, también a un disco externo.

**macOS:** los programas no están firmados por Apple, así que la primera vez macOS dice que `ShotSync.command`
"no se puede abrir". Haz clic derecho sobre él y elige **Abrir** (o *Ajustes del Sistema → Privacidad y
seguridad → Abrir igualmente*). Después ya se abre con doble clic.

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

The analysis is saved as `<reference>.analysis.json`, so outputs can be generated later without analysing again
(`--analysis`).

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
  locale/es.json     Spanish translation of the messages
  vendor/aaf2        bundled pyaaf2
tests/
  test_units.py      fast unit tests
  test_engines.py    end-to-end checks on a generated synthetic case
  test_ui.py         the windows, without a screen (open, read, edit, save, play)
  test_editmodel.py, test_options.py, test_syncmodel.py
                     the window's logic against results recorded before (tests/fixtures)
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
version tag is pushed (`git tag v2.0.0 && git push --tags`), publishes the zips in the Releases.

## Licence

ShotSync is free software under the GNU General Public License v3.0 (`LICENSE`). The third-party programs
carried by the portable versions, and their licences, are listed in `THIRD_PARTY_NOTICES.md`.
