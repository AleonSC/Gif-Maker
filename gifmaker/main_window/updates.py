"""Finding newer releases of GifMaker and installing them. updater.py does the work."""

import os
import threading
import webbrowser
from tkinter import messagebox

from .. import theme
from .. import ui_thread
from .. import updater
from ..tooltip import Tooltip
from ..version import __version__


class UpdatesMixin:
    def _init_updates(self):
        self.new_release = None  # a newer release, once found
        self.running_mutex = updater.mark_running()
        self._report_last_update()
        if updater.can_update():
            threading.Thread(target=self._check_for_update, daemon=True).start()
        test_setup = os.environ.get("GIFMAKER_TEST_UPDATE")
        if test_setup:  # the build's update test: install this setup as if clicked
            self.root.after(3000, lambda: self._run_installer(test_setup, "test"))

    def _check_for_update(self):
        try:
            found = updater.check()
        except (OSError, ValueError, KeyError):
            return  # offline, or GitHub is busy: try again next time
        if found:
            ui_thread.call(lambda: self._update_found(found))

    def _update_found(self, found):
        self.new_release = found
        self.library.show_update(found)
        self.update_btn.config(text=f"Update to {found['version']}")
        self.update_btn.pack(side="right", padx=(10, 0))
        Tooltip(self.update_btn, "A newer GifMaker is out: click to install it "
                                 "(GifMaker restarts)" if updater.is_installed() else
                                 "A newer GifMaker is out: click to open its download page")

    def install_update(self):
        """Download the new installer and run it; it replaces and restarts the app."""
        found = self.new_release
        if not updater.is_installed() or not found["setup_url"]:
            webbrowser.open(found["page"])  # a portable copy: download it by hand
            return
        if self.busy:
            self.status.set("Wait for the save to finish (or cancel it) before updating.")
            return
        lost = f"\n\nYour {len(self.sections)} section(s) will be lost." if self.sections else ""
        if not messagebox.askyesno("Update GifMaker",
                                   f"Download and install GifMaker {found['version']}? It closes "
                                   f"and opens again when it's done.{lost}"):
            return
        self.update_btn.config(state="disabled")

        def progress(frac):
            ui_thread.call(lambda: self.status.set(f"Downloading the update... {frac:.0%}"))

        def work():
            try:
                path = updater.download(found, progress)
            except OSError as e:
                ui_thread.call(lambda e=e: self._update_failed(e))
                return
            ui_thread.call(lambda: self._run_installer(path))

        self.status.set("Downloading the update...")
        threading.Thread(target=work, daemon=True).start()

    def _update_failed(self, error):
        self.update_btn.config(state="normal")
        self.status.set(f"Couldn't download the update: {error}")

    def _run_installer(self, path, version=None):
        version = version or (self.new_release or {}).get("version", "")
        theme.save_setting("pending_update", {"from": __version__, "to": version})
        try:
            updater.install(path)
        except OSError as e:
            theme.save_setting("pending_update", None)
            self._update_failed(e)
            return
        self.close()

    def _report_last_update(self):
        """Say how the update started last time went (it runs while the app is closed)."""
        pending = theme.load_setting("pending_update", None)
        if not isinstance(pending, dict):
            return
        theme.save_setting("pending_update", None)
        if __version__ != pending.get("from"):
            self.status.set(f"Updated to {__version__}.")
            return
        detail = ""
        try:
            with open(updater.log_path(), encoding="utf-8", errors="replace") as f:
                lines = [l.strip() for l in f if l.strip()]
            errors = [l for l in lines if "error" in l.lower() or "abort" in l.lower()]
            detail = (errors or lines or [""])[-1].split(" ", 2)[-1].strip()[:160]
        except OSError:
            pass
        self.status.set(f"The update to {pending.get('to') or 'the new version'} didn't install"
                        + (f" ({detail})" if detail else "") + ". Click Update to try again.")
