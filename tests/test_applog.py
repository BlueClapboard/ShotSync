"""The program's log file (shotsync.applog): where it goes, what it writes, and that it cannot grow without end."""

import logging
import sys
import threading

import pytest

from shotsync import applog


@pytest.fixture()
def fresh_log(tmp_path, monkeypatch):
    monkeypatch.setattr(applog, "folder", lambda: tmp_path / "logs")
    monkeypatch.setattr(applog, "_started", False)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    for h in list(applog.log.handlers):
        applog.log.removeHandler(h)
    yield tmp_path / "logs" / "shotsync.log"
    for h in list(applog.log.handlers):
        h.close()
        applog.log.removeHandler(h)


def flush():
    for h in applog.log.handlers:
        h.flush()


def test_start_writes_the_versions_once(fresh_log):
    applog.start()
    applog.start()  # (a second call changes nothing)
    flush()
    text = fresh_log.read_text(encoding="utf-8")
    assert text.count(" started: ") == 1 and "ShotSync" in text and "Python" in text
    assert sum(isinstance(h, logging.handlers.RotatingFileHandler) for h in applog.log.handlers) == 1


def test_errors_of_threads_are_written(fresh_log):
    applog.start()

    def fails():
        raise ValueError("broken on purpose")

    t = threading.Thread(target=fails, name="worker")
    t.start()
    t.join()
    flush()
    text = fresh_log.read_text(encoding="utf-8")
    assert "Uncaught error in thread worker" in text and "broken on purpose" in text


def test_it_cannot_grow_without_end(fresh_log):
    applog.start()
    (handler,) = [h for h in applog.log.handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert handler.maxBytes == 1_000_000 and handler.backupCount == 1


def test_the_folder_is_the_users_own():
    folder = str(applog.folder())
    assert "ShotSync" in folder or "shotsync" in folder
