"""The long work of the map, in a process of its own at the lowest priority: musiclib's window and the music never
stutter, and whatever else you do on the computer goes first.

    python -m musiclib.songmap.work LIBRARY hear|read|place|afresh

The app starts it through run(), which passes on what it says: one JSON object a line."""
import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

STAGES = {"hear": "Listening to your songs", "read": "Reading the lyrics", "place": "Placing the songs on the map",
          "afresh": "Arranging the whole map afresh"}  # place: the songs there stay where they are, if few are new


def python():
    """The Python that runs musiclib, with a console: pythonw.exe has no output to read."""
    here = Path(sys.executable)
    return str(here.with_name("python.exe") if here.name.lower() == "pythonw.exe" else here)


def run(db_path, stage, count=lambda done, total: None, cancelled=lambda: False):
    """Do one stage, and wait for it. Returns its result, or None if it was cancelled; what is done by then is kept."""
    child = subprocess.Popen([python(), "-m", "musiclib.songmap.work", str(Path(db_path).resolve()), stage],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             encoding="utf-8", errors="replace", cwd=Path(__file__).resolve().parents[2],
                             creationflags=0x08000000 if os.name == "nt" else 0)  # no window
    said, errors, result = queue.Queue(), [], None

    def listen():
        for line in child.stdout:
            said.put(line)
        said.put(None)

    threading.Thread(target=listen, daemon=True).start()
    threading.Thread(target=lambda: errors.extend(child.stderr), daemon=True).start()
    while True:
        try:
            line = said.get(timeout=0.2)
        except queue.Empty:
            line = ""
        if cancelled():
            child.kill()
            child.wait()
            return None
        if line is None:
            break
        if line.startswith("{"):
            news = json.loads(line)
            if "count" in news:
                count(*news["count"])
            result = news.get("result", result)
    if child.wait():
        raise RuntimeError(f"{STAGES[stage]} failed:\n" + "".join(errors[-6:]).strip()[-600:])
    return result


def _lowest_priority():
    if os.name == "nt":
        import ctypes

        kernel = ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()), 0x40)  # IDLE_PRIORITY_CLASS
    else:
        os.nice(19)


def _say(**what):
    print(json.dumps(what), flush=True)


def main(db_path, stage):
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # the work is shared out here; set before numpy loads
    _lowest_priority()
    from ..db import Library
    from . import parts
    from .songs import on_disk
    from .store import Store

    here, models = parts.folder(db_path), parts.models_folder(db_path)
    here.mkdir(parents=True, exist_ok=True)
    lib, store = Library(db_path), Store(here / "heard.db")

    def count(done, total):
        _say(count=[done, total])

    if stage == "hear":
        from . import sound

        _say(result=sound.hear(on_disk(lib), store, models, count))
    elif stage == "read":
        from . import words

        words.read(lib, store, models, count)
    else:
        from . import arrange, sound, words

        songs = on_disk(lib)
        chosen, heard = sound.heard(songs[:arrange.MOST], store)
        if len(chosen) < arrange.FEWEST:
            _say(result=-len(chosen))
            return 0
        try:
            before = json.loads((here / "map.json").read_bytes()) if stage == "place" else None
        except (OSError, ValueError):
            before = None
        made = arrange.build(chosen, heard, sound.style_names(models), *words.read_songs(lib, store), count=count,
                             before=before)
        placed = {s.id for s in chosen}
        made["left_out"] = [s.id for s in songs if s.id not in placed]  # can't be read, or too many: no longer new
        part = here / "map.json.part"
        part.write_text(json.dumps(made, ensure_ascii=False), encoding="utf-8")
        os.replace(part, here / "map.json")  # a map that is open keeps working, and a half-written one is never seen
        _say(result=len(chosen))
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
