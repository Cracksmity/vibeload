import io

import pytest

from vibeloader import thumbnails
from vibeloader.urls import _host_is_meta, find_url_in_text, is_http_url, looks_like_supported_url


@pytest.mark.parametrize(
    "url, known",
    [
        ("https://www.youtube.com/watch?v=abc", True),
        ("https://youtu.be/abc", True),
        ("https://vm.tiktok.com/xyz/", True),
        ("https://x.com/user/status/1", True),
        ("https://www.threads.com/@user/post/123", True),
        ("https://www.netflix.com/title/1", False),  # antes pasaba por contener "x.com"
        ("https://www.dropbox.com/s/a", False),
        ("https://example.com/?u=youtube.com", False),  # el host manda, no la query
        ("ftp://youtube.com/a", False),
        ("youtube.com/watch?v=abc", False),
    ],
)
def test_looks_like_supported_url(url, known):
    assert looks_like_supported_url(url) is known


@pytest.mark.parametrize(
    "url, ok",
    [
        ("https://www.ted.com/talks/x", True),  # sitio no listado: se acepta igual
        ("http://archive.org/details/x", True),
        ("https://localhost/x", False),
        ("https://youtu.be/abc\nhttps://other.com", False),
        ("https://youtu.be/abc\tdef", False),
        ("hola mundo", False),
        ("", False),
    ],
)
def test_is_http_url(url, ok):
    assert is_http_url(url) is ok


@pytest.mark.parametrize(
    "text, expected",
    [
        ("mira esto: https://youtu.be/abc.", "https://youtu.be/abc"),
        ("(https://youtu.be/abc)", "https://youtu.be/abc"),
        ("«https://youtu.be/abc»", "https://youtu.be/abc"),
        ("https://en.wikipedia.org/wiki/Foo_(bar)", "https://en.wikipedia.org/wiki/Foo_(bar)"),
        ('<a href="https://youtu.be/abc">', "https://youtu.be/abc"),
        ("sin enlaces", None),
    ],
)
def test_find_url_in_text(text, expected):
    assert find_url_in_text(text) == expected


def test_threads_com_is_meta():
    assert _host_is_meta("www.threads.com") is True
    assert _host_is_meta("threads.com") is True


def test_thumbnails_scheme_and_size_bounds(monkeypatch):
    urls = thumbnails.collect_thumbnail_urls({
        "thumbnail": "file:///etc/passwd",
        "thumbnails": [
            {"url": "httpfoo://bad.example/1.jpg", "width": 100, "height": 100},
            {"url": "https://i.ytimg.com/vi/abc/hqdefault.jpg", "width": 480, "height": 360},
        ],
    })
    assert urls == ["https://i.ytimg.com/vi/abc/hqdefault.jpg"]

    with pytest.raises(ValueError):
        thumbnails.fetch_thumbnail_bytes("file:///C:/Windows/win.ini")

    class FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(thumbnails.urllib.request, "urlopen", lambda *_a, **_kw: FakeResp(b"x" * 20))
    assert thumbnails.fetch_thumbnail_bytes("https://i.ytimg.com/a.jpg", max_bytes=20) == b"x" * 20
    with pytest.raises(ValueError):
        thumbnails.fetch_thumbnail_bytes("https://i.ytimg.com/a.jpg", max_bytes=10)
