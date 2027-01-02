"""Background work: one task at a time on its own thread and database connection, reporting to the status bar's progress
bar through a queue."""
import queue
import threading
import time
from tkinter import messagebox

from .. import youtube_login
from ..db import Library
from .common import _Job, _eta


class Tasks:
    """Methods of gui.App for this part of the window; they run on the App and share its state."""

    _progress_now = None  # (done, total) of the running task, once it has said so

    def run_bg(self, label, fn, on_done=None, cancellable=False):
        """Run fn(lib, job) in a thread with its own DB connection; result shown when done.
        `job(message)` updates the status line, `job.count(done, total)` the progress bar (without it the
        bar just shows activity) and `job.cancel` is set when the user presses Cancel (if `cancellable`)."""
        if self.busy:
            messagebox.showinfo("Busy", "Another task is still running.")
            return
        self.busy = True
        self.status.set(label + " ...")
        job = self._job = _Job(self.q)
        self._progress_start(label, cancellable)

        def work():
            lib = Library(self.db_path)
            try:
                self.q.put(("done", label, fn(lib, job), on_done))
            except Exception as exc:
                self.errors.write(label, exc)
                self.q.put(("error", label, str(exc), None))
            finally:
                lib.close()

        threading.Thread(target=work, daemon=True).start()

    def _progress_start(self, label, cancellable):
        self._progress_label, self._progress_now = label, None
        self._progress_t0 = time.monotonic()
        self.progress_text.set(label)
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self.cancel_btn.configure(state="normal")
        if cancellable:
            self.cancel_btn.pack(side="left", padx=(0, 6), pady=1)
        else:
            self.cancel_btn.pack_forget()
        self.progress_box.pack(side="right", before=self._status_label)  # a long message leaves it its room

    def _progress_count(self, done, total):
        if total <= 0:
            return
        self._progress_now = (done, total)
        self._path_goes()
        if str(self.progress.cget("mode")) != "determinate":
            self.progress.stop()
            self.progress.configure(mode="determinate")
        self.progress.configure(maximum=total, value=done)
        eta = ""
        elapsed = time.monotonic() - self._progress_t0
        if done >= 3 and elapsed > 3 and done < total:
            eta = f" · about {_eta(elapsed / done * (total - done))} left"
        cancelling = self._job is not None and self._job.cancel.is_set()
        self.progress_text.set(f"{'Cancelling... ' if cancelling else ''}{self._progress_label}: {done}/{total}{eta}")

    def _progress_end(self):
        self.progress.stop()
        self.progress_box.pack_forget()
        self.progress_text.set("")
        self._path = None  # the next step, if there is one, says so again

    def _cancel_job(self):
        if self._job is not None and not self._job.cancel.is_set():
            self._job.cancel.set()
            self.cancel_btn.configure(state="disabled")
            self.progress_text.set("Cancelling... (tracks already in progress finish first)")

    def _pump(self):
        """Handle what the background threads and the global hotkeys sent, ten times a second. An error in one message
        goes to the error log; the next ones, and the next time, still come."""
        while not self._closed:
            try:
                message = self.q.get_nowait()
            except queue.Empty:
                break
            try:
                self._handle(*message)
            except Exception as exc:
                self._trouble(f"message: {message[0]}", exc)
        if not self._closed:
            self.after(100, self._pump)

    def _handle(self, kind, *rest):
        if kind == "log":
            self.status.set(rest[0][:200])
        elif kind == "count":
            self._progress_count(*rest)
        elif kind == "hotkey":
            self._hotkey(rest[0])
        elif kind == "tray":
            self._tray_action(rest[0])
        elif kind == "gone":
            self._files_gone(rest[0])
        elif kind == "details":
            self._details_read(*rest)
        elif kind == "folder":
            self._folder_changed(*rest)
        elif kind == "lyrics":
            self._lyrics_news(*rest)
        elif kind == "sound":
            self._sound_loaded()
        elif kind == "map":
            self._map_says(*rest)
        elif kind == "trouble":
            self._say_trouble(rest[0])
        else:
            cancelled = self._job is not None and self._job.cancel.is_set()
            self.busy = False
            self._progress_end()
            top = self.tree.yview()[0]
            self.refresh_playlists()
            self.refresh()
            self.tree.yview_moveto(top)  # the list stays where it was
            if kind == "done" and rest[2]:
                rest[2](rest[1])
            elif kind == "error" and youtube_login.asks(rest[1]):
                self._offer_sign_in(rest[0], rest[1])
            else:
                text = str(rest[1]) + ("\n\n(Cancelled before it finished.)" if cancelled and kind == "done" else "")
                (messagebox.showerror if kind == "error" else messagebox.showinfo)(rest[0], text)
