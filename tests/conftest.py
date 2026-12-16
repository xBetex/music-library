import pytest


@pytest.fixture(autouse=True)
def no_real_firefox(monkeypatch):
    """No test reads the sign-in of the person who runs it, or opens their Firefox."""
    from musiclib import youtube_login

    monkeypatch.setattr(youtube_login, "_firefox_dirs", lambda: [])
    monkeypatch.setattr(youtube_login, "open_firefox", lambda: pytest.fail("a test opened Firefox"))
