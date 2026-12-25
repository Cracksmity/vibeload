import pytest

from vibeloader import ffmpeg_core
from vibeloader.errors import FfmpegError, TargetSizeTooSmallError
from vibeloader.ffmpeg_core import (
    FFMPEG_PROFILE_CAR,
    FFMPEG_PROFILE_CURSOS,
    FFMPEG_PROFILE_TARGET,
    FFMPEG_PROFILE_WHATSAPP,
    ConversionPlan,
    MediaInfo,
    build_convert_cmd,
    build_embed_subtitles_cmd,
    convert,
    embed_subtitles,
    fit_dimensions,
    parse_ffprobe_json,
    plan_conversion,
    reset_hw_cache,
    target_bitrates,
    video_encoder_args,
)


@pytest.mark.parametrize(
    "w, h, expected",
    [
        (1920, 1080, (1280, 720)),  # horizontal
        (1080, 1920, (720, 1280)),  # vertical (antes quedaba 405×720)
        (1080, 1080, (720, 720)),  # cuadrado: respeta el tope de píxeles de L3.1
        (1440, 1080, (960, 720)),  # 4:3
        (640, 360, (640, 360)),  # más chico: no se agranda
        (853, 480, (852, 480)),  # impar → par
        (0, 0, None),
    ],
)
def test_fit_dimensions(w, h, expected):
    assert fit_dimensions(w, h, 1280, 720) == expected


def _yt720(**kw):
    base = dict(
        duration=60.0, has_video=True, width=1280, height=720, fps=30.0, fps_str="30/1",
        vcodec="h264", vprofile="Main", vlevel=31, pix_fmt="yuv420p",
        has_audio=True, acodec="aac", aprofile="LC", achannels=2, asample_rate=44100,
    )
    base.update(kw)
    return MediaInfo(**base)


def test_whatsapp_copies_compatible_youtube_720p():
    plan = plan_conversion(FFMPEG_PROFILE_WHATSAPP, _yt720())
    assert plan.video_copy and plan.audio_copy and plan.dims is None and plan.fps_str is None


def test_car_reencodes_main_profile_but_copies_nothing_wrong():
    plan = plan_conversion(FFMPEG_PROFILE_CAR, _yt720())
    assert not plan.video_copy  # Baseline obligatorio
    assert plan.audio_copy  # AAC LC 44.1 kHz ya es lo que pide el perfil


def test_car_resamples_48k_audio():
    assert not plan_conversion(FFMPEG_PROFILE_CAR, _yt720(asample_rate=48000)).audio_copy


def test_fps_only_capped_when_above():
    assert plan_conversion(FFMPEG_PROFILE_WHATSAPP, _yt720(fps=24.0, fps_str="24/1")).fps_str is None
    plan = plan_conversion(FFMPEG_PROFILE_WHATSAPP, _yt720(fps=60.0, fps_str="60/1"))
    assert plan.fps_str == "30" and not plan.video_copy


def test_clip_forces_video_reencode():
    assert not plan_conversion(FFMPEG_PROFILE_WHATSAPP, _yt720(), clip=(5, 10)).video_copy


def test_hevc_profile_never_copies_h264():
    assert not plan_conversion(FFMPEG_PROFILE_CURSOS, _yt720()).video_copy


def test_target_bitrates():
    v, a, box = target_bitrates(25, 120)  # 25 MB en 2 min
    assert a == 128 and 1500 < v < 1700 and box == (1280, 720)
    v, a, box = target_bitrates(16, 600)  # 16 MB en 10 min
    assert a == 64 and box == (640, 360)
    with pytest.raises(TargetSizeTooSmallError):
        target_bitrates(5, 3600)


def test_encoder_args():
    a = video_encoder_args("libx264", FFMPEG_PROFILE_CAR)
    assert a[a.index("-profile:v") + 1] == "baseline" and "-crf" in a
    a = video_encoder_args("h264_amf", FFMPEG_PROFILE_CAR)
    assert a[a.index("-profile:v") + 1] == "constrained_baseline" and a[a.index("-bf") + 1] == "0"
    assert a[a.index("-pix_fmt") + 1] == "nv12"
    a = video_encoder_args("libx265", FFMPEG_PROFILE_CURSOS)
    assert "hvc1" in a and "-crf" in a
    a = video_encoder_args("libx264", FFMPEG_PROFILE_WHATSAPP, bitrate_k=900)
    assert "-b:v" in a and "-crf" not in a


def test_build_cmd_clip_and_copy():
    info = _yt720()
    plan = ConversionPlan(video_copy=False, audio_copy=True, dims=(720, 1280), fps_str="30")
    cmd = build_convert_cmd("in.mp4", "out.mp4", FFMPEG_PROFILE_WHATSAPP, plan, info, encoder="libx264", clip=(10.0, 25.0))
    assert cmd[cmd.index("-ss") + 1] == "10.000" and cmd.index("-ss") < cmd.index("-i")
    assert cmd[cmd.index("-t") + 1] == "15.000"
    assert "scale=720:1280,fps=30,setsar=1" in cmd
    assert cmd[cmd.index("-c:a") + 1] == "copy"
    assert cmd[-1] == "out.mp4" and "+faststart" in cmd


def test_build_cmd_pass1_has_no_output_file():
    plan = ConversionPlan(False, False, None, None)
    cmd = build_convert_cmd("in.mp4", "out.mp4", FFMPEG_PROFILE_WHATSAPP, plan, _yt720(), encoder="libx264", bitrate_k=800, pass_no=1, passlog="x")
    assert cmd[-3:] == ["-f", "null", "-"] and "out.mp4" not in cmd


def test_parse_ffprobe_json_skips_cover_art():
    data = {
        "format": {"duration": "12.5"},
        "streams": [
            {"codec_type": "video", "codec_name": "mjpeg", "disposition": {"attached_pic": 1}},
            {"codec_type": "audio", "codec_name": "mp3", "channels": 2, "sample_rate": "44100"},
        ],
    }
    info = parse_ffprobe_json(data)
    assert info.duration == 12.5 and not info.has_video and info.acodec == "mp3"


def test_hw_encoder_args_include_levels():
    car_amf = video_encoder_args("h264_amf", FFMPEG_PROFILE_CAR)
    assert car_amf[car_amf.index("-level") + 1] == "3.1"
    assert "-qp_b" not in car_amf

    wa_amf = video_encoder_args("h264_amf", FFMPEG_PROFILE_WHATSAPP)
    assert wa_amf[wa_amf.index("-level") + 1] == "4.0"
    assert "-qp_b" in wa_amf

    car_qsv = video_encoder_args("h264_qsv", FFMPEG_PROFILE_CAR)
    assert car_qsv[car_qsv.index("-level") + 1] == "3.1"

    hevc_amf = video_encoder_args("hevc_amf", FFMPEG_PROFILE_CURSOS)
    assert hevc_amf[hevc_amf.index("-level") + 1] == "4.1"
    assert "hvc1" in hevc_amf


def test_target_profile_allows_1080p_copy():
    info = _yt720(width=1920, height=1080, vlevel=40)
    plan = plan_conversion(FFMPEG_PROFILE_TARGET, info)
    assert plan.video_copy and plan.audio_copy and plan.dims is None


def test_hw_fallback_cache_invalidation(monkeypatch, tmp_path):
    src = tmp_path / "in.mp4"
    dst = tmp_path / "out.mp4"
    src.write_bytes(b"0")
    info = _yt720(vcodec="vp9")
    monkeypatch.setattr(ffmpeg_core, "probe_media", lambda _p: info)

    # 1. Error no relacionado al encoder (disco lleno): no reintenta ni marca HW roto.
    reset_hw_cache()
    ffmpeg_core._hw_cache["h264"] = "h264_amf"
    calls = []

    def fail_disk(cmd, *_a, **_kw):
        calls.append(cmd)
        raise FfmpegError("FFmpeg falló: No space left on device")

    monkeypatch.setattr(ffmpeg_core, "run_ffmpeg_cmd", fail_disk)
    with pytest.raises(FfmpegError):
        convert(str(src), str(dst), FFMPEG_PROFILE_WHATSAPP, logger=lambda _m: None)
    assert len(calls) == 1
    assert ffmpeg_core._hw_cache["h264"] == "h264_amf"

    # 2. Falla HW y también falla CPU (fuente corrupta): no envenena la caché de HW.
    calls.clear()

    def fail_both(cmd, *_a, **_kw):
        calls.append(cmd)
        raise FfmpegError("FFmpeg falló: Invalid data found")

    monkeypatch.setattr(ffmpeg_core, "run_ffmpeg_cmd", fail_both)
    with pytest.raises(FfmpegError):
        convert(str(src), str(dst), FFMPEG_PROFILE_WHATSAPP, logger=lambda _m: None)
    assert len(calls) == 2
    assert ffmpeg_core._hw_cache["h264"] == "h264_amf"

    # 3. Falla HW pero CPU sí funciona: marca HW roto; reset_hw_cache lo limpia.
    calls.clear()

    def fail_hw_only(cmd, *_a, **_kw):
        calls.append(cmd)
        if "h264_amf" in cmd:
            raise FfmpegError("FFmpeg falló: AMF init error")

    monkeypatch.setattr(ffmpeg_core, "run_ffmpeg_cmd", fail_hw_only)
    convert(str(src), str(dst), FFMPEG_PROFILE_WHATSAPP, logger=lambda _m: None)
    assert len(calls) == 2
    assert ffmpeg_core._hw_cache["h264"] is None
    reset_hw_cache()
    assert "h264" not in ffmpeg_core._hw_cache


def test_build_embed_subtitles_cmd_with_clip():
    cmd = build_embed_subtitles_cmd("v.mp4", [("s.es.srt", "es")], "out.mp4", clip=(10.0, 25.0))
    assert cmd[cmd.index("-ss") + 1] == "10.000"
    assert cmd[cmd.index("-t") + 1] == "15.000"


def test_embed_subtitles_trims_and_skips_empty_clip(monkeypatch, tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video")
    srt = tmp_path / "v.vlsub.es.srt"
    srt.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nAntes\n\n"
        "2\n00:00:12,000 --> 00:00:15,000\nDentro\n\n"
        "3\n00:50:00,000 --> 00:51:00,000\nDespues\n",
        encoding="utf-8",
    )
    captured = []

    def fake_run(cmd, *_a, **_kw):
        sub_inputs = [cmd[i + 1] for i, tok in enumerate(cmd) if tok == "-i"][1:]
        captured.append((cmd, [open(p, encoding="utf-8").read() for p in sub_inputs]))
        with open(cmd[-1], "wb") as f:
            f.write(b"muxed")

    monkeypatch.setattr(ffmpeg_core, "run_ffmpeg_cmd", fake_run)
    embed_subtitles(str(video), [(str(srt), "es")], clip=(10.0, 20.0), logger=lambda _m: None)
    assert len(captured) == 1
    cmd, texts = captured[0]
    assert "-ss" not in cmd and "-t" not in cmd
    assert "00:00:02,000 --> 00:00:05,000\nDentro" in texts[0]
    assert "Despues" not in texts[0]

    # Rango sin subtítulos: no ejecuta ffmpeg.
    captured.clear()
    embed_subtitles(str(video), [(str(srt), "es")], clip=(30.0, 40.0), logger=lambda _m: None)
    assert captured == []


def test_build_cmd_audio_only_uses_vn_without_vf():
    info = MediaInfo(duration=30.0, has_video=False, has_audio=True, acodec="opus", achannels=2, asample_rate=48000)
    plan = plan_conversion(FFMPEG_PROFILE_WHATSAPP, info)
    cmd = build_convert_cmd("in.webm", "out.mp4", FFMPEG_PROFILE_WHATSAPP, plan, info, encoder="libx264")
    assert "-vn" in cmd and "-vf" not in cmd and "-c:v" not in cmd


def test_probe_media_handles_timeout(monkeypatch):
    import subprocess

    def boom(*_a, **_kw):
        raise subprocess.TimeoutExpired("ffprobe", 30)

    monkeypatch.setattr(subprocess, "run", boom)
    info = ffmpeg_core.probe_media("hang.mp4")
    assert not info.has_video and not info.has_audio and info.duration is None
