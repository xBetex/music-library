import pytest


@pytest.fixture(autouse=True)
def no_real_firefox(monkeypatch):
    """No test reads the sign-in of the person who runs it, or opens their Firefox."""
    from musiclib import youtube_login

    monkeypatch.setattr(youtube_login, "_firefox_dirs", lambda: [])
    monkeypatch.setattr(youtube_login, "open_firefox", lambda: pytest.fail("a test opened Firefox"))


@pytest.fixture(autouse=True)
def _no_lyrics_site(monkeypatch):
    """No test asks lrclib.net for lyrics."""
    from musiclib import lyrics

    monkeypatch.setattr(lyrics, "SITE", "http://127.0.0.1:9/")
