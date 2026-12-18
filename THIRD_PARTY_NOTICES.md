# Third-party software

ShotSync is licensed under the GNU General Public License v3.0 (see `LICENSE`).

The portable versions published in the Releases of this repository also carry the following programs and
libraries, each under its own licence. ShotSync runs ffmpeg, ffprobe and mkvmerge as separate
programs; it does not include their code.

| Software | Licence | Source code |
|---|---|---|
| **FFmpeg** (ffmpeg, ffprobe). Windows and Linux builds by BtbN; macOS builds by Martin Riedl | GPL v3 (these builds include GPL libraries) | https://ffmpeg.org/download.html · https://github.com/BtbN/FFmpeg-Builds · https://ffmpeg.martin-riedl.de |
| **MKVToolNix** (mkvmerge), by Moritz Bunkus | GPL v2 | https://mkvtoolnix.download/source.html |
| **Python** (python-build-standalone) | PSF License | https://www.python.org · https://github.com/astral-sh/python-build-standalone |
| **NumPy** | BSD 3-Clause | https://github.com/numpy/numpy |
| **SciPy** | BSD 3-Clause | https://github.com/scipy/scipy |
| **OpenCV** (opencv-python-headless) | Apache 2.0 | https://github.com/opencv/opencv-python |
| **PySide6** (Qt for Python: the program window, the editor and the preview) | LGPL v3 (Qt and PySide6; some Qt modules also under other open licences) | https://wiki.qt.io/Qt_for_Python · https://code.qt.io/cgit/pyside/pyside-setup.git |
| **PyAV** (av: the editor's pictures; its wheels include their own FFmpeg libraries, LGPL builds) | BSD 3-Clause (PyAV); LGPL v2.1 or later (its FFmpeg) | https://github.com/PyAV-Org/PyAV |
| **pyaaf2** (bundled in `shotsync/vendor/aaf2`) | MIT | https://github.com/markreidvfx/pyaaf2 |

The exact version of each one is the one shown by the program itself (for example `tools/ffmpeg -version`).
The full texts of the licences of the Python libraries are inside `python/` (in each package's
`*.dist-info` folder).
