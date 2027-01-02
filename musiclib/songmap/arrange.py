"""Places songs in space: on one map songs that sound alike are close together, on the other songs about similar things.

The positions come from t-SNE: distances between close songs mean something, distances between far regions much less.
The lists of similar songs don't use the positions but the full comparison, so they are the more exact of the two.

Arranging all songs takes a minute or more, so a few new ones are put beside the songs they are most like instead
(beside), and the others stay where you know them.
"""
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .sound import PARTS
from .words import THEMES

FEWEST = 20  # songs: below that there is no map to speak of
MOST = 6000  # songs: every pair is compared, so more would take too much memory; the best known ones are on it
ROUNDS = 700  # of pushing and pulling until the songs lie well
NEAR = 8  # how many similar songs each song keeps
SURE = 0.1  # how strongly the model must hear a style before it counts
CLEAR = 1.2  # how much more than other songs a song must be about something, in standard deviations
THEME_WEIGHT = 0.5  # found best in tests with word lists on twelve subjects
SMALL = 500  # songs: a map of fewer is arranged as a whole each time; that takes seconds
MANY = 0.15  # of the songs put in, moved or gone since the last whole arrangement: time for another
CLOSEST = 5  # songs a new one is put between
A_LANGUAGE = 30  # songs; languages with fewer are taken together


def part(sounds, name):
    at = 0
    for other, size in PARTS.items():
        if other == name:
            return sounds[:, at:at + size]
        at += size
    raise KeyError(name)


def distances(heard):
    """How different each pair of songs sounds, from what the model heard in them."""
    x = heard.astype(np.float32)
    x = x - x.mean(axis=0)  # what all your songs have in common says nothing
    x /= np.linalg.norm(x, axis=1, keepdims=True) + 1e-9
    d = np.sqrt(np.maximum(2 - 2 * x @ x.T, 0))
    np.fill_diagonal(d, 0)
    # Some songs are oddly close to everything and would be everyone's neighbour. Measuring
    # each distance against how far the neighbours of both songs usually are evens that out.
    k = min(10, len(d) - 1)
    usual = np.sort(np.partition(d, k, axis=1)[:, :k + 1], axis=1)[:, 1:].mean(axis=1) + 1e-9
    return d / np.sqrt(usual[:, None] * usual)


def nearest(d, k=NEAR):
    d = d.copy()
    np.fill_diagonal(d, np.inf)
    k = min(k, len(d) - 1)
    found = np.sort(np.argpartition(d, k - 1, axis=1)[:, :k], axis=1)  # only these few need to be in order
    return np.take_along_axis(found, np.argsort(np.take_along_axis(d, found, 1), axis=1, kind="stable"), 1)


def same_song(chosen):
    """The same for every version of a song: 'Dumb', 'Dumb - 2013 Mix' and 'Dumb (Live)'."""
    plain = lambda text: re.sub(r"\W+", "", text.lower())
    return [(plain(re.split(r"[,/;&]", s.artist)[0]),
             plain(re.split(r" [-(\[]|[(\[]", s.title)[0]) or plain(s.title)) for s in chosen]


def lists(d, chosen, k=NEAR):
    """The closest songs to each one. Of several versions of a song only the closest is named, and none of its own."""
    names, found = same_song(chosen), []
    for i, order in enumerate(nearest(d, 8 * k)):
        near, named = [], {names[i]}
        for j in order.tolist():
            if names[j] not in named and len(near) < k:
                named.add(names[j])
                near.append(j)
        found.append(near)
    return found


def _affinities(d, perplexity):
    """For each song, how much it is drawn to each other one; about `perplexity` of them count."""
    n, square = len(d), d ** 2
    p, want = np.zeros((n, n), np.float32), np.log(perplexity)
    for i in range(n):
        row = np.delete(square[i], i)
        row -= row.min()
        low, high, beta = 0.0, np.inf, 1.0
        for _ in range(50):
            w = np.exp(-row * beta)
            entropy = np.log(w.sum()) + beta * (row * w).sum() / w.sum()
            if abs(entropy - want) < 1e-4:
                break
            if entropy > want:
                low, beta = beta, beta * 2 if high == np.inf else (beta + high) / 2
            else:
                high, beta = beta, (beta + low) / 2
        p[i, np.arange(n) != i] = w / w.sum()
    return np.maximum((p + p.T) / (2 * n), 1e-12)


def _broad_arrangement(d, dims):
    """Classical scaling: where songs roughly belong, so that far regions of the map aren't random."""
    square = d ** 2
    centred = -0.5 * (square - square.mean(0) - square.mean(1)[:, None] + square.mean())
    q = np.random.default_rng(0).normal(size=(len(d), dims + 5))
    for _ in range(30):  # finds just the few directions needed
        q, _ = np.linalg.qr(centred @ q)
    values, vectors = np.linalg.eigh(q.T @ centred @ q)
    return (q @ vectors[:, -dims:]) * np.sqrt(np.maximum(values[-dims:], 1e-9))


def place(d, perplexity=20, rounds=ROUNDS, dims=3, tell=lambda done: None):
    """t-SNE: positions in space for a table of distances. The same table gives the same map."""
    n = len(d)
    p = _affinities(d, min(perplexity, (n - 1) / 3)).astype(np.float32)
    y = _broad_arrangement(d, dims).astype(np.float32)
    y *= 1e-2 / y.std()
    speed, gain = np.zeros_like(y), np.ones_like(y)
    rate = max(n / 12 / 4, 50)
    blocks = [slice(at, min(at + 256, n)) for at in range(0, n, 256)]  # small enough for the processor's own memory

    def forces(rows):
        """What draws these songs to the others, what pushes them away, and their share of the total weight."""
        mine = y[rows]
        w = mine @ y.T
        w *= -2
        w += square
        w += square[rows, None]
        np.maximum(w, 0, out=w)
        w += 1
        np.reciprocal(w, out=w)
        draw = p[rows] * w
        weight = float(w.sum(dtype=np.float64)) - len(mine)  # without each song's own
        np.square(w, out=w)
        return draw.sum(1)[:, None] * mine - draw @ y, w.sum(1)[:, None] * mine - w @ y, weight

    with ThreadPoolExecutor(max(1, min(6, (os.cpu_count() or 2) // 2))) as pool:
        for step in range(rounds):
            if step % 20 == 19 or step == rounds - 1:
                tell(step + 1)
            early = step < 150
            square = (y ** 2).sum(1)
            drawn, pushed, weight = zip(*pool.map(forces, blocks))
            slope = 4 * ((12 if early else 1) * np.concatenate(drawn) - np.concatenate(pushed) / sum(weight))
            gain = np.maximum(np.where((slope > 0) != (speed > 0), gain + 0.2, gain * 0.8), 0.01)
            speed = (0.5 if early else 0.8) * speed - rate * gain * slope
            y = y + speed
            y -= y.mean(0)
    return y / np.percentile(np.linalg.norm(y, axis=1), 95)


def places_on(made, name):
    """What beside() wants to know of a map made before: ({song: (where, its closest songs)}, how many were put in
    since it was arranged as a whole). None if it has no such map."""
    try:
        ids, one = [s["id"] for s in made["songs"]], made["maps"][name]
        return {id_: (at, {ids[j] for j in near or ()}) for id_, at, near in zip(ids, one["at"], one["near"])
                if at is not None}, one.get("beside", 0)
    except (KeyError, IndexError, TypeError):  # none, or a damaged one
        return None


def beside(d, near, chosen, before):
    """Positions like those before, with the new songs between the ones they are most like. A song that now is like none
    of those it used to be like has another file, or other lyrics, and counts as new. Returns (positions, how many were put
    in since the last whole arrangement); None when it is time for one."""
    if before is None or len(chosen) < SMALL:
        return None
    (known, since), ids = before, [s.id for s in chosen]
    stays = np.array([i in known and (not known[i][1] or not known[i][1].isdisjoint(ids[j] for j in near[k]))
                      for k, i in enumerate(ids)])
    there, new = np.flatnonzero(stays), np.flatnonzero(~stays)
    since += len(new) + len(known.keys() - set(ids))
    if since > MANY * len(chosen):
        return None
    y = np.zeros((len(chosen), 3))
    y[there] = [known[ids[k]][0] for k in there]
    for k in new:
        around = y[there[np.argsort(d[k, there], kind="stable")[:CLOSEST]]]
        middle = np.median(around, axis=0)
        # a little aside, or two new versions of a song would be one star; the same each time
        aside = np.random.default_rng(ids[k]).normal(0, 0.15, 3)
        y[k] = middle + aside * np.median(np.linalg.norm(around - middle, axis=1))
    return y, since


# --------------------------------------------------------------------------
# Names for the regions
# --------------------------------------------------------------------------

def genres_of(song):
    """The genres written in the file."""
    parts = [g.strip().lower() for g in re.split(r"[;,/]", song.genre)]
    return [g for g in dict.fromkeys(parts) if g and len(g) < 30]


def styles_heard(scores, names, most=3):
    """What the model takes a song for, the likeliest first."""
    found = []
    for i in scores.argsort()[::-1][:most]:
        kind, _, style = names[i].lower().partition("---")
        if kind == "hip hop" and style in ("conscious", "gangsta", "instrumental"):
            style += " hip hop"  # says little on its own
        if scores[i] >= SURE and kind != "non-music" and style not in found:
            found.append(style)
    return found


def regions(y, chosen, styles, count=None):
    """Groups of neighbouring songs, each named after what sets it apart from the rest of the map."""
    n = len(y)
    count = count or int(np.clip(round(np.sqrt(n / 4)), 4, 24))
    centres = y[[0]]
    for _ in range(count - 1):  # each start as far as possible from the others
        gap = ((y[:, None] - centres[None]) ** 2).sum(-1).min(1)
        centres = np.vstack([centres, y[gap.argmax()]])
    for _ in range(60):
        of = ((y[:, None] - centres[None]) ** 2).sum(-1).argmin(1)
        centres = np.array([y[of == c].mean(0) if (of == c).any() else centres[c] for c in range(count)])
    everywhere = Counter(g for mine in styles for g in mine)
    found, used = [], set()
    for c in sorted(range(count), key=lambda c: -(of == c).sum()):
        members = np.flatnonzero(of == c)
        if len(members) < 5:
            continue
        here = Counter(g for i in members for g in styles[i])
        # At least a fifth of the songs, and more common here than elsewhere.
        fits = {g: k * np.log(k / len(members) / (everywhere[g] / n))
                for g, k in here.items() if k >= max(3, len(members) / 5)}
        names = [g for g in sorted(fits, key=fits.get, reverse=True) if fits[g] > 0 and g not in used][:1]
        if not names:  # then after the artist you find there most
            artists = Counter(re.split(r"[,/;]", chosen[i].artist)[0].strip() for i in members)
            names = [f"around {a}" for a, k in artists.most_common(3) if a and k >= 2 and f"around {a}" not in used][:1]
        if names:
            used.update(names)
            found.append({"name": names[0], "at": [round(float(v), 4) for v in centres[c]], "songs": len(members)})
    return found


def across_languages(meanings, languages):
    """What each song says apart from the language it says it in: each language's average is taken out."""
    of = np.array(languages)
    names, counts = np.unique(of, return_counts=True)
    of[np.isin(of, names[counts < A_LANGUAGE])] = "few"
    out = meanings.astype(np.float64)
    for name in np.unique(of):
        out[of == name] -= out[of == name].mean(axis=0)
    return out / (np.linalg.norm(out, axis=1, keepdims=True) + 1e-9)


def theme_scores(meanings, themes):
    """How much more each song is about each theme than other songs are. Takes across_languages()' numbers."""
    t = themes - themes.mean(axis=0)  # without what the descriptions in one language have in common
    t = t.sum(axis=1)
    scores = meanings @ (t / np.linalg.norm(t, axis=1, keepdims=True)).T
    return (scores - scores.mean(0)) / (scores.std(0) + 1e-9)


def themes_of(scores, most=2):
    """What each song is about, the clearest first."""
    names = list(THEMES)
    return [[names[i] for i in row.argsort()[::-1][:most] if row[i] >= CLEAR] for row in scores]


def subject_distances(meanings, scores):
    """How different the things are that songs are about. The themes keep it to that, rather than to how it is said."""
    profile = scores / (np.linalg.norm(scores, axis=1, keepdims=True) + 1e-9)
    return distances(np.hstack([meanings, THEME_WEIGHT * profile]))


def _arranged(d, chosen, labels, among, total, tell, before):
    """One map: where its songs are, which are close, and the regions. Songs that aren't on it have None."""
    near = lists(d, chosen)
    y, since = beside(d, near, chosen, before) or (place(d, tell=tell), 0)
    tell(ROUNDS)
    at, close = [None] * total, [None] * total
    for k, i in enumerate(among):
        at[i] = [round(float(v), 4) for v in y[k]]
        close[i] = [among[j] for j in near[k]]
    return {"at": at, "near": close, "regions": regions(y, chosen, labels), "beside": since}


def build(chosen, sounds, names, read=None, themes=None, count=lambda done, total: None, before=None):
    """What the page needs to draw the maps: the songs, and where they are on each map. `before`: what this made the last
    time; the songs stay where they are on it, if there are not too many new ones."""
    n = len(chosen)
    bright = part(sounds, "bright")[:, 0]
    rank = bright.argsort().argsort() / max(len(bright) - 1, 1)  # 0 the warmest song, 1 the brightest
    styles = [styles_heard(scores, names) for scores in part(sounds, "styles")]
    about = [[] for _ in chosen]
    worded = [i for i, s in enumerate(chosen) if s.id in (read or {})]
    both = len(worded) >= FEWEST
    rounds = ROUNDS * (1 + both)
    maps = {"sound": _arranged(distances(part(sounds, "sound")), chosen, styles, list(range(n)), n,
                               lambda done: count(done, rounds), places_on(before, "sound"))}
    if both:
        meanings = across_languages(np.array([read[chosen[i].id][0] for i in worded]),
                                    [read[chosen[i].id][1] for i in worded])
        scores = theme_scores(meanings, themes)
        found = themes_of(scores)
        maps["lyrics"] = _arranged(subject_distances(meanings, scores), [chosen[i] for i in worded], found, worded, n,
                                   lambda done: count(ROUNDS + done, rounds), places_on(before, "lyrics"))
        for i, theme in zip(worded, found):
            about[i] = theme
    return {
        "songs": [{"id": s.id, "artist": s.artist, "title": s.title, "album": s.album, "year": s.year,
                   "genres": genres_of(s) or styles[i][:2], "guessed": not genres_of(s),
                   "duration": round(s.duration), "favourite": s.favourite, "plays": s.plays,
                   "bright": round(float(rank[i]), 3), "about": about[i]} for i, s in enumerate(chosen)],
        "maps": maps,
    }
