"""Takes out of the portable folder what ShotSync does not use, then checks that what it uses still works.
Run by .github/workflows/build.yml with the portable Python itself: python trim_portable.py <portable folder>
(Apple Silicon, put together on an Intel Mac: with the Python of that Mac, as its own cannot run there).

What goes:
- Qt: the modules the program does not use (web browser, PDF, QML/Quick, 3D, charts, Bluetooth, sensors...),
  their plugins, the Qt tools (Designer, Linguist, Assistant...), the QML imports, the headers and the
  translations of Qt (the program has its own; the file dialogs are the system's).
  The program uses Qt Core, Gui, Widgets, Multimedia (all its plugins stay), Network and Svg. On Windows also
  Qt's OpenSSL backend: Qt has none of its own and would load an OpenSSL installed by another program (the
  connection uses the encryption of Windows, Schannel).
- MKVToolNix: everything but mkvmerge, the libraries it loads and the licences.
- Python: its own tests, tkinter/Tcl/Tk, IDLE, turtle, ensurepip, the headers; the tests of numpy and scipy;
  OpenCV's video reader (opencv_videoio_ffmpeg: the program reads no video with OpenCV). pip stays (it installs
  the CUDA component)."""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
import sysconfig

APP = os.path.abspath(sys.argv[1])
WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
# Run with the portable Python itself; if not, the folder is for another processor (Apple Silicon put together on
# an Intel Mac): its Python cannot run here, so its folders are found in it and the final check is not made.
OWN = os.path.realpath(sys.prefix) == os.path.realpath(os.path.join(APP, "python"))

# Qt modules not used (the start of their names after "lib", "Qt6" or "Qt"): files, folders and frameworks
UNUSED_QT = ("WebEngine", "WebChannel", "WebSockets", "WebView", "Pdf", "Qml", "Quick", "3D", "Charts",
             "DataVisualization", "Graphs", "Designer", "UiTools", "UiPlugin", "Help", "Bluetooth", "Nfc",
             "Positioning", "Location", "Sensors", "SerialPort", "SerialBus", "RemoteObjects", "Scxml",
             "StateMachine", "TextToSpeech", "VirtualKeyboard", "HttpServer", "SpatialAudio", "ShaderTools",
             "Sql", "NetworkAuth", "Protobuf", "Grpc", "AxContainer", "AxBase", "Lottie", "LabsAnimation",
             "LabsFolderListModel", "LabsQmlModels", "LabsSettings", "LabsSharedImage", "LabsWavefrontMesh",
             "MultimediaQuick", "WaylandCompositor", "JsonRpc", "LanguageServer", "Bodymovin",
             "QuickTest", "Linguist", "Assistant")  # fmt: skip
UNUSED_PLUGINS = ("sqldrivers", "position", "sensors", "qmltooling", "geoservices", "webview", "texttospeech",
                  "designer", "sceneparsers", "renderers", "geometryloaders", "assetimporters", "canbus",
                  "scxmldatamodel", "virtualkeyboard", "renderplugins", "qmllint", "qmlls", "help",
                  "wayland-graphics-integration-server", "wayland-hardware-layer-integration",
                  "wayland-shell-integration-server")  # fmt: skip
QT_TOOLS = re.compile(r"^(designer|linguist|assistant|lupdate|lrelease|lconvert|qmlformat|qmllint|qmlls|qmlcachegen|"
                      r"qmlimportscanner|qmltyperegistrar|qmlsc|qmlprofiler|qml|balsam|balsamui|qsb|svgtoqml|"
                      r"androiddeployqt|rcc|uic|moc|qtdiag|qtpaths|qtwaylandscanner|meshdebug|"
                      r"QtWebEngineProcess)(\.exe)?$|^(Designer|Linguist|Assistant|QtWebEngineProcess)\.app$")  # fmt: skip
removed = 0


def size(path: str) -> int:
    if os.path.isfile(path) or os.path.islink(path):
        return os.lstat(path).st_size
    return sum(os.lstat(os.path.join(a, f)).st_size for a, _d, fs in os.walk(path) for f in fs)


def remove(path: str) -> None:
    global removed
    if not os.path.lexists(path):
        return
    removed += size(path)
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def module_name(name: str) -> str:
    n = name[3:] if name.startswith("lib") else name
    for p in ("Qt6", "Qt"):
        if n.startswith(p):
            return n[len(p):]
    return ""


def unused_qt(name: str) -> bool:
    m = module_name(name)
    return bool(m) and m.startswith(UNUSED_QT)


def lib_paths() -> tuple:
    """The standard library and the site-packages of the portable Python."""
    if OWN:
        p = sysconfig.get_paths()
        return p["stdlib"], p["purelib"]
    std = glob.glob(os.path.join(APP, "python", "lib", "python3.*"))[0]
    return std, os.path.join(std, "site-packages")


def trim_qt() -> None:
    qt = os.path.join(lib_paths()[1], "PySide6")
    for a, ds, fs in os.walk(qt, topdown=True):
        for d in list(ds):
            p = os.path.join(a, d)
            if (unused_qt(d) or QT_TOOLS.match(d) or d in ("qml", "translations", "include", "typesystems",
                                                         "glue", "examples", "metatypes", "libexec", "resources")
                    or (os.path.basename(a) == "plugins" and d in UNUSED_PLUGINS)):  # fmt: skip
                remove(p)
                ds.remove(d)
        for f in fs:
            if unused_qt(f) or QT_TOOLS.match(f) or (WIN and f.lower() == "qopensslbackend.dll"):
                remove(os.path.join(a, f))


def deps_linux(binary: str, libdir: str) -> set:
    env = dict(os.environ, LD_LIBRARY_PATH=libdir)
    out = subprocess.run(["ldd", binary], capture_output=True, text=True, env=env).stdout
    return {os.path.realpath(m.group(1)) for m in re.finditer(r"=>\s*(\S+)\s", out)}


def deps_mac(start: str, root: str) -> set:
    """The files inside ``root`` that ``start`` loads, directly or through the others (by their file name)."""
    files = {}
    for a, _d, fs in os.walk(root):
        for f in fs:
            files.setdefault(f, []).append(os.path.join(a, f))
    keep, todo = set(), [start]
    while todo:
        b = todo.pop()
        if b in keep:
            continue
        keep.add(b)
        out = subprocess.run(["otool", "-L", b], capture_output=True, text=True).stdout.splitlines()[1:]
        for line in out:
            ref = line.strip().split(" (")[0]
            for p in files.get(os.path.basename(ref), []):
                todo.append(os.path.realpath(p))
    return keep


def trim_mkvtoolnix() -> None:
    tools = os.path.join(APP, "tools")
    licence = re.compile(r"(copying|license|licence)", re.IGNORECASE)
    if WIN:
        root, keep = os.path.join(tools, "mkvtoolnix"), set()
        keep.add(os.path.realpath(os.path.join(root, "mkvmerge.exe")))
    elif MAC:
        root = os.path.join(tools, "MKVToolNix.app")
        keep = deps_mac(os.path.realpath(os.path.join(root, "Contents", "MacOS", "mkvmerge")), root)
    else:
        root = os.path.join(tools, "mkvtoolnix")
        exe = os.path.join(root, "usr", "bin", "mkvmerge")
        keep = {os.path.realpath(exe)} | deps_linux(exe, os.path.join(root, "usr", "lib"))
    frameworks = {p.split(".framework")[0] for p in keep if ".framework" in p}
    for a, _d, fs in os.walk(root):
        for f in fs:
            p = os.path.join(a, f)
            rp = os.path.realpath(p)
            if rp in keep or licence.search(f) or (".framework" in rp and rp.split(".framework")[0] in frameworks):
                continue
            if os.path.islink(p) and rp in keep:
                continue
            remove(p)
    for a, ds, _f in sorted(os.walk(root, topdown=False), key=lambda w: -len(w[0])):
        for d in ds:
            p = os.path.join(a, d)
            if os.path.isdir(p) and not os.path.islink(p) and not os.listdir(p):
                os.rmdir(p)


def trim_python() -> None:
    std, site = lib_paths()
    for d in ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "unittest/test"):
        remove(os.path.join(std, d))
    remove(os.path.join(std, "turtle.py"))
    py = os.path.join(APP, "python")
    for a, ds, fs in os.walk(py):
        for d in list(ds):
            if re.match(r"^(tcl\d|tk\d|tcl$|include$|share$|tix)", d) and not a.startswith(site):
                remove(os.path.join(a, d))
                ds.remove(d)
        for f in fs:
            if re.match(r"^(_tkinter|tcl\d|tk\d|libtcl|libtk).*", f) or f.endswith(".a"):
                remove(os.path.join(a, f))
    for pkg in ("numpy", "scipy"):
        base = os.path.join(site, pkg)
        for a, ds, _f in os.walk(base):
            for d in list(ds):
                if d == "tests":
                    remove(os.path.join(a, d))
                    ds.remove(d)
    cv2 = os.path.join(site, "cv2")
    for f in os.listdir(cv2) if os.path.isdir(cv2) else []:
        if f.startswith("opencv_videoio_ffmpeg"):
            remove(os.path.join(cv2, f))


def check() -> None:
    """What the program uses still works: the libraries, Qt (window, icons, sound devices, network) and mkvmerge."""
    if not OWN:
        print("check: not made (the folder is for another processor: its programs cannot run here)")
        return
    code = ("import os; os.environ['QT_QPA_PLATFORM'] = 'offscreen'\n"
            "import numpy, scipy.signal, scipy.stats, cv2, av\n"
            "from PySide6.QtWidgets import QApplication, QWidget\n"
            "from PySide6.QtGui import QPixmap\n"
            "from PySide6.QtSvg import QSvgRenderer\n"
            "from PySide6.QtMultimedia import QMediaDevices, QAudioFormat\n"
            "from PySide6.QtNetwork import QNetworkAccessManager\n"
            "from PySide6.QtTest import QTest\n"
            "app = QApplication([]); w = QWidget(); w.show()\n"
            "assert QSvgRenderer(b'<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"4\" height=\"4\"/>').isValid()\n"
            "for f in ('icon.ico', 'icon.png'): assert not QPixmap(os.path.join('shotsync', 'ui', f)).isNull(), f\n"
            "print('audio outputs:', len(QMediaDevices.audioOutputs())); QNetworkAccessManager()\n"
            "print('qt ok')\n")  # fmt: skip
    subprocess.run([sys.executable, "-c", code], cwd=APP, check=True)
    mkv = os.path.join(APP, "tools", "mkvtoolnix", "mkvmerge.exe") if WIN else os.path.join(APP, "tools", "mkvmerge")
    subprocess.run([mkv, "--version"], check=True)


def biggest(n: int = 25) -> None:
    rows = []
    for a, ds, _f in os.walk(APP):
        for d in ds:
            p = os.path.join(a, d)
            rows.append((size(p), os.path.relpath(p, APP)))
    for s, p in sorted(rows, reverse=True)[:n]:
        print(f"{s / 1e6:8.1f} MB  {p}")


if __name__ == "__main__":
    before = size(APP)
    trim_qt()
    trim_mkvtoolnix()
    trim_python()
    after = size(APP)
    print(f"portable folder: {before / 1e6:.0f} MB -> {after / 1e6:.0f} MB ({removed / 1e6:.0f} MB taken out)")
    biggest()
    check()
