"""The stars of the map as a picture for musiclib's own window. Drawn with numpy alone, in a few hundredths of a second."""
import numpy as np

SPACE = np.array([7, 9, 15], np.float32)
WARM, MID, COOL = (np.array(c, np.float32) for c in ((235, 98, 99), (214, 214, 214), (51, 140, 237)))  # as on the page
AWAY = 3.2     # how far the eye is from the middle; the songs lie within about 1 of it
SMALLEST, LARGEST = 2, 7  # pixels: half the width of a star
COARSEST = 1.5  # the same in a coarse picture: smaller ones would blink as they pass from one pixel to the next


def colours(bright):
    """From warm sounds to bright ones, as on the page."""
    t = np.asarray(bright, np.float32)[:, None]
    return np.where(t < 0.5, WARM + (MID - WARM) * t * 2, MID + (COOL - MID) * (t * 2 - 1))


def project(points, yaw, pitch, zoom, pan, width, height):
    """(x, y, nearness) of each point on a picture this large; nearness is about 1 in the middle and more in front."""
    s, c, sp, cp = np.sin(yaw), np.cos(yaw), np.sin(pitch), np.cos(pitch)
    x, y, z = points[:, 0], points[:, 1], points[:, 2]
    across, deep = x * c + z * s, z * c - x * s
    up, front = y * cp - deep * sp, y * sp + deep * cp
    near = AWAY / np.maximum(AWAY - front, 0.2)
    scale = zoom * min(width, height) * 0.46 * near
    return np.stack([width / 2 + pan[0] + across * scale, height / 2 + pan[1] - up * scale, near], 1)


def picture(seen, tint, size, lit, width, height, coarse=1):
    """The picture as a PPM file, which Tk reads without any help. `seen`: what project() gave; `size` and `lit`: of each
    star, about 1 and from 0 to 1. `coarse`: 2 for one of half the width and height (rounded up), in much less time."""
    wheres, shines, whose = [], [], []
    radius = np.clip(size * seen[:, 2] * min(width, height) / 190, SMALLEST, LARGEST)
    if coarse > 1:
        radius = np.maximum(radius / coarse, COARSEST)
    seen = seen / np.array([coarse, coarse, 1], np.float32)
    width, height = -(-width // coarse), -(-height // coarse)
    strength = lit * np.clip(seen[:, 2] ** 2 * 0.85, 0.3, 1.05)
    for whole in range(1, LARGEST + 1):  # stars of about the same size at once
        chosen = np.flatnonzero((np.rint(radius) == whole) & (strength > 0.01)
                                & (np.abs(seen[:, 0] - width / 2) < width / 2 + whole)
                                & (np.abs(seen[:, 1] - height / 2) < height / 2 + whole))
        if not len(chosen):
            continue
        reach = np.arange(-whole, whole + 1)
        dx, dy = (a.ravel() for a in np.meshgrid(reach, reach))
        left, top = np.floor(seen[chosen, 0]), np.floor(seen[chosen, 1])
        px, py = (left[:, None] + dx).astype(np.int64), (top[:, None] + dy).astype(np.int64)
        far = np.hypot(px + 0.5 - seen[chosen, 0][:, None], py + 0.5 - seen[chosen, 1][:, None]) / radius[chosen][:, None]
        core = np.clip((0.55 - far) / 0.25, 0, 1)
        shine = (core + np.clip(1 - far, 0, 1) ** 2.6 * 0.55 * (1 - core)) * strength[chosen][:, None]
        inside = (px >= 0) & (px < width) & (py >= 0) & (py < height) & (shine > 0.004)
        wheres.append((py * width + px)[inside])
        shines.append(shine[inside])
        whose.append(np.repeat(chosen, len(dx))[inside.ravel()])
    sky = np.empty((width * height, 3), np.uint8)
    sky[:] = SPACE.astype(np.uint8)
    if wheres:
        where, shine, of = np.concatenate(wheres), np.concatenate(shines), np.concatenate(whose)
        for k in range(3):
            sky[:, k] = np.minimum(np.bincount(where, shine * tint[of, k], width * height) + SPACE[k], 255)
    return b"P6 %d %d 255\n" % (width, height) + sky.tobytes()


def star_at(seen, lit, x, y, reach=13):
    """The star under the mouse: of those close enough the closest, and rather one in front. None without one."""
    off = np.hypot(seen[:, 0] - x, seen[:, 1] - y)
    off = np.where((lit > 0.3) & (off <= reach), off - 3 * seen[:, 2], np.inf)
    best = int(off.argmin()) if len(off) else 0
    return best if len(off) and np.isfinite(off[best]) else None


def walk(near, points, start, steps=100):
    """From a song always on to the closest one not visited yet, as the page does it."""
    there = np.array([p is not None for p in points])
    spots = np.array([p or (9e9, 9e9, 9e9) for p in points], np.float64)
    free, path = there.copy(), [start]
    free[start] = False
    while len(path) < steps and free.any():
        here = path[-1]
        on = next((n for n in near[here] or () if free[n]), None)
        if on is None:
            on = int(np.where(free, ((spots - spots[here]) ** 2).sum(1), np.inf).argmin())
        free[on] = False
        path.append(on)
    return path
