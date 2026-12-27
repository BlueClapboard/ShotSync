"""New versions on GitHub (shotsync.updates): asked at most once a day at the start (Advanced settings >
Performance: on / off, and "Check now"); a newer one is shown on a thin bar under the top bar. On Windows, the
copy installed with the installer downloads the new installer and runs it (ShotSync closes); the others open
the page of the release."""

from __future__ import annotations

import os
import sys
import tempfile
import time

from PySide6.QtCore import QProcess, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton

from ... import __version__, updates
from .. import theme
from ..i18n import T


class WindowUpdates:
    def _update_bar(self) -> QFrame:
        """The bar of a new version (hidden until there is one; made again with the page, language)."""
        bar = QFrame()
        bar.setObjectName("updbar")
        bar.setStyleSheet(f"QFrame#updbar {{ background:#1d2a3d; border-bottom:1px solid {theme.BORDER}; }}")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(24, 6, 16, 6)
        lay.setSpacing(10)
        self.update_text = QLabel()
        lay.addWidget(self.update_text, 1)
        self.update_btns = []
        for text, fn in ((T("What's new"), self.update_notes), (T("Download"), self.download_update),
                         (T("Skip this version"), self.skip_update)):  # fmt: skip
            b = QPushButton(text)
            b.setStyleSheet("min-height:20px;")
            b.clicked.connect(fn)
            lay.addWidget(b)
            self.update_btns.append(b)
        close = QPushButton("✕")
        close.setFlat(True)
        close.setToolTip(T("Later"))
        close.setStyleSheet(f"QPushButton {{ border:0; background:transparent; color:{theme.MUTED}; padding:0 6px; }}")
        close.clicked.connect(lambda: bar.hide())
        lay.addWidget(close)
        self.update_bar = bar
        self.show_update()
        return bar

    def show_update(self) -> None:
        r, bar = getattr(self, "update_found", None), getattr(self, "update_bar", None)
        if bar is None:
            return
        bar.setVisible(bool(r))
        if r:
            self.update_text.setText(T("A new version is available: {0}").format(r["version"]))

    # --- asking GitHub
    def auto_update_check(self) -> None:
        if str(self.settings.value("updates/check", "true")).lower() != "true":
            return
        if updates.due(float(self.settings.value("updates/last", 0) or 0), time.time()):
            self.check_updates(manual=False)

    def _network(self):
        """The connection to GitHub (made once). On Windows with the encryption of Windows (Schannel), not
        with OpenSSL: Qt takes the OpenSSL it finds in the system (one installed by another program, in
        system32) and, with the one of Python already loaded (the same file name, another version), the two
        mix and the program closes in the middle of the connection (access violation)."""
        from PySide6.QtNetwork import QNetworkAccessManager, QSslSocket

        if getattr(self, "_net", None) is None:
            if sys.platform == "win32":
                QSslSocket.setActiveBackend("schannel")  # (before any use of encryption; False: as it was)
            self._net = QNetworkAccessManager(self)
        return self._net

    def check_updates(self, manual: bool = True) -> None:
        from PySide6.QtNetwork import QNetworkRequest

        req = QNetworkRequest(QUrl(updates.API))
        req.setRawHeader(b"User-Agent", f"ShotSync/{__version__}".encode())
        req.setRawHeader(b"Accept", b"application/vnd.github+json")
        req.setTransferTimeout(10000)
        reply = self._network().get(req)
        reply.finished.connect(lambda: self._update_reply(reply, manual))

    def _update_reply(self, reply, manual: bool) -> None:
        import json

        from PySide6.QtNetwork import QNetworkReply

        reply.deleteLater()
        try:
            if reply.error() != QNetworkReply.NoError:
                raise ValueError(reply.errorString())
            releases = json.loads(bytes(reply.readAll()).decode("utf-8"))
        except ValueError:
            if manual:
                self.toast(T("Could not check for updates (no connection?)"), 5000)
            return
        self.found_update(releases, manual)

    def found_update(self, releases: list, manual: bool) -> None:
        self.settings.setValue("updates/last", time.time())
        r = updates.pick(releases, __version__)
        if r and (manual or r["version"] != str(self.settings.value("updates/skip", "") or "")):
            self.update_found = r
            self.show_update()
        elif manual:
            self.toast(T("ShotSync is up to date ({0})").format(__version__), 4000)

    # --- the buttons of the bar
    def update_notes(self) -> None:
        QDesktopServices.openUrl(QUrl(self.update_found["url"]))

    def skip_update(self) -> None:
        self.settings.setValue("updates/skip", self.update_found["version"])
        self.update_found = None
        self.show_update()

    def download_update(self) -> None:
        """The installed copy (Windows): the new installer downloaded and run; else the page of the release."""
        r = self.update_found
        if not (updates.installed() and r.get("setup")):
            QDesktopServices.openUrl(QUrl(r["url"]))
            return
        if self.job is not None:
            self.toast(T("a process is already running"), 5000)
            return
        if getattr(self, "_download", None) is not None:
            return
        from PySide6.QtNetwork import QNetworkRequest

        path = os.path.join(tempfile.gettempdir(), f"ShotSync-Setup-{r['version']}.exe")
        try:
            out = open(path + ".part", "wb")  # noqa: SIM115 (closed when the download ends)
        except OSError as e:
            self.toast(str(e), 5000)
            return
        req = QNetworkRequest(QUrl(r["setup"]))
        req.setRawHeader(b"User-Agent", f"ShotSync/{__version__}".encode())
        reply = self._network().get(req)
        self._download = (reply, out, path)
        for b in self.update_btns:
            b.setEnabled(False)
        reply.readyRead.connect(lambda: out.write(bytes(reply.readAll())))
        reply.downloadProgress.connect(self._download_progress)
        reply.finished.connect(self._downloaded)
        self.update_text.setText(T("Downloading version {0}…").format(r["version"]))

    def _download_progress(self, got: int, total: int) -> None:
        if total > 0 and getattr(self, "update_text", None) is not None:
            v = self.update_found["version"]
            self.update_text.setText(T("Downloading version {0}… {1} %").format(v, int(got * 100 / total)))

    def _downloaded(self) -> None:
        from PySide6.QtNetwork import QNetworkReply

        reply, out, path = self._download
        self._download = None
        out.write(bytes(reply.readAll()))
        out.close()
        reply.deleteLater()
        for b in self.update_btns:
            b.setEnabled(True)
        self.show_update()
        if reply.error() != QNetworkReply.NoError:
            self.toast(T("The download failed: {0}").format(reply.errorString()), 6000)
            return
        try:
            os.replace(path + ".part", path)
        except OSError as e:
            self.toast(str(e), 6000)
            return
        v = self.update_found["version"]
        if not self.confirm(T("Update ShotSync"), T("ShotSync will close and version {0} will be installed. Then it "
                                                    "opens again.").format(v), T("Update")):  # fmt: skip
            return
        if not self.close():  # (the editor with changes not saved: the person said no)
            return
        if not QProcess.startDetached(path, ["/SILENT", "/SP-", "/NOCANCEL"]):
            self.show()
            self.toast(T("The installer could not be opened"), 6000)
            return
        QApplication.quit()
