"""How songs sound, as numbers from a model trained on music.

The model is discogs-effnet by the Music Technology Group of Universitat Pompeu Fabra (Alonso-Jimenez, Serra,
Bogdanov, 2022). It turns two seconds of sound into 1280 numbers that are alike for music that is alike, and scores
400 styles.
"""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import numpy as np

from .store import file_stamp

VERSION = 2  # raise it when listen() changes, and everything is heard again
TOGETHER = 4  # songs heard at once
EXCERPTS, EXCERPT_S = (0.2, 0.45, 0.7), 15  # where in the song, and how long
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# What listen() returns, in this order. bright: the average pitch of the sound, as a logarithm.
PARTS = {"sound": 1280, "styles": 400, "bright": 1}


# --------------------------------------------------------------------------
# Preparing the sound the way the model was trained: these numbers are not a choice.
# They follow TensorflowInputMusiCNN and TensorflowPredictEffnetDiscogs in Essentia.
RATE, FRAME, HOP, BANDS = 16000, 512, 256, 96
PATCH, PATCH_HOP = 128, 62  # frames
FREQS = np.fft.rfftfreq(FRAME, 1 / RATE)
WINDOW = np.hanning(FRAME).astype(np.float32)


def mel_filters():
    """Slaney's mel scale: even steps up to 1000 Hz, even ratios above it."""
    step = np.log(6.4) / 27
    top = 15 + np.log(RATE / 2 / 1000) / step
    mels = np.linspace(0, top, BANDS + 2)
    edges = np.where(mels < 15, mels * 200 / 3, 1000 * np.exp(step * (mels - 15)))
    low, middle, high = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    triangles = np.clip(np.minimum((FREQS - low) / (middle - low), (high - FREQS) / (high - middle)), 0, None)
    return (triangles / ((high - low) / 2)).astype(np.float32)


MEL = mel_filters()


def spectrum(sound):
    frames = np.lib.stride_tricks.sliding_window_view(sound, FRAME)[::HOP]
    return np.abs(np.fft.rfft(frames * WINDOW, axis=1)).astype(np.float32) ** 2


def patches(power):
    """Pieces of about two seconds, each half over the one before it."""
    bands = np.log10(1 + 10000 * (power @ MEL.T))
    return np.stack([bands[at:at + PATCH] for at in range(0, len(bands) - PATCH + 1, PATCH_HOP)])


def brightness(power):
    total = power.sum(axis=1)
    loud = total > total.max() * 1e-5
    return float(np.log(power[loud] @ FREQS / total[loud] + 1).mean())


@lru_cache(maxsize=1)
def _model(folder):
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = options.inter_op_num_threads = 1  # several songs at once instead: that is quicker
    return onnxruntime.InferenceSession(str(folder / "discogs-effnet-bsdynamic-1.onnx"), options,
                                        providers=["CPUExecutionProvider"])


def style_names(folder):
    """The 400 styles the model knows, such as 'Hip Hop---Boom Bap'."""
    return json.loads((folder / "discogs-effnet-bs64-1.json").read_text(encoding="utf-8"))["classes"]


def describe(sound, folder):
    power = spectrum(sound)
    if power.sum(axis=1).max() < 1e-4:
        raise ValueError("silent")
    styles, heard = _model(folder).run(["activations", "embeddings"], {"melspectrogram": patches(power)})
    return np.concatenate([heard.mean(0), styles.mean(0), [brightness(power)]])


def excerpt(path, start, seconds=EXCERPT_S):
    done = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-threads", "1", "-ss", f"{start:.2f}", "-t", str(seconds), "-i", path,
         "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-f", "f32le", "-"],
        capture_output=True, creationflags=NO_WINDOW, timeout=60)
    return np.frombuffer(done.stdout, np.float32)


def listen(path, duration, folder):
    """One song as PARTS' numbers in a row: the average of its excerpts."""
    heard = []
    for share in EXCERPTS:
        sound = excerpt(path, max(0, min(duration * share, duration - EXCERPT_S - 1)))
        if len(sound) < RATE * 5:
            continue
        try:
            heard.append(describe(sound, folder))
        except ValueError:
            pass  # a silent stretch
    if not heard:
        raise ValueError("nothing to hear in it")
    return np.mean(heard, axis=0).astype(np.float32)


def still_to_hear(songs, store):
    known = {path: stamp for path, (stamp, _) in store.sounds().items()}
    return [s for s in songs if known.get(s.path) != file_stamp(VERSION, s.path)]


def hear(songs, store, folder, count=lambda done, total: None):
    """Listen to the songs that are new. Returns how many could not be heard."""
    todo, problems = still_to_hear(songs, store), 0
    if todo:
        _model(folder)  # once, before the threads need it

    def work(song):
        try:
            return listen(song.path, song.duration, folder).tobytes(), None
        except Exception as exc:  # a broken file must not end the whole round
            return None, f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(TOGETHER) as pool:
        for n, (song, (numbers, problem)) in enumerate(zip(todo, pool.map(work, todo)), 1):
            store.save_sound(song.path, file_stamp(VERSION, song.path), numbers, problem)
            problems += problem is not None
            count(n, len(todo))
    return problems


def heard(songs, store):
    """(the songs that have been heard, their numbers)"""
    size, known = sum(PARTS.values()), store.sounds()
    found = [(s, np.frombuffer(known[s.path][1], np.float32)) for s in songs
             if s.path in known and known[s.path][1] and known[s.path][0] == file_stamp(VERSION, s.path)]
    found = [(s, numbers) for s, numbers in found if len(numbers) == size]
    return [s for s, _ in found], np.array([numbers for _, numbers in found])
