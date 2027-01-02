"""The map of your songs. No test downloads anything, needs the models, or opens a browser."""
import contextlib
import http.client
import io
import json
import os
import random
import threading
import time
from types import SimpleNamespace

import pytest

from musiclib.db import Library
from musiclib.songmap import parts, work


def until(true, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture(autouse=True)
def nothing_outside(monkeypatch):
    """Not the models of whoever runs the tests, no pip and no browser."""
    from musiclib import updates
    from musiclib.songmap import server

    monkeypatch.delenv("MUSICLIB_MAP_MODELS", raising=False)
    monkeypatch.setattr(updates, "_pip", lambda *a, **k: pytest.fail("a test installed packages"))
    monkeypatch.setattr(server, "open_window", lambda *a: pytest.fail("a test opened a browser"))


@pytest.fixture
def library(tmp_path):
    """Three songs with a file, and one without."""
    lib = Library(tmp_path / "library.db")
    with lib.tx():
        for name, genre in (("One", "Rock"), ("Two", ""), ("Three", "Samba; MPB")):
            file = tmp_path / f"{name}.mp3"
            file.write_bytes(bytes(range(256)) * 10)
            song = lib.upsert_track("Ana", name, local_path=str(file), duration=200)
            lib.conn.execute("UPDATE tracks SET genre=?, year='1999-05' WHERE id=?", (genre, song))
        lib.upsert_track("Ana", "Elsewhere")
    yield lib
    lib.close()


# ---- what it needs ---------------------------------------------------------------------------------------------------
@pytest.fixture
def small_models(monkeypatch):
    import hashlib

    files = {"a.onnx": b"sound" * 100, "b.onnx": b"lyrics" * 100}
    monkeypatch.setattr(parts, "MODELS", [
        parts.Model(name, f"https://example.org/{name}", len(data), hashlib.sha256(data).hexdigest(),
                    parts.LYRICS if name == "b.onnx" else parts.SOUND)
        for name, data in files.items()])
    return files


def test_models_are_fetched_once_and_the_lyrics_one_only_when_wanted(tmp_path, small_models):
    db, asked, counts = tmp_path / "library.db", [], []

    def get(url):
        asked.append(url.rsplit("/", 1)[1])
        data = small_models[asked[-1]]
        return [data[:50], data[50:]]

    parts.fetch(db, parts.uses(False), lambda *c: counts.append(c), get=get)
    assert asked == ["a.onnx"] and counts == [(50, 500), (500, 500)]
    parts.fetch(db, parts.uses(True), get=get)
    assert asked == ["a.onnx", "b.onnx"] and not parts.models_wanted(db, parts.uses(True))
    assert {f.name for f in parts.models_folder(db).iterdir()} == {"a.onnx", "b.onnx"}


def test_a_broken_or_cancelled_download_leaves_nothing_behind(tmp_path, small_models):
    db = tmp_path / "library.db"
    with pytest.raises(RuntimeError, match="did not arrive"):
        parts.fetch(db, parts.uses(False), get=lambda url: [b"x" * 500])
    with pytest.raises(parts.Cancelled):
        parts.fetch(db, parts.uses(False), cancelled=lambda: True, get=lambda url: [b"x"])
    assert not list(parts.models_folder(db).iterdir()) and len(parts.models_wanted(db, parts.uses(False))) == 1


def test_what_has_to_be_fetched_is_said_beforehand(tmp_path, small_models, monkeypatch):
    monkeypatch.setattr(parts.importlib.util, "find_spec", lambda name: None if name == "onnxruntime" else object())
    assert parts.packages_wanted(True) == ["onnxruntime"]
    assert parts.to_fetch(tmp_path / "library.db", False) == 17e6 + 500
    assert not parts.ready(tmp_path / "library.db")


# ---- the work apart --------------------------------------------------------------------------------------------------
class Child:
    """Stands in for the process that does the work."""

    def __init__(self, lines, code=0, errors=""):
        self.stdout, self.stderr, self.code, self.killed = iter(lines), io.StringIO(errors), code, False

    def wait(self):
        return self.code

    def kill(self):
        self.killed = True


def test_the_worker_says_how_far_it_is_and_what_came_of_it(monkeypatch):
    monkeypatch.setattr(work.subprocess, "Popen", lambda *a, **k: Child(
        ['{"count": [1, 2]}\n', "a remark of some library\n", '{"count": [2, 2]}\n', '{"result": 7}\n']))
    counts = []
    assert work.run("library.db", "hear", lambda *c: counts.append(c)) == 7 and counts == [(1, 2), (2, 2)]
    monkeypatch.setattr(work.subprocess, "Popen", lambda *a, **k: Child(
        [], 1, "Traceback\nValueError: no such model\n"))
    with pytest.raises(RuntimeError, match="no such model"):
        work.run("library.db", "hear")


def test_cancelling_ends_the_worker(monkeypatch):
    def lines():
        yield '{"count": [1, 9]}\n'
        time.sleep(30)

    child = Child(lines())
    monkeypatch.setattr(work.subprocess, "Popen", lambda *a, **k: child)
    counts = []
    assert work.run("library.db", "hear", lambda *c: counts.append(c), lambda: bool(counts)) is None and child.killed


def test_too_few_songs_make_no_map(library, tmp_path):
    pytest.importorskip("numpy")
    assert work.run(library.path, "place") == 0  # none has been heard: the real process, and no model is needed for it
    assert not (parts.folder(library.path) / "map.json").exists()


# ---- what songs sound like, and where they go ------------------------------------------------------------------------
def test_sound_is_prepared_as_the_model_expects():
    np = pytest.importorskip("numpy")
    from musiclib.songmap import sound

    t = np.arange(sound.RATE * 6) / sound.RATE
    tone = np.sin(2 * np.pi * 440 * t).astype(np.float32)
    assert sound.MEL.shape == (96, 257)
    # every band weighs the same (31.25 Hz a bin), but the lowest are too narrow for that to come out exactly
    assert np.allclose(sound.MEL.sum(1)[45:] * 31.25, 1, atol=0.06)
    pieces = sound.patches(sound.spectrum(tone))
    assert pieces.shape == (((len(t) - 512) // 256 + 1 - 128) // 62 + 1, 128, 96) and pieces.dtype == np.float32
    assert (pieces.argmax(axis=2) == 13).all()  # Slaney's scale puts 440 Hz at mel 6.6 of 45.2, so in band 13
    noise = np.random.default_rng(1).normal(size=len(t)).astype(np.float32)
    assert sound.brightness(sound.spectrum(noise)) > sound.brightness(sound.spectrum(tone)) + 1


def test_only_new_and_changed_files_are_heard(library, tmp_path, monkeypatch):
    np = pytest.importorskip("numpy")
    from musiclib.songmap import songs, sound, store

    heard = []
    monkeypatch.setattr(sound, "_model", lambda folder: None)

    def listen(path, duration, folder):
        heard.append(path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1])
        if "Two" in path:
            raise ValueError("nothing to hear in it")
        return np.ones(sum(sound.PARTS.values()), np.float32)

    monkeypatch.setattr(sound, "listen", listen)
    kept = store.Store(tmp_path / "heard.db")
    chosen, counts = songs.on_disk(library), []
    assert [s.title for s in chosen] == ["One", "Two", "Three"] and chosen[0].year == 1999
    assert sound.hear(chosen, kept, tmp_path, lambda *c: counts.append(c)) == 1 and counts[-1] == (3, 3)
    assert [s.title for s in sound.heard(chosen, kept)[0]] == ["One", "Three"]
    sound.hear(chosen, kept, tmp_path)
    assert len(heard) == 3  # the broken one is not tried again and again either
    (tmp_path / "One.mp3").write_bytes(b"another recording")
    sound.hear(chosen, kept, tmp_path)
    assert heard[3:] == ["One.mp3"]
    kept.close()


def _songs(count, **more):
    from musiclib.songmap.songs import Song

    return [Song(**{**dict(id=i, artist=f"x{i}", title=f"T{i}", album="", genre="", year=2000, duration=200.0,
                           path=f"{i}.mp3", favourite=False, plays=0), **{k: v(i) for k, v in more.items()}})
            for i in range(count)]


def test_alike_songs_end_up_together_on_both_maps():
    np = pytest.importorskip("numpy")
    from musiclib.songmap import arrange, sound, words

    r, kind = np.random.default_rng(2), np.arange(90) % 3
    styles = np.zeros((90, 400))
    styles[kind == 0, 0] = styles[kind == 1, 1] = 0.5
    styles[:, 2] = 0.3
    numbers = np.hstack([r.normal(0, 2, (3, sound.PARTS["sound"]))[kind] + r.normal(0, 1, (90, sound.PARTS["sound"])),
                         styles, r.uniform(5, 8, (90, 1))]).astype(np.float32)
    names = ["Electronic---Dub", "Latin---Samba", "Rock---Common"] + [f"X---{i}" for i in range(397)]
    # 60 of them have lyrics, about other things than they sound like, in two languages that weigh more than the subject
    subject, tongue = np.arange(60) // 2 % 2, np.arange(60) % 2
    about, spoken = r.normal(0, 1, (len(words.THEMES), 768)), r.normal(0, 3, (2, 768))
    meanings = (about[subject] + spoken[tongue] + r.normal(0, 0.4, (60, 768))).astype(np.float32)
    read = {i: (meanings[i], ("pt", "en")[tongue[i]]) for i in range(60)}
    counts = []
    made = arrange.build(_songs(90, genre=lambda i: "Rock; Pop" if i == 0 else ""), numbers, names, read,
                         (about[:, None] + spoken[None]).astype(np.float32), lambda *c: counts.append(c))
    assert json.loads(json.dumps(made)) == made and counts[-1] == (1400, 1400)
    near = made["maps"]["sound"]["near"]
    assert np.mean([kind[j] == kind[i] for i in range(90) for j in near[i]]) > 0.95
    assert {"dub", "samba"} <= {region["name"] for region in made["maps"]["sound"]["regions"]}
    near = made["maps"]["lyrics"]["near"]
    assert near[60:] == [None] * 30 and all(j < 60 for mine in near[:60] for j in mine)
    assert np.mean([subject[j] == subject[i] for i in range(60) for j in near[i]]) > 0.95
    assert np.mean([tongue[j] == tongue[i] for i in range(60) for j in near[i]]) < 0.7  # chance: a half
    first, second = made["songs"][:2]
    assert (first["genres"], first["guessed"], second["genres"], second["guessed"]) == (
        ["rock", "pop"], False, ["samba", "common"], True)
    assert all("path" not in song for song in made["songs"])


def test_other_versions_of_a_song_are_not_its_neighbours():
    np = pytest.importorskip("numpy")
    from musiclib.songmap import arrange

    titles = ("Dumb", "Dumb - 2013 Mix", "Dumb (Live)", "Polly", "Polly [Demo]", "Lithium", "(Untitled)")
    chosen = _songs(7, title=lambda i: titles[i], artist=lambda i: "Nirvana, Someone" if i % 2 else "Nirvana")
    d = np.abs(np.arange(7)[:, None] - np.arange(7)).astype(float)
    assert arrange.lists(d, chosen)[0] == [3, 5, 6] and arrange.lists(d, chosen)[5] == [4, 6, 2]


def test_new_songs_are_put_beside_the_ones_they_are_like_and_the_others_stay(monkeypatch):
    np = pytest.importorskip("numpy")
    from musiclib.songmap import arrange, sound

    r, kind = np.random.default_rng(4), np.arange(90) % 3
    numbers = np.hstack([r.normal(0, 2, (3, sound.PARTS["sound"]))[kind] + r.normal(0, 1, (90, sound.PARTS["sound"])),
                         np.full((90, 400), 0.2), r.uniform(5, 8, (90, 1))]).astype(np.float32)
    names, songs = [f"Rock---{i}" for i in range(400)], _songs(90)
    whole, real = [], arrange.place
    monkeypatch.setattr(arrange, "SMALL", 50)
    monkeypatch.setattr(arrange, "place", lambda d, **k: whole.append(len(d)) or real(d, **k))

    def build(which, before, numbers=numbers):
        return json.loads(json.dumps(arrange.build([songs[i] for i in which], numbers[which], names, before=before)))

    first = build(range(80), None)
    then = build(range(90), first)
    at = then["maps"]["sound"]["at"]
    assert whole == [80] and at[:80] == first["maps"]["sound"]["at"] and then["maps"]["sound"]["beside"] == 10
    middle = np.array([np.mean([at[i] for i in range(80) if kind[i] == k], axis=0) for k in range(3)])
    assert all(np.linalg.norm(middle - at[i], axis=1).argmin() == kind[i] for i in range(80, 90))
    assert build(range(90), then) == then and len({tuple(p) for p in at}) == 90  # nothing new: the same map

    other = numbers.copy()
    other[0] = numbers[1] + 0.01  # the file of a song was replaced by something else
    moved = build(range(90), then, other)["maps"]["sound"]
    assert np.linalg.norm(middle - moved["at"][0], axis=1).argmin() == 1 and moved["at"][1:] == at[1:]
    assert moved["beside"] == 11 and whole == [80]
    assert build(range(85), then)["maps"]["sound"]["beside"] == 0 and whole == [80, 85]  # five gone: too much by now
    for damaged in ({}, {"songs": [{}], "maps": {}}, {"songs": [], "maps": {"sound": None}}):
        assert arrange.places_on(damaged, "sound") is None


# ---- lyrics ----------------------------------------------------------------------------------------------------------
def test_lyrics_count_each_line_once_and_know_their_language():
    pytest.importorskip("numpy")
    from musiclib.songmap import words

    text = "[00:12.50] Hello  world\n[Chorus]\n[00:14.00]La la (x2)\nhello, world!\n♪\n<00:15.10> Bye"
    assert words.clean(text) == "Hello world\nLa la\nBye"
    assert words.language("Você não sabe o que é o amor, mas eu sei que ele já foi embora") == "pt"
    assert words.language("You don’t know what it is and I’m the one that you want") == "en"
    assert words.language("Freude schöner Götterfunken Tochter aus Elysium") == "other"


def test_lines_float_by_when_they_are_sung(library):
    pytest.importorskip("numpy")
    from musiclib import lyrics
    from musiclib.songmap import words

    lyrics.save(library, 1,
                "[00:10.50]First\n[00:12.00]\n[01:00.00][00:20.00]Chorus\n[00:59.00]Last but one", lyrics.YOURS)
    lyrics.shift(library, 1, 0.5)
    assert words.sung_lines(library, 1) == [[11.0, 12.5, "First"], [20.5, 28.5, "Chorus"], [59.5, 60.5, "Last but one"],
                                            [60.5, 68.5, "Chorus"]]
    lyrics.keep_still(library, 1, True)  # you have said that they don't follow the song
    assert words.sung_lines(library, 1) == words.sung_lines(library, 2) == []


def test_beats_and_drops_are_found_where_they_are():
    np = pytest.importorskip("numpy")
    from musiclib.songmap import ahead

    t = np.arange(ahead.RATE * 40) / ahead.RATE
    sound = np.random.default_rng(3).normal(size=len(t)) * 0.01 + 0.03 * np.sin(2 * np.pi * 440 * t)
    kicks, ring = np.arange(20, 39, 0.5), t[:int(0.3 * ahead.RATE)]  # quiet for 20 s, then two kicks a second
    for start in kicks:
        at = int(start * ahead.RATE)
        sound[at:at + len(ring)] += np.sin(2 * np.pi * 60 * ring) * np.exp(-ring * 12)
    heard = ahead.describe(sound.astype(np.float32))
    assert len(heard["drops"]) == 1 and heard["drops"][0] == pytest.approx(20, abs=1)
    beats = np.array([b for b, strength in heard["beats"] if strength > 0.5])
    assert all(np.abs(beats - k).min() < 0.06 for k in kicks)


# ---- the page's side -------------------------------------------------------------------------------------------------
@pytest.fixture
def shown(library, tmp_path):
    from musiclib.songmap import server

    (tmp_path / "map.json").write_text("{}")
    running = server.MapServer(library.path, tmp_path / "map.json", port=0).start()

    def ask(path, method="GET", body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", running.server_address[1], timeout=5)
        connection.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        reply = connection.getresponse()
        found = reply.status, reply.read(), reply.headers
        connection.close()
        return found

    ask.server = running
    yield ask
    running.stop()


def test_the_page_and_its_songs(shown):
    assert b"<!DOCTYPE html>" in shown("/")[1] and shown("/map.json")[:2] == (200, b"{}")
    assert shown("/trip.js")[2]["Content-Type"].startswith("text/javascript")
    status, body, headers = shown("/audio/1", Range="bytes=100-199")
    assert (status, len(body), headers["Content-Range"]) == (206, 100, "bytes 100-199/2560")
    assert headers["Content-Type"] == "audio/mpeg"
    assert shown("/audio/1", Range="bytes=-60")[2]["Content-Range"] == "bytes 2500-2559/2560"
    assert shown("/audio/1", Range="bytes=2560-")[0] == 416
    for path in ("/audio/4", "/audio/99", "/cover/1", "/library.db", "/../library.db", "/audio/1/../x"):
        assert shown(path)[0] == 404


def test_hands_are_fetched_after_a_yes_and_visitors_come_from_a_folder(shown, library, tmp_path, monkeypatch):
    import hashlib

    from musiclib.songmap import server

    data = b"hands" * 200
    monkeypatch.setattr(parts, "MODELS", [parts.Model("vision_bundle.mjs", "https://example.org/x", len(data),
                                                      hashlib.sha256(data).hexdigest(), parts.HANDS)])
    fetched, real = threading.Event(), parts.fetch

    def fetch(db, uses, count):
        fetched.set()
        real(db, uses, count, get=lambda url: [data])

    monkeypatch.setattr(parts, "fetch", fetch)
    assert json.loads(shown("/extras")[1])["hands"] == "absent" and shown("/hands/vision_bundle.mjs")[0] == 404
    assert not fetched.is_set()  # looking is not asking
    assert shown("/get-hands", "POST", "{}", Content_Type="application/json")[0] == 200
    assert until(lambda: json.loads(shown("/extras")[1])["hands"] == "ready")
    assert shown("/hands/vision_bundle.mjs")[1] == data and shown("/hands/../library.db")[0] == 404
    monkeypatch.setattr(server, "MORE", tmp_path / "more")
    assert json.loads(shown("/visitors")[1]) == [] and shown("/visitor/0")[0] == 404  # musiclib brings none
    (tmp_path / "visitors").mkdir()
    (tmp_path / "visitors" / "a cat.webm").write_bytes(b"meow")
    assert json.loads(shown("/visitors")[1]) == ["a cat"] and shown("/visitor/0")[1] == b"meow"
    assert shown("/visitor/0")[2]["Content-Type"] == "video/webm" and shown("/visitor/1")[0] == 404
    (tmp_path / "more").mkdir()
    for name in ("a cat", "a dog"):
        (tmp_path / "more" / f"{name}.webm").write_bytes(b"woof")
    assert json.loads(shown("/visitors")[1]) == ["a cat", "a dog"]
    assert shown("/visitor/0")[1] == b"meow" and shown("/visitor/1")[1] == b"woof"  # yours comes before one that ships


def test_the_page_may_talk_to_nobody_else(shown):
    """The hand tracking would report its use to its makers."""
    for path in ("/", "/handworker.js", "/trip.js"):
        rules = shown(path)[2]["Content-Security-Policy"]
        assert rules.startswith("default-src 'self';") and "connect-src" not in rules and "http" not in rules


def test_websites_are_turned_away(shown):
    json_ = {"Content_Type": "application/json"}
    assert shown("/audio/1", Sec_Fetch_Site="cross-site")[0] == shown("/map.json", Host="evil.example")[0] == 403
    assert shown("/playing", "POST", "{}", Sec_Fetch_Site="cross-site", **json_)[0] == 403
    assert shown("/heard/1", "POST", "{}", Content_Type="text/plain")[0] == 403


def test_the_page_steers_the_player_and_hears_what_it_does(shown, library):
    json_, wishes, does = {"Content_Type": "application/json"}, [], {"player": True, "id": 2, "at": 31.5, "playing": True}
    shown.server.on_wish, shown.server.now = wishes.append, lambda: does
    say = lambda what: shown("/do", "POST", json.dumps(what), **json_)[0]  # noqa: E731
    assert json.loads(shown("/now")[1]) == does
    good = [{"do": "shuffle"}, {"do": "seek", "to": 12.5}, {"do": "volume", "to": 0.4}, {"do": "play", "ids": [3, 1]},
            {"do": "place", "spot": [-900, 40, 480, 320]}]
    assert [say(w) for w in good] == [200] * 5 and wishes == good
    assert say({"do": "volume", "to": 7}) == 200 and wishes[-1]["to"] == 1.0
    wishes.clear()
    for bad in ({"do": "delete"}, {"do": "seek"}, {"do": "seek", "to": -1}, {"do": "seek", "to": float("nan")}, {"do": "play", "ids": []},
                {"do": "play", "ids": ["1; DROP"]}, {"do": "place", "spot": [0, 0, 5, 5]}, {"do": "place", "spot": [1]}, ["toggle"], 7):
        assert say(bad) == 400, bad
    assert shown("/do", "POST", "{", **json_)[0] == 400 and wishes == []
    assert shown("/heard/3", "POST", "{}", **json_)[0] == 200  # from the command line there is no player that counts
    assert [(r["title"], r["play_count"]) for r in library.history()] == [("Three", 1)]

    connection = http.client.HTTPConnection("127.0.0.1", shown.server.server_address[1], timeout=5)
    connection.request("GET", "/events")
    reply = connection.getresponse()
    assert reply.readline() == b": hello\n" and until(lambda: shown.server._pages)
    shown.server.tell_now()
    assert [reply.readline() for _ in range(3)][1:] == [b"event: now\n", b"data: " + json.dumps(does).encode() + b"\n"]
    connection.close()


def test_a_song_without_a_star_has_a_world_too(shown):
    shown.server.map_file.write_text(json.dumps({"songs": [{"id": 1}], "maps": {
        "sound": {"at": [[1, 1, 1]], "near": [[]], "regions": []}, "lyrics": {"at": [None], "near": [None], "regions": []}}}))
    made = json.loads(shown("/map.json?with=2")[1])
    assert [s["id"] for s in made["songs"]] == [1, 2]
    assert made["maps"]["sound"]["at"][1] and made["maps"]["lyrics"]["at"][1] is None
    assert len(json.loads(shown("/map.json?with=1")[1])["songs"]) == 1
    shown.server.map_file.unlink()
    assert [s["title"] for s in json.loads(shown("/map.json?with=3")[1])["songs"]] == ["Three"]


def test_the_window_of_the_map_fills_the_screen_or_has_the_place_it_had(tmp_path, monkeypatch):
    from musiclib.songmap import server

    browser = tmp_path / r"Google\Chrome\Application\chrome.exe"  # on Linux one odd name, which does as well
    browser.parent.mkdir(parents=True, exist_ok=True)
    browser.write_bytes(b"")
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    command = server.window_command("http://x/", tmp_path / "browser", whole_screen=True)
    assert command[0] == str(browser) and "--start-fullscreen" in command and command[2].endswith("chrome")
    command = server.window_command("http://x/", tmp_path / "browser", small=(-900, 40, 500, 300))
    assert {"--window-position=-900,40", "--window-size=500,300"} <= set(command) and command[2].endswith("chrome-small")
    assert not [c for c in command if c.startswith("--start-")]


def test_two_libraries_can_show_their_maps(library, tmp_path):
    from musiclib.songmap import server

    first = server.MapServer(library.path, tmp_path / "map.json", port=0).start()
    second = server.MapServer(library.path, tmp_path / "map.json", port=first.server_address[1]).start()
    assert first.address != second.address
    first.stop()
    second.stop()


def test_the_map_gets_a_window_with_settings_of_its_own(tmp_path, monkeypatch):
    from musiclib.songmap import server

    for root in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        monkeypatch.setenv(root, str(tmp_path / root))
    assert server.window_command("http://x/", tmp_path) is None


# ---- the stars in musiclib's own window ------------------------------------------------------------------------------
def test_the_stars_are_drawn_where_they_can_be_clicked():
    np = pytest.importorskip("numpy")
    from musiclib.songmap import sky

    points = np.array([[0, 0, 0], [0.5, 0.5, 0], [0, 0, 50]], np.float32)
    seen = sky.project(points, 0, 0, 1, (0, 0), 200, 100)
    assert seen[0][0] == 100 and seen[0][1] == 50 and seen[1][0] > 100 and seen[1][1] < 50  # up is up
    lit = np.array([1, 1, 0], np.float32)
    file = sky.picture(seen, sky.colours([0, 1, 0.5]), np.ones(3), lit, 200, 100)
    head = b"P6 200 100 255\n"
    pixels = np.frombuffer(file[len(head):], np.uint8).reshape(100, 200, 3)
    x, y = (int(v) for v in seen[1][:2])
    assert file.startswith(head) and pixels[50, 100][0] > 150 > pixels[50, 100][2] and pixels[y, x][2] > 150  # warm, bright
    assert tuple(pixels[5, 5]) == tuple(sky.SPACE)
    assert sky.star_at(seen, lit, x + 3, y) == 1 and sky.star_at(seen, lit, 10, 90) is None
    file = sky.picture(seen, sky.colours([0, 1, 0.5]), np.ones(3), lit, 199, 99, coarse=2)  # a quarter of the points
    assert file.startswith(b"P6 100 50 255\n")
    pixels = np.frombuffer(file[len(b"P6 100 50 255\n"):], np.uint8).reshape(50, 100, 3)
    assert pixels[24:26, 49:51, 0].max() > 80 and pixels[y // 2 - 1:y // 2 + 2, x // 2 - 1:x // 2 + 2, 2].max() > 80


def test_a_walk_always_goes_on_to_the_closest_song_left():
    pytest.importorskip("numpy")
    from musiclib.songmap import sky

    points = [[0, 0, 0], [3, 0, 0], [1, 0, 0], None, [9, 0, 0]]
    assert sky.walk([[2], [], [0], None, []], points, 0) == [0, 2, 1, 4] and len(sky.walk([[]] * 5, points, 0, steps=2)) == 2


# ---- the app ---------------------------------------------------------------------------------------------------------
from test_features import make_app  # noqa: E402,F401  (the fixture that starts the real window)


def _pump(app, true, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.update()
        if true():
            return True
        time.sleep(0.01)
    return False


def _press(app, text):
    """Press a button of the question."""
    buttons = [w for row in app._path_window.winfo_children() for w in row.winfo_children() if w.winfo_class() == "TButton"]
    next(b for b in buttons if b.cget("text") == text).invoke()


def _small_map(db, ids):
    """A map with these songs on a line, in this order."""
    folder = parts.folder(db)
    folder.mkdir(exist_ok=True)
    songs = [{"id": i, "artist": "Ana", "title": f"Star {i}", "album": "", "year": 1999, "genres": ["rock"], "guessed": False,
              "duration": 200, "favourite": False, "plays": i, "bright": 0.5, "about": []} for i in ids]
    sound = {"at": [[n / 4, 0, 0] for n in range(len(ids))], "near": [[] for _ in ids],
             "regions": [{"name": "rock", "at": [0, 0, 0], "songs": len(ids)}]}
    (folder / "map.json").write_text(json.dumps({"songs": songs, "maps": {"sound": sound}}))


@pytest.fixture
def steps(small_models, monkeypatch):
    """Nothing is installed, downloaded or listened to; what would be is written down."""
    done = []
    monkeypatch.setattr(parts, "has_ffmpeg", lambda: True)
    monkeypatch.setattr(parts, "packages_wanted", lambda lyrics: [] if "packages" in done else ["numpy"])
    monkeypatch.setattr(parts, "install_packages", lambda lyrics, only=None: done.append("packages"))
    monkeypatch.setattr(parts, "fetch", lambda db, uses, count, cancelled: done.append(uses))

    def run(db, stage, count, cancelled):
        done.append(stage)
        if stage == "place":
            lib = Library(db)
            _small_map(db, [r["id"] for r in lib.tracks() if r["local_path"]])
            lib.close()
        return 25

    monkeypatch.setattr(work, "run", run)
    return done


def test_the_page_asks_before_it_fetches_and_then_makes_the_map(make_app, library, steps):  # noqa: F811
    app = make_app(library.path)
    app.open_map()
    app.update()
    page = app.pages["map"]
    assert app.view.get() == "map" and "not made yet" in page.steps["map"].cget("text")
    page.steps["map"].invoke()
    app.update()
    assert app._path_window is not None and steps == []  # a window that asks, and nothing else
    _press(app, "Make my map")
    assert _pump(app, lambda: "25 songs" in app.status.get())
    assert steps == ["packages", ("sound",), "hear", "place"]
    assert page.steps["map"].cget("text") == "3 Map: 3" and app._path_window is None and app.path_now() is None


def test_a_cancelled_map_stops_there(make_app, library, monkeypatch):  # noqa: F811
    stages = []
    monkeypatch.setattr(parts, "packages_wanted", lambda lyrics: [])
    monkeypatch.setattr(parts, "models_wanted", lambda db, lyrics: [])

    def run(db, stage, count, cancelled):
        stages.append(stage)
        while not cancelled():
            time.sleep(0.01)

    monkeypatch.setattr(work, "run", run)
    app = make_app(library.path)
    app._start_path(None, "", False, True)
    assert _pump(app, lambda: stages) and app.path_now()[0] == "map"
    app._cancel_job()
    assert _pump(app, lambda: not app.busy) and stages == ["hear"] and "kept" in app.status.get()
    assert app.path_now() is None


def test_a_name_becomes_a_song_with_lyrics_on_the_map(make_app, library, steps, tmp_path, monkeypatch):  # noqa: F811
    from musiclib import lyrics
    from musiclib.ui import get_music

    def download(lib, dest, rows, on_count, **more):
        steps.append(("download", dest, [r["title"] for r in rows]))
        for r in rows:
            file = tmp_path / "new.mp3"
            file.write_bytes(b"sound")
            lib.upsert_track(r["artist"], r["title"], local_path=str(file), duration=180)
            lib.conn.commit()
        on_count(1, 1)
        return len(rows), []

    def look(lib, row):
        steps.append(("lyrics", row["title"]))
        lyrics.save(lib, row["id"], "la la", lyrics.LRCLIB, looked=True)
        return True

    monkeypatch.setattr(get_music.dl, "download_missing", download)
    monkeypatch.setattr(lyrics, "look", look)
    monkeypatch.setattr(lyrics, "PAUSE", 0)
    library.set_setting("download_dir", str(tmp_path))
    app = make_app(library.path)
    app.open_map()
    page = app.pages["map"]
    page.wish.set("Bia - New One")
    page._get()
    assert _pump(app, lambda: app._path_window) and steps == [] and library.track_id("Bia", "New One") is None
    _press(app, "Get it")
    assert _pump(app, lambda: "The map is ready" in app.status.get())
    new = library.track_id("Bia", "New One")
    assert steps == [("download", str(tmp_path), ["New One"]), ("lyrics", "New One"), "packages", ("sound",), "hear", "place"]
    assert page.songs[page._pointed]["id"] == new and page.wish.get() == get_music_hint()
    assert app.lyrics_online.get()  # the question said so
    # and a later download of any other kind gets there by itself
    steps.clear()
    monkeypatch.setattr(parts, "packages_wanted", lambda lyrics: [])
    monkeypatch.setattr(parts, "models_wanted", lambda db, uses: [])
    with library.tx():
        library.upsert_track("Bia", "Another")
    row = library.conn.execute("SELECT * FROM tracks WHERE title='Another'").fetchone()
    app._run_download("Downloading", [row], lambda rows: lambda lib, job: download(lib, "x", rows, job.count))
    assert _pump(app, lambda: "place" in steps and not app.busy)
    assert steps == [("download", "x", ["Another"]), ("lyrics", "Another"), "hear", "place"]


def get_music_hint():
    from musiclib.ui.map_page import GET_HINT

    return GET_HINT


def test_a_star_plays_and_the_closest_ones_follow(make_app, library, monkeypatch):  # noqa: F811
    pytest.importorskip("numpy")
    _small_map(library.path, [1, 3, 2])
    app = make_app(library.path)
    app.open_map()
    page = app.pages["map"]
    assert _pump(app, lambda: page._seen is not None)
    queued = []
    monkeypatch.setattr(app.player, "set_queue", lambda rows, start: queued.append([r["id"] for r in rows]))

    class At:
        x, y = (int(v) for v in page._seen[0][:2])

    page._press(At)
    page._release(At)
    assert queued == [[1, 3, 2]]
    page.filter.set("star 2")
    assert list(page._found) == [2] and "1 star match" in page.says.get()


def test_similar_songs_spread_out_from_the_one_chosen():
    from musiclib.songmap.songs import similar, version_of

    #        0         1       2    3       4    5
    near = [[1, 2, 3], [4, 0], [5], [0, 1], [5], None]
    names = [version_of("Ana", t) for t in ("A", "B", "C", "C - Live", "D", "E")]
    assert similar(near, names, 0) == [1, 2, 4, 5]  # not the other version of C, and what leads on comes later
    assert similar(near, names, 0, most=2) == [1, 2] and similar(near, names, 5) == []
    assert similar([[1], [0], []], [("a", "x"), ("a", "x"), ("b", "y")], 0) == []  # only itself once more


def test_play_similar_songs_from_the_menu(make_app, library, monkeypatch):  # noqa: F811
    from musiclib import menus
    from musiclib.ui import song_map

    with library.tx():
        for n in range(1, 4):
            library.conn.execute("UPDATE tracks SET title=? WHERE id=?", (f"Star {n}", n))
    app = make_app(library.path)
    asked, made, opened, said = [], [], [], [False]
    monkeypatch.setattr(song_map.messagebox, "askyesno", lambda title, text: asked.append(text) or said[0])
    monkeypatch.setattr(app, "make_map", lambda: made.append(1))
    monkeypatch.setattr(menus.Menu, "post", lambda self, *a: opened.append(self))

    def entry(*ids):
        app.tree.selection_set([str(i) for i in ids])
        app.update()
        x, y, w, h = app.tree.bbox(str(ids[0]))
        app._tree_menu(SimpleNamespace(x=x + 5, y=y + h // 2, x_root=0, y_root=0))
        item = next(i for i in opened[-1].items if i.label == "Play similar songs")
        return item.state, item.command

    assert entry(4)[0] == "disabled" and entry(1, 2)[0] == "disabled"  # without a file; more than one
    state, choose = entry(1)
    choose()
    assert state == "normal" and "no map yet" in asked[0] and not made
    _small_map(library.path, [1, 3, 2])
    file = parts.folder(library.path) / "map.json"
    there = json.loads(file.read_text())
    there["maps"]["sound"]["near"] = [[2], [], [1]]
    file.write_text(json.dumps(there))
    played = []
    monkeypatch.setattr(app.player, "_start", lambda row, start=0.0: played.append(row["id"]) or True)
    entry(1)[1]()
    assert played == [1] and [r["id"] for r in app.player.queue] == [1, 2, 3] and app.player._order == [0, 1, 2]
    assert app.status.get() == "2 songs that sound like 'Star 1' follow it"
    app.player.queue, app.player._order = app.player.queue[:1], [0]
    entry(1)[1]()  # it is playing: it plays on
    assert played == [1] and [r["id"] for r in app.player.queue] == [1, 2, 3] and app.player.current["id"] == 1
    assert "Star 2" in app.queue_then.get()
    monkeypatch.setattr(random, "shuffle", lambda order: order.reverse())
    app._set_shuffle(True)  # then they are mixed, whether it starts or plays on
    for times in (1, 2):
        entry(1)[1]()
        assert len(played) == times and app.player._order == [0, 2, 1] and "Star 3" in app.queue_then.get()
        app.player.stop()

    # the same from inside the song, where what there is to say is said on the page
    heard = []
    app._map_server = SimpleNamespace(tell_pages=lambda what, more="": heard.append((what, more)), tell_now=lambda: None, stop=lambda: None)
    app.player.queue, app.player._order, app.player.index = [app._song_row(1)], [0], 0
    app._map_says({"do": "similar"})
    assert heard == [("say", "2 songs that sound like this follow, mixed")] and len(app.player.queue) == 3 and len(played) == 2
    app._set_shuffle(False)
    app.player.queue, app.player._order, app.player.index = [app._song_row(3)], [0], 0
    app._map_says({"do": "similar"})
    assert heard[-1][1] == "Nothing on the map sounds like this song" and len(app.player.queue) == 1
    there["songs"][1]["id"] = 98
    file.write_text(json.dumps(there))
    os.utime(file, (2, 2))
    app._map_says({"do": "similar"})
    assert "not on the map yet" in heard[-1][1] and len(asked) == 1  # and no question in a window behind the page

    there["songs"][0]["id"], said[0] = 99, True  # a song that came later
    file.write_text(json.dumps(there))
    os.utime(file, (1, 1))
    entry(1)[1]()
    assert "not on the map" in asked[1] and made == [1] and played == [1, 1]


def test_the_map_keeps_up_with_the_mouse_and_counts_only_what_changed(make_app, library, monkeypatch):  # noqa: F811
    pytest.importorskip("numpy")
    from musiclib import lyrics
    from musiclib.songmap import sky

    _small_map(library.path, [1, 3, 2])
    app = make_app(library.path)
    app.open_map()
    page = app.pages["map"]
    assert _pump(app, lambda: page._seen is not None)
    _pump(app, lambda: False, 0.3)
    drawn, counted, real, count = [], [], sky.picture, lyrics.counts
    monkeypatch.setattr(sky, "picture", lambda *a: drawn.append(a[-1]) or real(*a))
    monkeypatch.setattr(lyrics, "counts", lambda lib: counted.append(1) or count(lib))

    class At:
        x, y = 50, 40

    page._press(At)
    At.x = 90
    page._turn(At)
    app.update()
    w, h = page.sky.winfo_width(), page.sky.winfo_height()
    assert drawn == [2] and 0 <= page._image.width() - w <= 1 and 0 <= page._image.height() - h <= 1
    page._release(At)  # let go: sharp at once
    app.update()
    assert drawn == [2, 1] and page._image.width() == w
    page._wheel(At, 120)
    assert _pump(app, lambda: drawn[2:] == [2, 1])  # and after the wheel, in a moment

    version = ["one"]  # what reads files in the background also changes the library
    monkeypatch.setattr(app, "_library_version", lambda: version[0])
    page.show_steps()
    counted.clear()
    app.set_view("songs")
    app.open_map()
    assert counted == [] and page.steps["songs"].cget("text").startswith("1 Songs: 3")
    with contextlib.closing(Library(library.path)) as other:
        other.conn.execute("UPDATE tracks SET local_path=NULL WHERE id=1")
        other.conn.commit()
    version[0] = "two"
    page.show_steps()
    assert counted == [1] and page.steps["songs"].cget("text").startswith("1 Songs: 2")


def test_the_whole_map_is_arranged_afresh_when_you_ask(make_app, library, steps):  # noqa: F811
    _small_map(library.path, [1, 2])
    app = make_app(library.path)
    app.make_map()
    app.update()
    boxes = [w for w in app._path_window.winfo_children() if w.winfo_class() == "TCheckbutton"]
    next(w for w in boxes if "afresh" in w.cget("text")).invoke()
    _press(app, "Update my map")
    assert _pump(app, lambda: "25 songs" in app.status.get()) and steps[-2:] == ["hear", "afresh"]


def test_the_folder_for_your_own_cats_is_opened_and_explained(make_app, library, monkeypatch):  # noqa: F811
    import os
    import webbrowser

    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(webbrowser, "open", opened.append)
    app = make_app(library.path)
    app.open_visitors()
    folder = parts.folder(library.path) / "visitors"
    assert folder.is_dir() and len(opened) == 1 and "Put transparent .webm" in app.status.get()
    for name in ("run.WEBM", "walk.mp4"):
        (folder / name).write_bytes(b"x")
    app.open_visitors()
    assert app.status.get().startswith("1 video here drifts by") and "1 can't be used" in app.status.get()


def test_the_song_plays_on_in_musiclib_while_you_are_inside(make_app, library, monkeypatch):  # noqa: F811
    from musiclib.songmap import server

    opened, pinned = [], []
    monkeypatch.setattr(server, "open_window", lambda address, profile, **how: opened.append((address, how)))
    monkeypatch.setattr(server, "keep_on_top", pinned.append)
    monkeypatch.setattr(parts, "has_ffmpeg", lambda: True)
    monkeypatch.setattr(parts, "packages_wanted", lambda lyrics: [])
    _small_map(library.path, [1, 2, 3])
    app = make_app(library.path)
    app.step_inside()
    assert not opened and "Play a song first" in app.status.get()
    monkeypatch.setattr(app.player, "_start", lambda row, start=0.0: setattr(app.player, "paused", False) or True)
    monkeypatch.setattr(app.player, "position", lambda: 42.0)
    assert app._start_queue([app._song_row(i) for i in (1, 2, 3)], 0)
    app.step_inside()
    app.step_inside()  # it takes a moment to open: one window is enough
    here = app._map_server.address
    assert opened == [(f"{here}?inside=1", {"whole_screen": True})] and app.player.state == "playing"
    now = app._map_server.now()
    assert (now["player"], now["id"], now["at"], now["playing"], now["song"]["title"]) == (True, 1, 42.0, True, "One")

    told = []
    monkeypatch.setattr(app._map_server, "tell_pages", lambda what, more="": told.append((what, more and json.loads(more))))
    app._map_server._pages.add(None)  # one is looking

    def wish(**what):
        threading.Thread(target=app._map_server.on_wish, args=(what,)).start()
        _pump(app, lambda: app.q.empty(), 1)
        _pump(app, lambda: False, 0.15)

    wish(do="volume", to=0.25)
    assert app.player.volume == app.vol_var.get() == 0.25 and told[-1][1]["volume"] == 0.25
    assert _pump(app, lambda: app.lib.get_setting("volume") == "0.25")
    wish(do="mute")
    assert app.player.muted and told[-1][1]["muted"] and app._map_server.now()["volume"] == 0.25
    wish(do="next")
    assert app.player.current["id"] == 2 and told[-1][1]["id"] == 2
    wish(do="play", ids=[3, 1, 999])
    assert [r["id"] for r in app.player.queue] == [3, 1] and app.player.current["id"] == 3
    wish(do="shuffle")
    assert app.player.shuffle and app.shuffle_var.get() and told[-1][1]["shuffle"] and app.player.current["id"] == 3
    app._set_shuffle(False)  # in musiclib's own window
    assert told[-1][1]["shuffle"] is False and app.player._order == [0, 1]
    monkeypatch.setattr(app.player, "position", lambda: 1.0)
    wish(do="next")
    wish(do="previous")
    assert app.player.current["id"] == 3
    sought, shown = [], []
    monkeypatch.setattr(app.player, "seek", sought.append)
    monkeypatch.setattr(app, "show_window", lambda: shown.append(1))
    wish(do="seek", to=99.5)
    wish(do="front")
    assert sought == [99.5] and shown == [1]

    wish(do="place", spot=[-900, 40, 500, 300])
    app._stepped_at = 0
    app._inside_key(SimpleNamespace(state=1))  # Ctrl+Shift+I
    assert opened[-1] == (f"{here}?inside=3&small", {"small": (-900, 40, 500, 300)})
    assert until(lambda: pinned == [True])
    wish(do="pin")
    assert until(lambda: pinned == [True, False]) and app.lib.get_setting("inside_on_top") == "0"
    app._map_server._pages.clear()


def test_songs_are_found_on_the_map(make_app, library, monkeypatch):  # noqa: F811
    np = pytest.importorskip("numpy")
    from musiclib.ui import song_map

    library.create_playlist("Mine", [1, 2, 4])
    _small_map(library.path, [1, 3, 2])
    file = parts.folder(library.path) / "map.json"
    made = json.loads(file.read_text())
    made["maps"]["sound"]["at"] = [[1, 0, 0], [0, -1, 0], [-0.5, 0.5, -0.7]]
    file.write_text(json.dumps(made))
    app = make_app(library.path)
    page, asked = app.pages["map"], []
    monkeypatch.setattr(song_map.messagebox, "askyesno", lambda title, text: asked.append(text) and False)
    monkeypatch.setattr(app.player, "_start", lambda row, start=0.0: True)

    def in_front(i):
        """Is this star in the middle of the page, and nearer than the others?"""
        def there():
            seen, w, h = page._seen, page.sky.winfo_width(), page.sky.winfo_height()
            return (seen is not None and page._gliding is None and page._moving is None
                    and np.hypot(seen[i][0] - w / 2, seen[i][1] - h / 2) < 2 and seen[:, 2].argmax() == i)

        return _pump(app, there)

    app.show_on_map([app._song_row(2)])
    assert app.view.get() == "map" and in_front(2) and page._pointed == 2
    app.show_on_map([app._song_row(1)])
    assert in_front(0)  # also from one side to the other
    app.show_on_map([app._song_row(4)])
    assert "not on the map" not in asked[0] and "on the map yet" in asked[0] and page._pointed == 0

    app.show_list_on_map("Mine")
    assert (page._lit > 0.5).tolist() == [True, False, True] and page.says.get() == "Mine: 2 stars of 3 songs" and page._all.winfo_manager()
    page.filter.set("star 2")
    assert (page._lit > 0.5).tolist() == [False, False, True]
    page._all.invoke()
    assert page._lit.tolist() == [1, 1, 1] and not page._all.winfo_manager() and page.filter.get() == ""
    app.show_groups_on_map("folder", [str(parts.folder(library.path).parent)])
    assert page.says.get().endswith(": 3 stars")
    page.show_all()
    app.update()

    app._start_queue([app._song_row(3)], 0)
    assert in_front(1)  # the one that plays
    page.follows.set(False)
    page._follow_changed()
    app._start_queue([app._song_row(2)], 0)
    assert page._gliding is None and in_front(1) and app.lib.get_setting("map_follow") == "0"
    app.set_view("songs")
    app.tree.selection_set("1")
    app.update()
    app.open_map()
    assert in_front(0) and page._pointed == 0  # the one selected in the song list
    page._press(SimpleNamespace(x=5, y=5))
    assert page._gliding is None


def test_the_command_says_what_is_missing(library, capsys, monkeypatch):
    from musiclib import cli

    monkeypatch.setattr(parts, "has_ffmpeg", lambda: True)
    monkeypatch.setattr("builtins.input", lambda question: "n")
    assert cli.main(["--db", library.path, "map"]) == 1 and "map --update" in capsys.readouterr().out
    assert cli.main(["--db", library.path, "map", "--update"]) == 1
    assert "non-commercial" in capsys.readouterr().out  # and nothing was fetched
