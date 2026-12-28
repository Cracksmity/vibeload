import hashlib
import io
import json
import os
import sys
import tarfile

import pytest

from vibeloader import browsers, ffmpeg_core, jobs, settings, tools, updater
from vibeloader.config import PRESET_MAX, PRESET_MP3, PRESET_WHATSAPP
from vibeloader.ffmpeg_core import MediaInfo, build_mp3_cmd, local_media_summary
from vibeloader.jobs import JobRunner
from vibeloader.urls import extract_local_path, is_local_file
from vibeloader.utils import format_file_size, pick_local_output_path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def _make_tar_bytes(entries: dict[str, bytes | tuple[str, str]], mode: str = "w:gz") -> bytes:
    """entries: nombre -> bytes (archivo regular) o ('symlink', linkname)."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode=mode) as tf:
        for name, val in entries.items():
            ti = tarfile.TarInfo(name=name)
            if isinstance(val, tuple) and val[0] == "symlink":
                ti.type = tarfile.SYMTYPE
                ti.linkname = val[1]
                tf.addfile(ti)
            else:
                data = val
                ti.size = len(data)
                ti.mode = 0o755 if name.endswith(("VibeLoader", "/ffmpeg", "/ffprobe")) else 0o644
                tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


# ------------------------------------------------------------
# Compatibilidad Linux Mint (rutas XDG, carpetas en español, navegadores)
# ------------------------------------------------------------


def test_app_data_dir_uses_xdg_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(tools.sys, "platform", "linux")
    xdg = tmp_path / "xdg_data"
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    out = tools.app_data_dir()
    assert out == str(xdg / "VibeLoader")
    assert os.path.isdir(out)

    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)
    out2 = tools.app_data_dir()
    assert out2 == os.path.join(str(tmp_path), ".local", "share", "VibeLoader")


def test_suggested_default_dirs_reads_spanish_xdg_user_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(settings.sys, "platform", "linux")
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)
    cfg = tmp_path / ".config"
    cfg.mkdir()
    videos = tmp_path / "Vídeos"
    music = tmp_path / "Música"
    videos.mkdir()
    music.mkdir()
    (cfg / "user-dirs.dirs").write_text(
        'XDG_VIDEOS_DIR="$HOME/Vídeos"\nXDG_MUSIC_DIR="$HOME/Música"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg))
    dirs = settings.suggested_default_dirs()
    assert dirs[PRESET_MAX] == os.path.join(str(videos), "VibeLoader", "HD")
    assert dirs[PRESET_MP3] == str(music)


def test_detect_cookie_browser_on_linux_mint(tmp_path, monkeypatch):
    monkeypatch.setattr(browsers.sys, "platform", "linux")
    cfg = tmp_path / ".config"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg))
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)

    # Sin navegadores detectados → en Linux Mint cae en Firefox (viene preinstalado).
    assert browsers.detect_cookie_browser() == "firefox"

    # Chromium instalado sin cookies de Firefox → Chromium.
    (cfg / "chromium").mkdir(parents=True)
    assert browsers.detect_cookie_browser() == "chromium"

    # Chrome tiene prioridad sobre Chromium.
    (cfg / "google-chrome").mkdir(parents=True)
    assert browsers.detect_cookie_browser() == "chrome"

    # Firefox Flatpak con cookies.sqlite gana prioridad sobre Chromium/Chrome.
    ff_flatpak = tmp_path / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox" / "abc.default"
    ff_flatpak.mkdir(parents=True)
    (ff_flatpak / "cookies.sqlite").write_bytes(b"")
    assert browsers.detect_cookie_browser() == "firefox"


def test_slim_dist_handles_linux_qt_files_and_keeps_dbus(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    try:
        from slim_dist import slim
    finally:
        sys.path.pop(0)
    qt = tmp_path / "_internal" / "PySide6" / "Qt"
    (qt / "lib").mkdir(parents=True)
    (qt / "plugins" / "imageformats").mkdir(parents=True)
    (qt / "lib" / "libQt6Qml.so.6").write_bytes(b"x" * 200)
    (qt / "lib" / "libQt6Widgets.so.6").write_bytes(b"x" * 50)
    (qt / "lib" / "libQt6DBus.so.6").write_bytes(b"x" * 40)
    (qt / "plugins" / "imageformats" / "libqpdf.so").write_bytes(b"x" * 30)

    assert slim(str(tmp_path)) == 230
    assert not (qt / "lib" / "libQt6Qml.so.6").exists()
    assert not (qt / "plugins" / "imageformats" / "libqpdf.so").exists()
    assert (qt / "lib" / "libQt6Widgets.so.6").exists()
    assert (qt / "lib" / "libQt6DBus.so.6").exists()


# ------------------------------------------------------------
# FFmpeg Linux (.tar.xz) y actualización solo por versiones estables
# ------------------------------------------------------------


def test_ffmpeg_stable_version_parsers():
    assert updater.ffmpeg_asset_stable_version("ffmpeg-n7.1-latest-linux64-gpl-7.1.tar.xz") == (7, 1)
    assert updater.ffmpeg_asset_stable_version("ffmpeg-n8.0-latest-win64-gpl-8.0.zip") == (8, 0)
    assert updater.ffmpeg_asset_stable_version("ffmpeg-master-latest-linux64-gpl.tar.xz") is None

    assert updater.parse_ffmpeg_version_output("ffmpeg version n7.1-12-gabc Copyright") == (7, 1)
    assert updater.parse_ffmpeg_version_output("ffmpeg version 8.0.1-0ubuntu1 Copyright") == (8, 0)
    assert updater.parse_ffmpeg_version_output("ffmpeg version N-118000-gdeadbeef Copyright") is None


def test_install_ffmpeg_linux_tar_xz_and_stable_auto_update(tmp_path, monkeypatch):
    payload_71 = _make_tar_bytes(
        {
            "ffmpeg-n7.1-latest-linux64-gpl-7.1/bin/ffmpeg": b"FFMPEG-71",
            "ffmpeg-n7.1-latest-linux64-gpl-7.1/bin/ffprobe": b"FFPROBE-71",
        },
        mode="w:xz",
    )
    sha_71 = hashlib.sha256(payload_71).hexdigest()
    asset_71 = {
        "name": "ffmpeg-n7.1-latest-linux64-gpl-7.1.tar.xz",
        "size": len(payload_71),
        "browser_download_url": "https://example.com/ffmpeg-7.1.tar.xz",
    }

    downloads = []

    def fake_urlopen(req, **_kw):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        downloads.append(url)
        return _FakeResp(payload_71 if "7.1" in url else payload_80)

    monkeypatch.setattr(updater.urllib.request, "urlopen", fake_urlopen)

    dest_bin = tmp_path / "ffmpeg" / "bin"
    installed = updater.install_ffmpeg(str(dest_bin), asset_info=(asset_71, sha_71))
    assert installed == asset_71["name"]
    assert (dest_bin / "ffmpeg").read_bytes() == b"FFMPEG-71"
    assert (dest_bin / "ffprobe").read_bytes() == b"FFPROBE-71"
    assert updater.read_ffmpeg_info(str(dest_bin))["stable_version"] == "7.1"

    # Misma versión estable (aunque sea otro build diario) → NO vuelve a descargar.
    downloads.clear()
    res_same = updater.check_and_update_ffmpeg_stable(
        str(dest_bin), asset_info=(asset_71, sha_71), logger=lambda _m: None
    )
    assert res_same is None and downloads == []

    # Build master (no estable) → NO descarga.
    asset_master = {
        "name": "ffmpeg-master-latest-linux64-gpl.tar.xz",
        "size": 10,
        "browser_download_url": "https://example.com/master.tar.xz",
    }
    res_master = updater.check_and_update_ffmpeg_stable(
        str(dest_bin), asset_info=(asset_master, sha_71), logger=lambda _m: None
    )
    assert res_master is None and downloads == []

    # Sale nueva versión estable 8.0 → SÍ descarga y actualiza.
    payload_80 = _make_tar_bytes(
        {
            "ffmpeg-n8.0-latest-linux64-gpl-8.0/bin/ffmpeg": b"FFMPEG-80",
            "ffmpeg-n8.0-latest-linux64-gpl-8.0/bin/ffprobe": b"FFPROBE-80",
        },
        mode="w:xz",
    )
    sha_80 = hashlib.sha256(payload_80).hexdigest()
    asset_80 = {
        "name": "ffmpeg-n8.0-latest-linux64-gpl-8.0.tar.xz",
        "size": len(payload_80),
        "browser_download_url": "https://example.com/ffmpeg-8.0.tar.xz",
    }
    res_new = updater.check_and_update_ffmpeg_stable(
        str(dest_bin), asset_info=(asset_80, sha_80), logger=lambda _m: None
    )
    assert res_new == "8.0"
    assert (dest_bin / "ffmpeg").read_bytes() == b"FFMPEG-80"
    assert updater.read_ffmpeg_info(str(dest_bin))["stable_version"] == "8.0"


# ------------------------------------------------------------
# Auto-actualizador de VibeLoader (GitHub Releases + SHA-256 + tar seguro)
# ------------------------------------------------------------


def test_parse_sha256sums_and_check_app_update(monkeypatch):
    digest = "a" * 64
    parsed = updater.parse_sha256sums(f"{digest}  VibeLoader-linux-x86_64.tar.gz\n{digest} *other.zip\n")
    assert parsed["VibeLoader-linux-x86_64.tar.gz"] == digest
    assert parsed["other.zip"] == digest

    release = {
        "tag_name": "v4.2.0",
        "html_url": "https://github.com/Cracksmity/vibeload/releases/tag/v4.2.0",
        "assets": [
            {
                "name": "VibeLoader-linux-x86_64.tar.gz",
                "size": 1234,
                "browser_download_url": "https://example.com/VibeLoader-linux-x86_64.tar.gz",
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://example.com/SHA256SUMS.txt",
            },
        ],
    }
    monkeypatch.setattr(
        updater.urllib.request,
        "urlopen",
        lambda *_a, **_kw: _FakeResp(f"{digest}  VibeLoader-linux-x86_64.tar.gz\n".encode("utf-8")),
    )

    assert updater.check_app_update("4.2.0", platform_name="linux", arch="x86_64", release_data=release) is None
    upd = updater.check_app_update("4.1.0", platform_name="linux", arch="x86_64", release_data=release)
    assert upd is not None
    assert upd["version"] == "4.2.0"
    assert upd["sha256"] == digest
    assert upd["asset"]["name"] == "VibeLoader-linux-x86_64.tar.gz"


def test_extract_tar_safely_blocks_traversal_and_escaping_symlinks(tmp_path):
    for entries in (
        {"../escape.txt": b"bad"},
        {"/abs/evil.txt": b"bad"},
        {"VibeLoader/link": ("symlink", "/etc/passwd")},
        {"VibeLoader/link": ("symlink", "../../../outside")},
    ):
        raw = _make_tar_bytes(entries)
        tar_path = tmp_path / "bad.tar.gz"
        tar_path.write_bytes(raw)
        dest = tmp_path / "out"
        dest.mkdir(exist_ok=True)
        with pytest.raises(RuntimeError):
            updater._extract_tar_safely(str(tar_path), str(dest))


def test_install_linux_app_update_verifies_sha_and_swaps_atomically(tmp_path, monkeypatch):
    install_dir = tmp_path / "app"
    install_dir.mkdir()
    (install_dir / "VibeLoader").write_bytes(b"OLD_BIN")

    new_tar = _make_tar_bytes(
        {
            "VibeLoader/VibeLoader": b"NEW_BIN",
            "VibeLoader/_internal/data.txt": b"ok",
        }
    )
    good_sha = hashlib.sha256(new_tar).hexdigest()
    asset = {
        "name": "VibeLoader-linux-x86_64.tar.gz",
        "size": len(new_tar),
        "browser_download_url": "https://example.com/VibeLoader-linux-x86_64.tar.gz",
    }

    monkeypatch.setattr(updater.urllib.request, "urlopen", lambda *_a, **_kw: _FakeResp(new_tar))

    # SHA incorrecto → falla sin tocar la instalación actual.
    with pytest.raises(RuntimeError, match="SHA-256"):
        updater.install_linux_app_update(
            {"version": "4.2.0", "asset": asset, "sha256": "0" * 64}, str(install_dir)
        )
    assert (install_dir / "VibeLoader").read_bytes() == b"OLD_BIN"

    # SHA válido → reemplaza atómicamente.
    ver = updater.install_linux_app_update(
        {"version": "4.2.0", "asset": asset, "sha256": good_sha}, str(install_dir)
    )
    assert ver == "4.2.0"
    assert (install_dir / "VibeLoader").read_bytes() == b"NEW_BIN"
    assert (install_dir / "_internal" / "data.txt").read_bytes() == b"ok"


# ------------------------------------------------------------
# Conversión de archivos locales (core + UI)
# ------------------------------------------------------------


def test_local_path_detection_and_safe_output_naming(tmp_path):
    src = tmp_path / "canto del coro.wav"
    src.write_bytes(b"audio")
    assert is_local_file(str(src)) is True
    assert extract_local_path(f'"{src}"') == os.path.normpath(str(src))
    assert is_local_file("https://youtu.be/abc") is False
    assert is_local_file(str(tmp_path / "no_existe.mp4")) is False

    # Nunca sobrescribe el archivo original aunque la salida sea la misma carpeta y misma extensión.
    same_ext = tmp_path / "video.mp4"
    same_ext.write_bytes(b"orig")
    out1 = pick_local_output_path(str(tmp_path), str(same_ext), ext=".mp4")
    assert os.path.basename(out1) == "video (convertido).mp4"
    open(out1, "wb").close()
    out2 = pick_local_output_path(str(tmp_path), str(same_ext), ext=".mp4")
    assert os.path.basename(out2) == "video (convertido 2).mp4"

    # Distinta extensión sin colisión usa el nombre limpio.
    out_mp3 = pick_local_output_path(str(tmp_path), str(src), ext=".mp3")
    assert os.path.basename(out_mp3) == "canto del coro.mp3"
    assert format_file_size(2 * 1024 * 1024) == "2,0 MB"


def test_build_mp3_cmd_and_local_media_summary(tmp_path, monkeypatch):
    cmd = build_mp3_cmd("in.m4a", "out.mp3", clip=(5.0, 20.0), bitrate="192k")
    assert "-vn" in cmd and "libmp3lame" in cmd and "-ss" in cmd and "-t" in cmd
    assert cmd[cmd.index("-t") + 1] == "15.000"

    sample = tmp_path / "himno.mkv"
    sample.write_bytes(b"0" * (1024 * 1024))
    monkeypatch.setattr(
        ffmpeg_core,
        "probe_media",
        lambda _p: MediaInfo(duration=125.0, has_video=True, width=1920, height=1080, has_audio=True),
    )
    summary = local_media_summary(str(sample))
    assert summary["is_local"] is True
    assert summary["title"] == "himno.mkv"
    assert "1920×1080" in summary["channel"] and "1,0 MB" in summary["channel"]
    assert summary["duration"] == 125.0


def test_job_runner_converts_local_video_and_audio_without_deleting_source(tmp_path, monkeypatch):
    out_dir = tmp_path / "salida"
    out_dir.mkdir()
    src_video = tmp_path / "charla.mkv"
    src_video.write_bytes(b"video-original")
    src_audio = tmp_path / "nota.ogg"
    src_audio.write_bytes(b"audio-original")

    monkeypatch.setattr(
        jobs,
        "probe_media",
        lambda p: MediaInfo(duration=60.0, has_video=p.endswith(".mkv"), has_audio=True),
    )
    monkeypatch.setattr(
        jobs,
        "convert",
        lambda _src, dst, _profile, **_kw: open(dst, "wb").write(b"mp4-out"),
    )
    monkeypatch.setattr(
        jobs,
        "convert_to_mp3",
        lambda _src, dst, **_kw: open(dst, "wb").write(b"mp3-out"),
    )

    # 1) Video local → MP4 compatible
    completed = []
    JobRunner(
        str(src_video), str(out_dir), PRESET_MAX, "", "",
        on_completed=lambda p, t: completed.append((p, t)),
    ).run()
    assert len(completed) == 1
    assert os.path.basename(completed[0][0]) == "charla.mp4"
    assert src_video.exists()  # jamás borra el original

    # 2) Audio local → MP3
    completed_mp3 = []
    JobRunner(
        str(src_audio), str(out_dir), PRESET_MP3, "", "",
        on_completed=lambda p, t: completed_mp3.append((p, t)),
    ).run()
    assert len(completed_mp3) == 1
    assert os.path.basename(completed_mp3[0][0]) == "nota.mp3"
    assert src_audio.exists()

    # 3) Audio local con preset de video → error amigable sin borrar nada
    errors = []
    JobRunner(
        str(src_audio), str(out_dir), PRESET_WHATSAPP, "", "",
        on_error=lambda m: errors.append(m),
    ).run()
    assert len(errors) == 1 and "solo audio" in errors[0].lower()
    assert src_audio.exists()


def test_views_accept_local_file_and_switch_labels(tmp_path):
    from PySide6.QtWidgets import QApplication

    QApplication.instance() or QApplication([])
    from vibeloader.ui.advanced_view import AdvancedView
    from vibeloader.ui.simple_view import SimpleView

    sample = tmp_path / "audio.ogg"
    sample.write_bytes(b"data")

    sv = SimpleView()
    started = []
    sv.request_start.connect(lambda u, p: started.append((u, p)))
    sv.set_url(str(sample))
    assert "Convertir a MP4" in sv.btn_video.accessibleName()
    assert "Pasar a MP3" in sv.btn_audio.accessibleName()

    # Si el archivo es solo audio, pulsar Video muestra aviso y no dispara trabajo.
    sv.on_metadata(
        {"url": os.path.normpath(str(sample)), "title": "audio.ogg", "channel": "Archivo de audio", "is_local": True, "has_video": False, "has_audio": True},
        sv._token,
    )
    sv._start(PRESET_MAX)
    assert started == [] and "solo audio" in sv.hint.text().lower()

    # Pulsar Solo audio sí dispara la conversión a MP3.
    sv._start(PRESET_MP3)
    assert len(started) == 1 and started[0][1] == PRESET_MP3
    sv.shutdown()
    sv.close()

    av = AdvancedView()
    av_started = []
    av.request_start.connect(lambda *a: av_started.append(a))
    av._set_folder(str(tmp_path), custom=True)
    av.set_url(str(sample))
    assert av.start_btn.text() == "Convertir"
    av._on_start()
    assert len(av_started) == 1 and av_started[0][0] == os.path.normpath(str(sample))
    av.close()


def test_app_cli_version_flag(capsys):
    from vibeloader.app import _handle_cli_flags

    assert _handle_cli_flags(["vibeloader", "--version"]) is True
    out = capsys.readouterr().out
    assert "VibeLoader" in out and "yt-dlp" in out
    assert _handle_cli_flags(["vibeloader"]) is False


def test_windows_app_self_update_checks_and_downloads_verified_setup(tmp_path, monkeypatch):
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(updater, "is_frozen", lambda: False)
    assert updater.app_can_self_update() is False
    monkeypatch.setattr(updater, "is_frozen", lambda: True)
    assert updater.app_can_self_update() is True

    setup_bytes = b"MZ-FAKE-INNO-INSTALLER"
    good_sha = hashlib.sha256(setup_bytes).hexdigest()
    other_sha = "b" * 64
    sums_txt = f"{other_sha}  VibeLoader-linux-x86_64.tar.gz\n{good_sha}  VibeLoader-Setup-4.3.0.exe\n"

    release = {
        "tag_name": "v4.3.0",
        "html_url": "https://github.com/Cracksmity/vibeload/releases/tag/v4.3.0",
        "assets": [
            {
                "name": "VibeLoader-linux-x86_64.tar.gz",
                "size": 100,
                "browser_download_url": "https://example.com/VibeLoader-linux-x86_64.tar.gz",
            },
            {
                "name": "VibeLoader-Setup-4.3.0.exe",
                "size": len(setup_bytes),
                "browser_download_url": "https://example.com/VibeLoader-Setup-4.3.0.exe",
            },
            {
                "name": "SHA256SUMS.txt",
                "browser_download_url": "https://example.com/SHA256SUMS.txt",
            },
        ],
    }

    monkeypatch.setattr(
        updater.urllib.request,
        "urlopen",
        lambda req, **_kw: _FakeResp(
            sums_txt.encode("utf-8")
            if "SHA256SUMS" in (req.full_url if hasattr(req, "full_url") else str(req))
            else setup_bytes
        ),
    )

    upd = updater.check_app_update("4.2.1", platform_name="win32", release_data=release)
    assert upd is not None
    assert upd["asset"]["name"] == "VibeLoader-Setup-4.3.0.exe"
    assert upd["sha256"] == good_sha

    updates_dir = tmp_path / "updates"
    updates_dir.mkdir()
    old_setup = updates_dir / "VibeLoader-Setup-4.1.0.exe"
    old_setup.write_bytes(b"old")

    # Rechaza SHA incorrecto sin dejar archivos .part.
    with pytest.raises(RuntimeError, match="SHA-256"):
        updater.download_windows_app_update(
            {**upd, "sha256": "0" * 64}, dest_dir=str(updates_dir)
        )
    assert not list(updates_dir.glob("*.part"))

    # Rechaza nombre de instalador sospechoso.
    with pytest.raises(RuntimeError, match="Nombre de instalador"):
        updater.download_windows_app_update(
            {**upd, "asset": {**upd["asset"], "name": "evil.bat"}}, dest_dir=str(updates_dir)
        )

    # Descarga verificada limpia el instalador anterior y guarda el nuevo.
    path = updater.download_windows_app_update(upd, dest_dir=str(updates_dir))
    assert os.path.basename(path) == "VibeLoader-Setup-4.3.0.exe"
    assert open(path, "rb").read() == setup_bytes
    assert not old_setup.exists()

    updater.cleanup_old_installers(str(updates_dir))
    assert not os.path.exists(path)

