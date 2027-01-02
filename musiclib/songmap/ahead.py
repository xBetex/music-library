"""Listens ahead through a whole song, so that the trip knows what is coming: its beats, how full it is, and its
drops."""

import subprocess
from functools import lru_cache

import numpy as np

RATE, FRAME, HOP = 11025, 1024, 256
FPS = RATE / HOP
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
STEPS = 10  # how often a second the energy is given
LOW, MIDDLE = (30, 150), (150, 2500)  # Hz


def _smooth(x, seconds, fps=FPS):
    """The average around each moment; at the ends, of what there is."""
    size = max(1, int(seconds * fps)) | 1
    ones = np.ones(size)
    return np.convolve(x, ones, "same") / np.convolve(np.ones(len(x)), ones, "same")


def _level(power):
    """From 0 for the quiet parts of the song to 1 for the full ones."""
    loud = 10 * np.log10(power + power.max() * 1e-6 + 1e-12)
    low, high = np.percentile(loud, (10, 95))
    return np.clip((loud - low) / max(high - low, 6), 0, 1)


def peaks(x, apart):
    """Where x is higher than anywhere within `apart` steps."""
    padded = np.pad(x, apart, constant_values=-np.inf)
    around = np.lib.stride_tricks.sliding_window_view(padded, 2 * apart + 1)
    return np.flatnonzero((x == around.max(axis=1)) & (around.argmax(axis=1) == apart))


def describe(sound):
    if len(sound) < RATE * 2:
        return {"steps": STEPS, "energy": [], "beats": [], "drops": []}
    sound = np.pad(sound, (FRAME // 2, FRAME))  # so that a frame stands for its middle
    frames = np.lib.stride_tricks.sliding_window_view(sound, FRAME)[::HOP]
    window, freqs = np.hanning(FRAME).astype(np.float32), np.fft.rfftfreq(FRAME, 1 / RATE)
    bands = [np.flatnonzero((freqs >= a) & (freqs < b)) for a, b in (LOW, MIDDLE)]
    low, middle, total = [], [], []
    for at in range(0, len(frames), 2048):  # in pieces, to stay small in memory
        power = np.abs(np.fft.rfft(frames[at:at + 2048] * window, axis=1)) ** 2
        low.append(power[:, bands[0]].sum(1))
        middle.append(power[:, bands[1]].sum(1))
        total.append(power.sum(1))
    low, middle, total = map(np.concatenate, (low, middle, total))
    seconds = np.arange(len(total)) / FPS

    # Beats: where the bass, and a little the middle, suddenly gets louder.
    rise = np.zeros(len(total))
    for band, weight in ((low, 1.0), (middle, 0.5)):
        loud = np.log(band + band.max() * 1e-4 + 1e-12)
        rise[1:] += weight * np.maximum(np.diff(loud), 0)
    rise = _smooth(rise, 0.05)
    usual = _smooth(rise, 3)
    at = peaks(rise, int(0.18 * FPS))
    at = at[(rise[at] > 1.6 * usual[at]) & (rise[at] > 0.05 * rise.max())]
    strength = np.clip(rise[at] / (np.percentile(rise[at], 90) if len(at) else 1), 0, 1)

    # Drops: where the next seconds are much fuller than the last ones, in the bass above all.
    full = 0.65 * _smooth(_level(_smooth(low, 0.4)), 0.5) + 0.35 * _smooth(_level(_smooth(total, 0.4)), 0.5)
    span = int(4 * FPS)
    drops = []
    if len(full) > 2 * span:
        sums = np.concatenate([[0], np.cumsum(full)])
        middle_at = np.arange(span, len(full) - span)
        jump = (sums[middle_at + span] - 2 * sums[middle_at] + sums[middle_at - span]) / span
        found = peaks(jump, int(8 * FPS))
        drops = [round(float(seconds[middle_at[i]]), 2) for i in found if jump[i] > 0.28]

    energy = np.interp(np.arange(0, seconds[-1], 1 / STEPS), seconds, _smooth(_level(_smooth(total, 0.5)), 1.5))
    return {"steps": STEPS, "energy": [round(float(v), 2) for v in energy],
            "beats": [[round(float(seconds[i]), 3), round(float(s), 2)] for i, s in zip(at, strength)], "drops": drops}


@lru_cache(maxsize=64)
def scan(path):
    done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", "0:a:0", "-ac", "1",
                           "-ar", str(RATE),
                           "-f", "f32le", "-"], capture_output=True, creationflags=NO_WINDOW, timeout=60)
    return describe(np.frombuffer(done.stdout, np.float32))
