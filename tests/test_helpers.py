import os

import pytest

from vibeloader.errors import ClipTimestampError, friendly
from vibeloader.urls import _host_is_meta, _host_is_youtube
from vibeloader.utils import (
    FolderSnapshot,
    format_duration,
    parse_time,
    pick_auto_output_path,
    pick_id_output_path,
    trim_srt_file,
    trim_srt_text,
    windows_safe_video_name,
)
from vibeloader.ytdlp_core import clip_seconds, validate_clip_against_duration


@pytest.mark.parametrize(
    "text, expected",
    [
        ("90", 90),
        ("90s", 90),
        ("1m30s", 90),
        ("2m", 120),
        ("1:30", 90),
        ("1:00:05", 3605),
        ("0,5", 0.5),
        ("", None),
        ("   ", None),
        ("abc", None),
        ("1:2:3:4", None),
        ("nan", None),
        ("inf", None),
        ("-inf", None),
        ("1:-30", None),
        ("-1:30", None),
    ],
)
def test_parse_time(text, expected):
    assert parse_time(text) == expected


@pytest.mark.parametrize(
    "seconds, expected",
    [(0, "0:00"), (59, "0:59"), (61, "1:01"), (3605, "1:00:05"), (None, ""), (-1, ""), ("x", "")],
)
def test_format_duration(seconds, expected):
    assert format_duration(seconds) == expected


def test_windows_safe_video_name():
    assert windows_safe_video_name('a<b>c:"d/e\\f|g?h*') == "abcdefgh"
    assert windows_safe_video_name("  hola   mundo . ") == "hola mundo"
    assert windows_safe_video_name("") == "video"
    assert windows_safe_video_name("???") == "video"
    assert len(windows_safe_video_name("x" * 500, max_len=50)) == 50


def test_friendly_maps_known_errors():
    assert "privado" in friendly("ERROR: Private video. Sign in")
    assert friendly("") == "Algo salió mal."
    assert friendly("linea uno\nlinea dos") == "linea uno"


@pytest.mark.parametrize(
    "host, yt, meta",
    [
        ("www.youtube.com", True, False),
        ("youtu.be", True, False),
        ("music.youtube.com", True, False),
        ("m.facebook.com", False, True),
        ("fb.watch", False, True),
        ("www.instagram.com", False, True),
        ("notyoutube.com", False, False),
        ("evilfacebook.com", False, False),
    ],
)
def test_host_detection(host, yt, meta):
    assert _host_is_youtube(host) is yt
    assert _host_is_meta(host) is meta


def test_validate_clip_ok():
    validate_clip_against_duration("0:10", "0:20", 60)
    validate_clip_against_duration("", "", 60)
    validate_clip_against_duration("10", "", 60)


@pytest.mark.parametrize(
    "start, end",
    [("0:30", "0:10"), ("0:10", "2:00"), ("60", ""), ("abc", ""), ("", "1;30"), ("nan", ""), ("1:-10", "")],
)
def test_validate_clip_rejects(start, end):
    with pytest.raises(ClipTimestampError):
        validate_clip_against_duration(start, end, 60)


def test_clip_seconds_rejects_invalid_text():
    assert clip_seconds("", "") is None
    assert clip_seconds("0:10", "0:25") == (10.0, 25.0)
    with pytest.raises(ClipTimestampError):
        clip_seconds("1;30", "")
    with pytest.raises(ClipTimestampError):
        clip_seconds("", "nan")


def test_windows_safe_video_name_reserved_and_control():
    assert windows_safe_video_name("CON") == "_CON"
    assert windows_safe_video_name("nul") == "_nul"
    assert windows_safe_video_name("COM1.test") == "_COM1.test"
    assert windows_safe_video_name("hola\x00\tmundo") == "hola mundo"


def test_pick_auto_output_path_preserves_id_and_dedups(tmp_path):
    long_title = "A" * 180
    src = tmp_path / "src.vlsrc.mp4"
    src.write_bytes(b"0")

    p1 = pick_auto_output_path(str(tmp_path), long_title, "abc123", str(src))
    open(p1, "wb").close()
    p2 = pick_auto_output_path(str(tmp_path), long_title, "abc123", str(src))
    assert p2 != p1 and "[abc123]" in os.path.basename(p2)
    open(p2, "wb").close()
    p3 = pick_auto_output_path(str(tmp_path), long_title, "abc123", str(src))
    assert p3 not in (p1, p2) and "(2)" in os.path.basename(p3)


def test_pick_id_output_path_sanitizes_and_dedups(tmp_path):
    p1 = pick_id_output_path(str(tmp_path), "../../evil:id/1")
    assert os.path.dirname(os.path.abspath(p1)) == os.path.abspath(str(tmp_path))
    assert os.path.basename(p1) == "evilid1.mp4"
    open(p1, "wb").close()
    p2 = pick_id_output_path(str(tmp_path), "../../evil:id/1")
    assert os.path.basename(p2) == "evilid1 (2).mp4"


def test_trim_srt_text_and_file(tmp_path):
    raw = (
        "\ufeff1\r\n00:00:02,000 --> 00:00:05,000\r\nFuera\r\n\r\n"
        "2\r\n00:00:08,000 --> 00:00:12,500\r\nSolapado inicio\r\n\r\n"
        "3\r\n00:00:15,000 --> 00:00:25,000\r\nSolapado fin\r\n\r\n"
        "4\r\n00:01:00,000 --> 00:01:05,000\r\nDespues\r\n"
    )
    out, count = trim_srt_text(raw, start=10.0, end=20.0)
    assert count == 2
    assert "1\n00:00:00,000 --> 00:00:02,500\nSolapado inicio" in out
    assert "2\n00:00:05,000 --> 00:00:10,000\nSolapado fin" in out
    assert "Fuera" not in out and "Despues" not in out

    src = tmp_path / "in.srt"
    dst = tmp_path / "out.srt"
    src.write_text(raw, encoding="utf-8")
    assert trim_srt_file(str(src), str(dst), start=10.0, end=20.0) == 2
    assert dst.exists() and "Solapado inicio" in dst.read_text(encoding="utf-8")


def test_detect_cookie_browser_requires_firefox_cookies_and_finds_brave(tmp_path, monkeypatch):
    import sys

    from vibeloader import browsers
    from vibeloader.browsers import detect_cookie_browser

    monkeypatch.setattr(browsers.sys, "platform", "win32")
    appdata = tmp_path / "roaming"
    local = tmp_path / "local"
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("LOCALAPPDATA", str(local))

    # Carpeta vacía de Firefox (sin cookies.sqlite) + Brave instalado → Brave.
    (appdata / "Mozilla" / "Firefox" / "Profiles" / "empty.default").mkdir(parents=True)
    (local / "BraveSoftware" / "Brave-Browser" / "User Data").mkdir(parents=True)
    assert detect_cookie_browser() == "brave"

    # Con cookies.sqlite en Firefox → Firefox tiene prioridad.
    (appdata / "Mozilla" / "Firefox" / "Profiles" / "empty.default" / "cookies.sqlite").write_bytes(b"")
    assert detect_cookie_browser() == "firefox"
    assert sys.platform  # mantiene lint limpio


def test_folder_snapshot_never_touches_preexisting_files(tmp_path):
    # Archivos previos del usuario (incluyendo nombres parecidos a temporales o portadas).
    pre_flac = tmp_path / "Cancion.flac"
    pre_jpg = tmp_path / "Cancion.jpg"
    pre_part = tmp_path / "otro.part"
    for p in (pre_flac, pre_jpg, pre_part):
        p.write_bytes(b"user")

    snap = FolderSnapshot(str(tmp_path))

    # Archivos creados durante el trabajo.
    result = tmp_path / "Cancion.mp4"
    sidecar_srt = tmp_path / "Cancion.es.srt"
    tmp_src = tmp_path / "abc.vlsrc.webm"
    tmp_out = tmp_path / "Cancion.vlout.temp.mp4"
    tmp_sub = tmp_path / "abc.vlsub.es.srt"
    loose_webp = tmp_path / "Cancion.webp"
    ytdl_frag = tmp_path / "abc.f137.mp4"
    for p in (result, sidecar_srt, tmp_src, tmp_out, tmp_sub, loose_webp, ytdl_frag):
        p.write_bytes(b"job")

    after_ok = {os.path.basename(p) for p in snap.leftovers_after_success(str(result))}
    assert after_ok == {"abc.vlsrc.webm", "Cancion.vlout.temp.mp4", "abc.vlsub.es.srt", "Cancion.webp", "abc.f137.mp4"}
    assert "Cancion.mp4" not in after_ok
    assert "Cancion.es.srt" not in after_ok
    assert not (after_ok & {"Cancion.flac", "Cancion.jpg", "otro.part"})

    after_fail = {os.path.basename(p) for p in snap.leftovers_after_failure([str(result)])}
    assert "Cancion.mp4" in after_fail
    assert "abc.vlsrc.webm" in after_fail
    assert "Cancion.vlout.temp.mp4" in after_fail
    assert not (after_fail & {"Cancion.flac", "Cancion.jpg", "otro.part"})
