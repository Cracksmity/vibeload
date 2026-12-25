import os
import subprocess
import sys

import pytest

from vibeloader.config import ALL_PRESETS, PRESET_LABELS, SIMPLE_EXTRA_PRESETS, preset_label
from vibeloader.errors import (
    ACTION_COOKIES,
    ACTION_FFMPEG,
    ACTION_FOLDER,
    ACTION_RETRY,
    ACTION_UPDATE,
    ACTION_WAIT,
    explain,
)
from vibeloader.jobs import JobRunner, ProgressInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_core_does_not_import_qt():
    code = (
        "import sys, vibeloader.jobs, vibeloader.settings, vibeloader.history, "
        "vibeloader.updater, vibeloader.browsers, vibeloader.thumbnails; "
        "print('PySide6' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_runner_reports_errors_through_callbacks(tmp_path):
    events = []
    runner = JobRunner(
        "https://example.com/v",
        str(tmp_path),
        "preset inexistente",
        "",
        "",
        on_error=lambda m: events.append(("error", m)),
        on_finished=lambda: events.append(("finished",)),
        on_progress=lambda info: events.append(("progress", info.pct, info.phase)),
    )
    runner.run()
    assert events[0] == ("progress", 0, "preparando")
    assert events[-2][0] == "error" and "Preset no reconocido" in events[-2][1]
    assert events[-1] == ("finished",)


def test_progress_info_defaults():
    info = ProgressInfo(10, "Descargando 10%")
    assert info.speed is None and info.eta is None


@pytest.mark.parametrize(
    "raw, action",
    [
        ("ERROR: Sign in to confirm your age", ACTION_COOKIES),
        ("Sign in to confirm you're not a bot", ACTION_COOKIES),
        ("HTTP Error 403: Forbidden", ACTION_UPDATE),
        ("ERROR: Unable to extract uploader id", ACTION_UPDATE),
        ("HTTP Error 429: Too Many Requests", ACTION_WAIT),
        ("ffmpeg not found", ACTION_FFMPEG),
        ("No se encontró ffmpeg. Instálalo o deja que VibeLoader lo descargue.", ACTION_FFMPEG),
        ("ERROR: You have requested merging of multiple formats but ffmpeg is not installed.", ACTION_FFMPEG),
        ("Unknown encoder 'h264_nvenc'", ACTION_FFMPEG),
        ("[WinError 5] Acceso denegado", ACTION_FOLDER),
        ("FFmpeg falló: out.mp4: Permission denied", ACTION_FOLDER),
        ("[WinError 112] No hay suficiente espacio en el disco", ACTION_RETRY),
        ("ERROR: Failed to decrypt with DPAPI", ACTION_RETRY),
        ("ERROR: Could not copy Chrome cookie database", ACTION_RETRY),
        ("algo totalmente nuevo", ACTION_RETRY),
        ("ERROR: Private video", None),
        ("ERROR: [youtube] abc: This video is unavailable", None),
    ],
)
def test_errors_come_with_an_action(raw, action):
    text, got = explain(raw)
    assert got == action
    assert "yt-dlp" not in text and "modo avanzado" not in text.lower()


def test_every_preset_has_a_plain_label():
    for p in ALL_PRESETS:
        assert p in PRESET_LABELS
        assert not preset_label(p).startswith("Modo")
    assert set(SIMPLE_EXTRA_PRESETS) <= set(ALL_PRESETS)
    assert preset_label("desconocido") == "desconocido"


def test_brand_small_cuts_are_centered_and_pixel_aligned():
    from vibeloader.ui.brand import MASTER_GEOM, SMALL_CUTS, svg_path_d

    for size, g in SMALL_CUTS.items():
        assert g["x0"] + g["x1"] == size  # vértice centrado en la placa
        assert float(g["top"]).is_integer()
        for a, b in g.get("slits", ()):
            assert float(a).is_integer() and float(b).is_integer()
            assert g["x0"] < a < b < g["x1"]
    d = svg_path_d(MASTER_GEOM)
    assert d.startswith("M") and d.endswith("Z")


def test_simple_view_formats():
    from vibeloader.ui.simple_view import format_eta, short_folder

    assert format_eta(None) == ""
    assert format_eta(13) == "quedan 15 s"
    assert format_eta(2) == "quedan 5 s"
    assert format_eta(130) == "quedan 2 min"
    assert format_eta(70) == "queda 1 min"
    assert short_folder(r"C:\Users\Ana\Videos\VibeLoader\HD") == "VibeLoader › HD"


def test_advanced_view_formats():
    from vibeloader.ui.advanced_view import format_clock, format_speed

    assert format_speed(None) == ""
    assert format_speed(3_400_000) == "3,4 MB/s"
    assert format_clock(75) == "1:15"
    assert format_clock(3725) == "1:02:05"


def test_colorref_is_bgr():
    from vibeloader.ui.win_integration import _colorref

    assert _colorref("#0F0D16") == 0x160D0F


def test_slim_dist_removes_unused_qt(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    try:
        from slim_dist import slim
    finally:
        sys.path.pop(0)
    qt = tmp_path / "_internal" / "PySide6"
    (qt / "translations").mkdir(parents=True)
    (qt / "translations" / "qt_es.qm").write_bytes(b"x" * 10)
    (qt / "opengl32sw.dll").write_bytes(b"x" * 100)
    (qt / "Qt6Widgets.dll").write_bytes(b"x" * 5)
    assert slim(str(tmp_path)) == 110
    assert (qt / "Qt6Widgets.dll").exists()
    assert not (qt / "opengl32sw.dll").exists() and not (qt / "translations").exists()


def _ensure_qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def test_playlist_dialog_escapes_html_title():
    _ensure_qapp()
    from PySide6.QtWidgets import QLabel
    from vibeloader.ui.playlist_dialog import PlaylistDialog

    dlg = PlaylistDialog(
        None,
        'Rock & Roll <img src="x">',
        [{"title": "V1", "url": "https://youtu.be/abc", "duration": 60}],
        ALL_PRESETS,
        ALL_PRESETS[0],
    )
    head = dlg.findChildren(QLabel)[0]
    assert "&lt;img" in head.text() and "&amp;" in head.text()
    dlg.close()


def test_simple_view_escapes_folders_shows_subs_and_skips_hidden_autopaste():
    _ensure_qapp()
    from vibeloader.config import PRESET_MAX, PRESET_MP3
    from vibeloader.ui.simple_view import SimpleView

    sv = SimpleView()
    sv.set_subs_hint("CC Español (.srt)")
    sv.update_folder_hint({PRESET_MAX: r"C:\A&B\<HD>", PRESET_MP3: r"C:\Music"})
    assert "&lt;HD&gt;" in sv.idle_text.text()
    assert "CC Español (.srt)" in sv.idle_text.text()

    # Oculta (p. ej. usuario en Modo Avanzado): no debe auto-pegar del portapapeles.
    assert not sv.isVisible()
    sv.maybe_autopaste_clipboard()
    assert sv.url_edit.text() == ""

    sv.shutdown()
    assert sv._destroyed is True
    sv.close()


def test_advanced_view_queue_lista_log_cap_and_clip_validation():
    _ensure_qapp()
    from vibeloader.jobs import Job
    from vibeloader.ui.advanced_view import AdvancedView

    av = AdvancedView()
    assert av.log_box.document().maximumBlockCount() == 2000

    # Una fila en estado "lista" también habilita "Vaciar terminados".
    av.set_queue([Job(url="https://youtu.be/pl", preset=ALL_PRESETS[0], folder="C:/tmp", status="lista")])
    assert not av.clear_done_btn.isHidden()

    # Recorte mal escrito no dispara descarga y cambia al registro.
    started = []
    av.request_start.connect(lambda *a: started.append(a))
    av.set_url("https://youtu.be/abc")
    av._set_folder("C:/tmp", custom=True)
    av.start_edit.setText("1;30")
    av._on_start()
    assert started == []
    assert av.tabs.currentIndex() == 1
    av.close()


def test_reveal_file_in_explorer_handles_missing_and_dir(tmp_path):
    from vibeloader.ui.win_integration import reveal_file_in_explorer

    assert reveal_file_in_explorer(str(tmp_path / "no_existe.mp4")) is False
    assert reveal_file_in_explorer(str(tmp_path)) is False


def test_taskbar_progress_close_is_idempotent():
    from vibeloader.ui.win_integration import TaskbarProgress

    tb = TaskbarProgress()
    tb.close()
    tb.close()
    assert tb._ptr is None


def test_write_build_info_pe_version_info():
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    try:
        from write_build_info import pe_version_tuple, render_pe_version_info
    finally:
        sys.path.pop(0)

    assert pe_version_tuple("4.0") == (4, 0, 0, 0)
    assert pe_version_tuple("4.1.2") == (4, 1, 2, 0)
    txt = render_pe_version_info("4.0")
    compile(txt, "version_info.txt", "exec")
    assert "VibeLoader.exe" in txt and "(4, 0, 0, 0)" in txt
