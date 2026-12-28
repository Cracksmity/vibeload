import hashlib
import io
import json
import os
import sys
import zipfile

import pytest

from vibeloader import updater


def test_parse_version_numeric_order():
    assert updater.parse_version("2026.08.19") == (2026, 8, 19)
    assert updater.parse_version("2026.8.19.1") > updater.parse_version("2026.08.19")
    assert updater.parse_version("2026.10.1") > updater.parse_version("2026.9.30")
    assert updater.parse_version("") == (0,)


def test_ejs_requirement():
    info = {"requires_dist": ["brotli; extra == 'default'", "yt-dlp-ejs==0.8.0; extra == 'default'"]}
    assert updater._ejs_requirement(info) == "0.8.0"
    assert updater._ejs_requirement({"requires_dist": None}) is None


def test_pick_ffmpeg_asset_prefers_newest_stable():
    assets = [
        {"name": "ffmpeg-master-latest-win64-gpl.zip"},
        {"name": "ffmpeg-n8.1-latest-win64-gpl-8.1.zip"},
        {"name": "ffmpeg-n9.0-latest-win64-gpl-9.0.zip"},
        {"name": "ffmpeg-n9.0-latest-win64-gpl-shared-9.0.zip"},
        {"name": "ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz"},
        {"name": "ffmpeg-n9.0-latest-linux64-gpl-9.0.tar.xz"},
        {"name": "ffmpeg-master-latest-linux64-gpl.tar.xz"},
    ]
    assert updater.pick_ffmpeg_asset(assets, platform_name="win32")["name"] == "ffmpeg-n9.0-latest-win64-gpl-9.0.zip"
    assert updater.pick_ffmpeg_asset(assets[:1], platform_name="win32")["name"] == "ffmpeg-master-latest-win64-gpl.zip"
    assert updater.pick_ffmpeg_asset(assets, platform_name="linux", arch="x86_64")["name"] == (
        "ffmpeg-n9.0-latest-linux64-gpl-9.0.tar.xz"
    )
    assert updater.pick_ffmpeg_asset(assets[-1:], platform_name="linux", arch="x86_64")["name"] == (
        "ffmpeg-master-latest-linux64-gpl.tar.xz"
    )


def _make_overlay(tmp_path, version):
    base = tmp_path / "ytdlp_lib"
    (base / "yt_dlp").mkdir(parents=True)
    (base / "VIBELOADER_OVERLAY.json").write_text(json.dumps({"yt_dlp": version}))
    return str(base)


def test_activate_overlay_only_when_newer_and_frozen(tmp_path, monkeypatch):
    base = _make_overlay(tmp_path, "2026.9.1")
    monkeypatch.setattr(updater, "overlay_dir", lambda: base)
    monkeypatch.setattr(sys, "path", list(sys.path))

    monkeypatch.setattr(updater, "is_frozen", lambda: False)
    assert updater.activate_overlay() is None  # en desarrollo manda pip

    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    monkeypatch.setattr(updater, "embedded_ytdlp_version", lambda: "2026.10.1")
    assert updater.activate_overlay() is None  # el .exe trae una más nueva
    assert base not in sys.path

    monkeypatch.setattr(updater, "embedded_ytdlp_version", lambda: "2026.8.19")
    assert updater.activate_overlay() == "2026.9.1"
    assert sys.path[0] == base


def test_activate_overlay_ignores_incomplete(tmp_path, monkeypatch):
    base = tmp_path / "ytdlp_lib"
    base.mkdir()
    (base / "VIBELOADER_OVERLAY.json").write_text(json.dumps({"yt_dlp": "2099.1.1"}))
    monkeypatch.setattr(updater, "overlay_dir", lambda: str(base))
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    assert updater.activate_overlay() is None  # falta la carpeta yt_dlp
    assert os.path.isdir(base)


def test_pip_update_ytdlp_detects_real_change(monkeypatch):
    import subprocess

    class FakeRes:
        returncode = 0
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: FakeRes())

    # Sin cambio de versión → None (no muestra banner de reinicio en vano).
    monkeypatch.setattr(updater, "_installed_ytdlp_version_subprocess", lambda: "2026.8.19")
    assert updater.pip_update_ytdlp("2026.8.19", logger=lambda _m: None) is None

    # Con versión más nueva → devuelve la versión instalada.
    monkeypatch.setattr(updater, "_installed_ytdlp_version_subprocess", lambda: "2026.9.1")
    assert updater.pip_update_ytdlp("2026.8.19", logger=lambda _m: None) == "2026.9.1"


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_extract_wheel_valid_and_blocks_zip_slip(tmp_path):
    good = _make_zip_bytes({
        "yt_dlp/__init__.py": b"ok = True\n",
        "yt_dlp-1.0.dist-info/METADATA": b"meta",
        "yt_dlp-1.0.data/data/man.1": b"man",
    })
    dest = tmp_path / "ok"
    dest.mkdir()
    updater._extract_wheel(good, str(dest))
    assert (dest / "yt_dlp" / "__init__.py").read_bytes() == b"ok = True\n"
    assert not (dest / "yt_dlp-1.0.dist-info").exists()
    assert not (dest / "yt_dlp-1.0.data").exists()

    for evil_name in ("../evil.py", "a/../../evil.py", r"..\evil.py", "/abs/evil.py", "C:/evil.py"):
        bad = _make_zip_bytes({evil_name: b"bad"})
        out = tmp_path / "bad"
        out.mkdir(exist_ok=True)
        with pytest.raises(RuntimeError):
            updater._extract_wheel(bad, str(out))


def test_swap_overlay_dir_rolls_back_on_error(tmp_path, monkeypatch):
    base = tmp_path / "ytdlp_lib"
    tmp = tmp_path / "ytdlp_lib.new"
    base.mkdir()
    tmp.mkdir()
    (base / "marker.txt").write_text("old", encoding="utf-8")
    (tmp / "marker.txt").write_text("new", encoding="utf-8")

    real_replace = os.replace

    def flaky_replace(src, dst):
        if src == str(tmp) and dst == str(base):
            raise PermissionError("AV lock simulado")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    with pytest.raises(PermissionError):
        updater._swap_overlay_dir(str(tmp), str(base))
    assert (base / "marker.txt").read_text(encoding="utf-8") == "old"


def test_requires_ejs_handles_non_exact_specifiers():
    info = {"requires_dist": ["brotli", "yt-dlp-ejs>=0.9.0,<1; extra == 'default'"]}
    assert updater._ejs_requirement(info) is None
    assert updater._requires_ejs(info) is True
    assert updater._requires_ejs({"requires_dist": ["brotli"]}) is False


def test_read_bounded_rejects_oversized():
    assert updater._read_bounded(io.BytesIO(b"12345"), 5, "test") == b"12345"
    with pytest.raises(RuntimeError):
        updater._read_bounded(io.BytesIO(b"123456"), 5, "test")


def test_install_ffmpeg_cleans_staged_new_files_on_replace_error(tmp_path, monkeypatch):
    payload = _make_zip_bytes({
        "ffmpeg-n7.1/bin/ffmpeg.exe": b"FFMPEG",
        "ffmpeg-n7.1/bin/ffprobe.exe": b"FFPROBE",
    })
    digest = hashlib.sha256(payload).hexdigest()
    asset = {"name": "ffmpeg.zip", "size": len(payload), "browser_download_url": "https://example.com/ffmpeg.zip"}

    class FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(updater.urllib.request, "urlopen", lambda *_a, **_kw: FakeResp(payload))
    monkeypatch.setattr(os, "replace", lambda *_a: (_ for _ in ()).throw(PermissionError("en uso")))

    dest_bin = tmp_path / "ffmpeg" / "bin"
    with pytest.raises(PermissionError):
        updater.install_ffmpeg(str(dest_bin), asset_info=(asset, digest))
    assert not list(dest_bin.glob("*.new"))
    assert not list((tmp_path / "ffmpeg").glob("*.part"))
