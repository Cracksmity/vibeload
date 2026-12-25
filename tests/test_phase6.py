import os
import sys
import threading

import pytest
from PySide6.QtCore import QSettings

from vibeloader import jobs, ytdlp_core
from vibeloader.config import PRESET_WHATSAPP
from vibeloader.errors import UserCancelledError
from vibeloader.ffmpeg_core import FFMPEG_PROFILE_WHATSAPP, ConversionPlan, MediaInfo, build_convert_cmd
from vibeloader.history import add_history, clear_history, load_history
from vibeloader.jobs import SUBS_SRT, JobOptions, JobRunner
from vibeloader.ytdlp_core import DownloadResult, download_subtitles, pick_subtitle_codes


def test_pick_subtitle_codes_priorities():
    manual = {"es-419": [], "en": []}
    auto = {"es": [], "en-orig": [], "fr": []}
    assert pick_subtitle_codes(manual, auto, ["es", "en"]) == {"es": ("es-419", False), "en": ("en", False)}
    assert pick_subtitle_codes({}, {"en-orig": [], "en": []}, ["en"]) == {"en": ("en-orig", True)}
    assert pick_subtitle_codes({}, {"es": []}, ["es"]) == {"es": ("es", True)}  # traducción automática
    assert pick_subtitle_codes(None, None, ["es"]) == {}


def test_history_roundtrip(tmp_path):
    s = QSettings(str(tmp_path / "h.ini"), QSettings.Format.IniFormat)
    assert load_history(s) == []
    add_history(s, title="Uno", path="C:/a.mp4", preset="X", url="u1")
    add_history(s, title="Dos «ñ»", path="C:/b.mp4", preset="Y", url="u2")
    h = load_history(s)
    assert [e["title"] for e in h] == ["Dos «ñ»", "Uno"]
    clear_history(s)
    assert load_history(s) == []


def test_build_cmd_with_subtitles_and_clip():
    info = MediaInfo(duration=60, has_video=True, width=1280, height=720, fps=30, vcodec="h264",
                     has_audio=True, acodec="aac", asample_rate=44100, achannels=2)
    plan = ConversionPlan(video_copy=False, audio_copy=True, dims=None, fps_str=None)
    cmd = build_convert_cmd(
        "in.mp4", "out.mp4", FFMPEG_PROFILE_WHATSAPP, plan, info, encoder="libx264",
        clip=(10.0, 20.0), subtitles=[("a.es.srt", "es"), ("a.en.srt", "en")],
    )
    # -ss antes de cada entrada; -t después de todas (opción de salida)
    inputs = [i for i, x in enumerate(cmd) if x == "-i"]
    assert len(inputs) == 3 and all(cmd[i - 2] == "-ss" for i in inputs)
    assert cmd.index("-t") > inputs[-1]
    assert ["-map", "1:0", "-map", "2:0"] == cmd[cmd.index("1:0") - 1: cmd.index("2:0") + 1]
    assert "-sn" not in cmd and cmd[cmd.index("-c:s") + 1] == "mov_text"
    assert "language=spa" in cmd and "language=eng" in cmd


def test_download_subtitles_skips_when_existing_info_has_none(monkeypatch, tmp_path):
    called = False

    def boom(*_a, **_kw):
        nonlocal called
        called = True

    monkeypatch.setattr(ytdlp_core, "_with_ydl", boom)
    res = download_subtitles(
        "https://example.com/v", str(tmp_path), ["es"], logger=lambda _m: None,
        existing_info={"subtitles": {}, "automatic_captions": {}},
    )
    assert res == [] and not called


def test_download_subtitles_uses_requested_subtitles_filepath(monkeypatch, tmp_path):
    sub_file = tmp_path / "sanitized_id.vlsub.es.srt"
    sub_file.write_text("1\n00:00:01,000 --> 00:00:02,000\nHola\n", encoding="utf-8")

    class FakeYdl:
        def __init__(self):
            self.params = {}

        def extract_info(self, *_a, **_kw):
            return {"id": "raw:id/with spaces", "subtitles": {"es": [{}]}, "automatic_captions": {}}

        def process_ie_result(self, ie, download=True):
            return {"requested_subtitles": {"es": {"filepath": str(sub_file)}}}

    monkeypatch.setattr(ytdlp_core, "_with_ydl", lambda _opts, _log, work: work(FakeYdl()))
    res = download_subtitles("https://example.com/v", str(tmp_path), ["es"], logger=lambda _m: None)
    assert res == [(str(sub_file), "es")]


def test_job_runner_convert_sanitizes_id_uses_temp_and_trims_srt(monkeypatch, tmp_path):
    src = tmp_path / "raw.vlsrc.mp4"
    src.write_bytes(b"src")
    sub = tmp_path / "raw.vlsub.es.srt"
    sub.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nAntes\n\n"
        "2\n00:00:12,000 --> 00:00:15,000\nDentro\n",
        encoding="utf-8",
    )
    seen_dst = []
    completed = []

    monkeypatch.setattr(
        jobs, "download",
        lambda *_a, **_kw: DownloadResult(str(src), {"id": "../bad:id/9", "title": "T"}),
    )
    monkeypatch.setattr(jobs, "download_subtitles", lambda *_a, **_kw: [(str(sub), "es")])

    def fake_convert(_src, dst, _profile, **_kw):
        seen_dst.append(dst)
        with open(dst, "wb") as f:
            f.write(b"converted")

    monkeypatch.setattr(jobs, "convert", fake_convert)

    runner = JobRunner(
        "https://example.com/v",
        str(tmp_path),
        PRESET_WHATSAPP,
        "0:10",
        "0:20",
        JobOptions(subs_mode=SUBS_SRT, subs_langs=("es",)),
        on_completed=lambda path, title: completed.append((path, title)),
    )
    runner.run()

    assert len(seen_dst) == 1 and ".vlout.temp.mp4" in seen_dst[0]
    assert len(completed) == 1
    out_path = completed[0][0]
    assert os.path.dirname(os.path.abspath(out_path)) == os.path.abspath(str(tmp_path))
    assert os.path.basename(out_path) == "badid9.mp4"
    assert os.path.exists(out_path)
    sidecar = tmp_path / "badid9.es.srt"
    assert sidecar.exists()
    text = sidecar.read_text(encoding="utf-8")
    assert "00:00:02,000 --> 00:00:05,000\nDentro" in text
    assert "Antes" not in text


def test_ytdlp_popen_hook_tracks_and_cancels_subprocess():
    ytdlp_core._install_popen_cancel_hook()
    from yt_dlp.utils import Popen as YdlPopen

    # Si ya estaba cancelado antes de lanzar, falla al instante sin crear proceso.
    ev = threading.Event()
    ev.set()
    holder = {}
    with pytest.raises(UserCancelledError):
        with ytdlp_core._track_ytdlp_procs(ev, holder):
            YdlPopen([sys.executable, "-c", "pass"])

    # Si se cancela mientras corre el subproceso, proc_holder tiene el proceso y se termina.
    ev2 = threading.Event()
    holder2 = {}

    def killer():
        for _ in range(100):
            p = holder2.get("p")
            if p is not None:
                ev2.set()
                p.terminate()
                return
            threading.Event().wait(0.02)

    t = threading.Thread(target=killer, daemon=True)
    t.start()
    with pytest.raises(UserCancelledError):
        with ytdlp_core._track_ytdlp_procs(ev2, holder2):
            p = YdlPopen([sys.executable, "-c", "import time; time.sleep(10)"])
            rc = p.wait(timeout=5)
            if rc != 0:
                raise RuntimeError(f"exit {rc}")
    t.join(timeout=2)
    assert holder2.get("p") is None


def test_settings_roundtrip_and_migration_without_qt():
    from vibeloader.config import ALL_PRESETS, PRESET_CURSOS, PRESET_MAX, PRESET_MP3, PRESET_WHATSAPP, SETTINGS_KEYS
    from vibeloader.settings import load_default_dirs_from_settings, save_default_dirs_to_settings

    class FakeSettings:
        def __init__(self):
            self.data = {}

        def value(self, key, default=None, type=None):
            val = self.data.get(key, default)
            return type(val) if type is not None else val

        def setValue(self, key, val):
            self.data[key] = val

    s = FakeSettings()
    assert load_default_dirs_from_settings(s) is None

    # Simula configuración antigua (solo WhatsApp, Max y MP3): rellena los modos nuevos.
    save_default_dirs_to_settings(
        s, {PRESET_WHATSAPP: "D:/WA", PRESET_MAX: "D:/HD", PRESET_MP3: "D:/MP3"}
    )
    loaded = load_default_dirs_from_settings(s)
    assert loaded is not None
    assert loaded[PRESET_WHATSAPP] == "D:/WA"
    assert loaded[PRESET_MAX] == "D:/HD"
    assert loaded[PRESET_MP3] == "D:/MP3"
    assert all(loaded[p] for p in ALL_PRESETS)
    assert loaded[PRESET_CURSOS] and SETTINGS_KEYS[PRESET_CURSOS] not in s.data
