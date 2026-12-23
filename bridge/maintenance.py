"""Trabajador de mantenimiento: sesiones pendientes y copias de seguridad automáticas."""
from __future__ import annotations

import logging
import threading
import time

LOG = logging.getLogger("bookbridgegr.maintenance")


class MaintenanceWorker:
    """Un único hilo demonio que drena la cola de sesiones y hace backups periódicos."""

    def __init__(self, service, interval: float | None = None):
        self.service = service
        if interval is None:
            interval = getattr(service.config, "maintenance_interval_seconds", 15.0)
        try:
            self.interval = max(0.2, float(interval or 15.0))
        except (TypeError, ValueError):
            self.interval = 15.0
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self.last_run = None
        self.last_error = None
        self.last_backup = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.service._worker = self
        self._thread = threading.Thread(target=self._loop, name="bookbridgegr-maintenance",
                                        daemon=True)
        self._thread.start()

    def wake(self):
        self._wake.set()

    def stop(self, timeout: float = 5.0):
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout)
        self._thread = None
        if getattr(self.service, "_worker", None) is self:
            self.service._worker = None

    def run_once(self, now: int | None = None) -> dict:
        outcome = {"sessions": None, "backup": None, "error": None}
        try:
            sessions = self.service.drain_pending_sessions()
            outcome["sessions"] = sessions
            if sessions.get("error") and sessions.get("pending", 0) > 0:
                self.last_error = sessions.get("error")
            else:
                self.last_error = None
        except Exception as err:  # noqa: BLE001 - el worker no debe morir
            self.last_error = str(err)
            outcome["error"] = str(err)
            LOG.exception("Error drenando sesiones pendientes")
        try:
            backup = self.service.backup_if_due(now)
            outcome["backup"] = backup
            if backup:
                self.last_backup = backup
        except Exception as err:  # noqa: BLE001
            self.last_error = str(err)
            if not outcome["error"]:
                outcome["error"] = str(err)
            LOG.exception("Error creando la copia de seguridad")
        self.last_run = time.time()
        return outcome

    def _loop(self):
        self.run_once()
        while not self._stop.is_set():
            self._wake.wait(self.interval)
            self._wake.clear()
            if self._stop.is_set():
                break
            self.run_once()
