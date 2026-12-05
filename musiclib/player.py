"""In-app audio player (pygame.mixer) with a queue, seek, volume, shuffle and repeat.

UI-agnostic: the GUI polls `tick()` a few times a second and reads `position()`/`duration`.
pygame's mixer plays mp3, ogg, flac and wav; other containers (m4a, wma, aac) are reported as
unsupported so the caller can hand them to the system player.
"""
import os
import random
import time
from pathlib import Path

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

SUPPORTED = {".mp3", ".ogg", ".flac", ".wav", ".opus"}
COUNT_AFTER = 30.0  # seconds (or half the track, if shorter) before a listen counts as a play


def available():
    try:
        import pygame  # noqa: F401
        return True
    except Exception:
        return False


def is_playable(path) -> bool:
    return bool(path) and Path(path).suffix.lower() in SUPPORTED and os.path.exists(path)


def _length(path):
    try:
        import mutagen

        f = mutagen.File(str(path))
        return float(f.info.length) if f is not None and f.info.length else None
    except Exception:
        return None


class Player:
    def __init__(self, on_change=None, on_play_counted=None, on_unplayable=None):
        """on_change(row|None, state)  - track or play/pause state changed
        on_play_counted(row)           - a listen reached the play-count threshold
        on_unplayable(row, reason)     - a queued track was skipped"""
        self.on_change = on_change or (lambda *a: None)
        self.on_play_counted = on_play_counted or (lambda r: None)
        self.on_unplayable = on_unplayable or (lambda r, why: None)
        self.queue = []          # list of sqlite rows / dicts with local_path
        self.index = -1
        self.shuffle = False
        self.repeat = "off"      # off | all | one
        self.paused = False
        self.volume = 0.8
        self.duration = None
        self._offset = 0.0       # where the current playback segment started (seconds)
        self._counted = False
        self._ready = False
        self._order = []         # play order of queue indices when shuffled
        self._started_at = None
        self.device = None       # name of the chosen output device, None = system default

    # -- mixer ---------------------------------------------------------------------
    def _init_mixer(self, device):
        """Open the mixer on `device` (None = default). On Windows SDL's WASAPI driver refuses some
        endpoints by name ("can't initialize audio client"), so those are retried through DirectSound."""
        import pygame

        if not device:
            return pygame.mixer.init()
        try:
            return pygame.mixer.init(devicename=device)
        except pygame.error:
            if os.name != "nt":
                raise
        saved = os.environ.get("SDL_AUDIODRIVER")
        os.environ["SDL_AUDIODRIVER"] = "directsound"
        try:
            pygame.mixer.init(devicename=device)
        finally:
            if saved is None:
                os.environ.pop("SDL_AUDIODRIVER", None)
            else:
                os.environ["SDL_AUDIODRIVER"] = saved

    def _mixer(self, strict=False):
        import pygame

        if not self._ready:
            try:
                self._init_mixer(self.device)
            except pygame.error:
                if strict or not self.device:
                    raise
                self.device = None  # the saved device is gone (unplugged...): use the default
                self._init_mixer(None)
            self._ready = True
        return pygame.mixer

    def devices(self):
        """Names of the audio output devices (opens the mixer if needed; [] if they cannot be listed)."""
        try:
            from pygame._sdl2 import audio as sdl_audio

            self._mixer()
            return list(sdl_audio.get_audio_device_names(False))
        except Exception:
            return []

    def set_device(self, name):
        """Switch output to `name` (None = system default). Playback carries on from the same spot.
        Raises if the device cannot be opened; the previous device is restored in that case."""
        name = name or None
        if name == self.device:
            return
        previous, row = self.device, self.current
        pos, was_paused, counted = self.position(), self.paused, self._counted
        if self._ready:
            import pygame

            pygame.mixer.music.stop()
            pygame.mixer.quit()
            self._ready = False
        self.device = name
        try:
            self._mixer(strict=True)
        except Exception:
            self.device = previous
            if row is not None:
                self._resume_at(pos, was_paused, counted)
            raise
        if row is not None:
            self._resume_at(pos, was_paused, counted)

    def _resume_at(self, pos, was_paused, counted):
        if self._play_index(self.index, start=pos):
            self._counted = counted
            if was_paused:
                self.pause()

    def close(self):
        if self._ready:
            import pygame

            pygame.mixer.music.stop()
            pygame.mixer.quit()
            self._ready = False

    # -- queue ---------------------------------------------------------------------
    @property
    def current(self):
        return self.queue[self.index] if 0 <= self.index < len(self.queue) else None

    def set_queue(self, rows, start=0):
        """Replace the queue (only tracks that have a local file) and start at `start`
        (an index into the *given* rows)."""
        rows = list(rows)
        first = rows[start] if 0 <= start < len(rows) else None
        self.queue = [r for r in rows if r["local_path"]]
        self._order = list(range(len(self.queue)))
        if self.shuffle:
            random.shuffle(self._order)
        if not self.queue:
            self.stop()
            return False
        if first is not None and first["local_path"]:
            idx = next((i for i, r in enumerate(self.queue) if r["id"] == first["id"]), 0)
            if self.shuffle:
                self._order.remove(idx)
                self._order.insert(0, idx)
            return self._play_index(idx)
        return self._play_index(self._order[0])

    def enqueue(self, rows):
        for r in rows:
            if r["local_path"]:
                self.queue.append(r)
                self._order.append(len(self.queue) - 1)

    def set_shuffle(self, on):
        self.shuffle = bool(on)
        cur = self.index
        self._order = list(range(len(self.queue)))
        if self.shuffle:
            random.shuffle(self._order)
            if cur in self._order:
                self._order.remove(cur)
                self._order.insert(0, cur)

    def _pos_in_order(self):
        try:
            return self._order.index(self.index)
        except ValueError:
            return -1

    # -- transport -------------------------------------------------------------------
    def _play_index(self, idx, start=0.0):
        """Play queue[idx]; skips forward over unplayable files. Returns True if something plays."""
        tried = 0
        while 0 <= idx < len(self.queue) and tried <= len(self.queue):
            row = self.queue[idx]
            path = row["local_path"]
            if is_playable(path):
                try:
                    m = self._mixer()
                    m.music.load(path)
                    m.music.set_volume(self.volume)
                    m.music.play(start=start)
                except Exception as exc:  # corrupt file / no audio device
                    self.on_unplayable(row, str(exc))
                else:
                    self.index = idx
                    self.paused = False
                    self._offset = start
                    self._counted = False
                    self.duration = row["duration"] if row["duration"] else _length(path)
                    if self.duration is None:
                        self.duration = _length(path)
                    self._started_at = time.time()
                    self.on_change(row, "playing")
                    return True
            else:
                reason = "file not found" if not os.path.exists(path or "") else \
                    f"{Path(path).suffix or 'this'} format is not supported by the built-in player"
                self.on_unplayable(row, reason)
            tried += 1
            nxt = self._next_index(idx, auto=True)
            if nxt is None or nxt == idx:
                break
            idx = nxt
        self.stop()
        return False

    def _next_index(self, idx, auto):
        if not self.queue:
            return None
        if auto and self.repeat == "one":
            return idx
        pos = self._order.index(idx) if idx in self._order else -1
        if pos + 1 < len(self._order):
            return self._order[pos + 1]
        if self.repeat == "all" or not auto:
            return self._order[0]
        return None

    def next(self):
        nxt = self._next_index(self.index, auto=False)
        if nxt is not None:
            return self._play_index(nxt)
        return False

    def previous(self):
        """Restart the track if it is past 3 s, otherwise go to the one before."""
        if self.position() > 3.0:
            return self.seek(0)
        pos = self._pos_in_order()
        if pos > 0:
            return self._play_index(self._order[pos - 1])
        if self.repeat == "all" and self._order:
            return self._play_index(self._order[-1])
        return self.seek(0)

    def pause(self):
        if self._ready and self.current is not None and not self.paused:
            self._mixer().music.pause()
            self.paused = True
            self.on_change(self.current, "paused")

    def resume(self):
        if self._ready and self.current is not None and self.paused:
            self._mixer().music.unpause()
            self.paused = False
            self.on_change(self.current, "playing")

    def toggle(self):
        if self.current is None:
            return False
        self.resume() if self.paused else self.pause()
        return True

    def stop(self):
        if self._ready:
            self._mixer().music.stop()
        had = self.current is not None
        self.paused = False
        self.index = -1
        self.duration = None
        self._offset = 0.0
        if had:
            self.on_change(None, "stopped")

    def seek(self, seconds):
        row = self.current
        if row is None:
            return False
        seconds = max(0.0, float(seconds))
        if self.duration:
            seconds = min(seconds, max(self.duration - 0.5, 0.0))
        was_paused = self.paused
        counted = self._counted
        ok = self._play_index(self.index, start=seconds)
        self._counted = counted  # seeking must not let one listen count twice
        if ok and was_paused:
            self.pause()
        return ok

    def set_volume(self, v):
        self.volume = min(1.0, max(0.0, float(v)))
        if self._ready:
            self._mixer().music.set_volume(self.volume)

    def position(self):
        """Seconds into the current track."""
        if not self._ready or self.current is None:
            return 0.0
        played = self._mixer().music.get_pos()  # ms of actual playback since play(), pause-aware
        return self._offset + (max(played, 0) / 1000.0)

    # -- polling -----------------------------------------------------------------------
    def tick(self):
        """Call ~4x/second: counts plays and advances at the end of a track."""
        row = self.current
        if row is None or not self._ready or self.paused:
            return
        pos = self.position()
        threshold = min(COUNT_AFTER, (self.duration or COUNT_AFTER * 2) / 2.0)
        if not self._counted and pos >= threshold:
            self._counted = True
            self.on_play_counted(row)
        if not self._mixer().music.get_busy():
            nxt = self._next_index(self.index, auto=True)
            if nxt is None:
                self.stop()
            else:
                self._play_index(nxt)
