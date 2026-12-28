"""Núcleo de un trabajo de descarga, sin dependencias de Qt.

JobRunner corre en cualquier hilo y avisa por callbacks; la interfaz (Qt hoy)
se conecta con un adaptador fino (vibeloader/ui/qt_bridge.py).
"""
import itertools
import os
import threading
from dataclasses import dataclass, field

from .config import (
    DEFAULT_TARGET_SIZE_MB,
    PRESET_CAR,
    PRESET_CURSOS,
    PRESET_DIRECTO,
    PRESET_MAX,
    PRESET_MP3,
    PRESET_TAMANO,
    PRESET_WHATSAPP,
)
from .errors import FfmpegError, PlaylistNotSupportedError, UserCancelledError
from .ffmpeg_core import (
    FFMPEG_PROFILE_CAR,
    FFMPEG_PROFILE_CURSOS,
    FFMPEG_PROFILE_DIRECTO,
    FFMPEG_PROFILE_MAX,
    FFMPEG_PROFILE_TARGET,
    FFMPEG_PROFILE_WHATSAPP,
    can_embed_subtitles,
    convert,
    convert_to_mp3,
    embed_subtitles,
    probe_media,
)
from .logs import log_exception
from .urls import extract_local_path
from .utils import (
    FolderSnapshot,
    pick_auto_output_path,
    pick_id_output_path,
    pick_local_output_path,
    remove_files,
    trim_srt_file,
)
from .ytdlp_core import (
    SPEC_CONVERT_SOURCE,
    SPEC_CONVERT_SOURCE_1080,
    SPEC_DIRECTO,
    SPEC_MAX,
    SPEC_MP3,
    clip_seconds,
    download,
    download_subtitles,
    validate_clip_against_duration,
)

# Perfiles para convertir archivos locales que ya están en la PC.
LOCAL_VIDEO_PROFILES = {
    PRESET_MAX: (FFMPEG_PROFILE_MAX, "✨ Listo. Video convertido a MP4 compatible."),
    PRESET_DIRECTO: (FFMPEG_PROFILE_DIRECTO, "✨ Listo. Video convertido a 720p compatible."),
    PRESET_WHATSAPP: (FFMPEG_PROFILE_WHATSAPP, "✨ Listo. Compatible con WhatsApp."),
    PRESET_CAR: (FFMPEG_PROFILE_CAR, "✨ Listo. Compatible con autoestéreos."),
    PRESET_CURSOS: (FFMPEG_PROFILE_CURSOS, "✨ Listo. Video comprimido en H.265."),
    PRESET_TAMANO: (FFMPEG_PROFILE_TARGET, "✨ Listo. Video comprimido al tamaño pedido."),
}

# Presets que bajan una fuente y la procesan con ffmpeg:
# (perfil, fuente, nombre de salida, mensaje final)
CONVERT_PRESETS = {
    PRESET_WHATSAPP: (FFMPEG_PROFILE_WHATSAPP, SPEC_CONVERT_SOURCE, "id", "✨ Listo. Compatible con WhatsApp."),
    PRESET_CAR: (FFMPEG_PROFILE_CAR, SPEC_CONVERT_SOURCE, "title", "✨ Listo. Compatible con autoestéreos."),
    PRESET_CURSOS: (FFMPEG_PROFILE_CURSOS, SPEC_CONVERT_SOURCE, "title", "✨ Listo. Curso comprimido en H.265."),
    PRESET_TAMANO: (FFMPEG_PROFILE_TARGET, SPEC_CONVERT_SOURCE_1080, "title", "✨ Listo. Video comprimido al tamaño pedido."),
}

# Presets que yt-dlp entrega ya terminados.
DIRECT_PRESETS = {
    PRESET_MAX: (SPEC_MAX, "✨ Listo. Video descargado (hasta 1080p, MP4 compatible)."),
    PRESET_DIRECTO: (SPEC_DIRECTO, "✨ Listo. Video 720p descargado sin recodificar."),
    PRESET_MP3: (SPEC_MP3, "✨ Listo. Audio MP3 listo."),
}

SUBS_NONE = "none"
SUBS_SRT = "srt"
SUBS_EMBED = "embed"


@dataclass(frozen=True)
class JobOptions:
    encoder_mode: str = "auto"
    target_mb: float = DEFAULT_TARGET_SIZE_MB
    cookies_browser: str | None = None
    subs_mode: str = SUBS_NONE
    subs_langs: tuple = ("es",)


_job_ids = itertools.count(1)


@dataclass
class Job:
    """Un elemento de la cola."""

    url: str
    preset: str
    folder: str
    start: str = ""
    end: str = ""
    options: JobOptions = field(default_factory=JobOptions)
    id: int = field(default_factory=lambda: next(_job_ids))
    status: str = "en cola"  # en cola | descargando | listo | error | cancelado | lista
    title: str = ""
    result_path: str = ""
    error: str = ""
    progress: "ProgressInfo | None" = None
    from_simple: bool = False  # la carpeta sale de las predeterminadas de cada modo


# Fases del trabajo, para mostrar el progreso sin jerga.
PHASE_PREPARING = "preparando"
PHASE_DOWNLOADING = "descargando"
PHASE_CONVERTING = "convirtiendo"
PHASE_DONE = "listo"


@dataclass(frozen=True)
class ProgressInfo:
    pct: int
    text: str  # detalle técnico (modo avanzado y registro)
    phase: str = PHASE_PREPARING
    speed: float | None = None  # bytes/s (solo al descargar)
    eta: float | None = None  # segundos (solo al descargar)


def _noop(*_a, **_k):
    pass


class JobRunner:
    """Ejecuta un trabajo y avisa por callbacks (llamados desde el hilo que corre run())."""

    def __init__(
        self,
        url,
        carpeta_salida,
        preset,
        start_time,
        end_time,
        options: JobOptions | None = None,
        *,
        on_log=_noop,
        on_progress=_noop,
        on_completed=_noop,
        on_error=_noop,
        on_playlist=_noop,
        on_finished=_noop,
    ):
        self.url = url
        self.carpeta_salida = carpeta_salida
        self.preset = preset
        self.start_time = start_time
        self.end_time = end_time
        self.options = options or JobOptions()
        self.on_log = on_log
        self.on_progress = on_progress  # (ProgressInfo)
        self.on_completed = on_completed  # (ruta, título)
        self.on_error = on_error  # (mensaje)
        self.on_playlist = on_playlist  # (url)
        self.on_finished = on_finished  # ()
        self._phase = PHASE_PREPARING
        self._cancel_event = threading.Event()
        self._proc_holder = {}
        self._partial_outputs = []

    def request_cancel(self):
        self._cancel_event.set()
        proc = self._proc_holder.get("p")
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def _logger(self, msg):
        self.on_log(msg)

    def _emit_progress(self, p, msg, speed=None, eta=None, phase=None):
        pct = max(0, min(100, int(p)))
        self.on_progress(ProgressInfo(pct, msg, phase or self._phase, speed, eta))

    def _set_phase(self, phase):
        self._phase = phase

    def _check_cancel(self):
        if self._cancel_event.is_set():
            raise UserCancelledError("Cancelado por el usuario")

    def _download(self, spec, cut_with_ytdlp, pct_hi):
        self._set_phase(PHASE_DOWNLOADING)
        return download(
            self.url,
            self.carpeta_salida,
            spec,
            start_time=self.start_time,
            end_time=self.end_time,
            cut_with_ytdlp=cut_with_ytdlp,
            logger=self._logger,
            cancel_event=self._cancel_event,
            proc_holder=self._proc_holder,
            emit_progress=self._emit_progress,
            pct_lo=0,
            pct_hi=pct_hi,
            cookies_browser=self.options.cookies_browser,
        )

    def _fetch_subtitles(self, pct, existing_info=None):
        if self.options.subs_mode == SUBS_NONE or self.preset == PRESET_MP3:
            return []
        self._check_cancel()
        self._emit_progress(pct, "Bajando subtítulos…")
        subs = download_subtitles(
            self.url,
            self.carpeta_salida,
            list(self.options.subs_langs),
            logger=self._logger,
            cookies_browser=self.options.cookies_browser,
            existing_info=existing_info,
            cancel_event=self._cancel_event,
            proc_holder=self._proc_holder,
        )
        self._check_cancel()
        return subs

    def _place_srt_files(self, subs, video_path, clip=None):
        """Deja los .srt al lado del video: 'Video.es.srt', 'Video.en.srt'."""
        base = os.path.splitext(video_path)[0]
        for path, lang in subs:
            dst = f"{base}.{lang}.srt"
            try:
                if clip:
                    s, e = clip
                    count = trim_srt_file(path, dst, start=s or 0.0, end=e)
                    remove_files([path], self._logger)
                    if count > 0:
                        self._logger(f"💬 Subtítulos guardados: {os.path.basename(dst)}")
                    else:
                        self._logger(f"ℹ️ No hay subtítulos ({lang}) en el fragmento recortado.")
                else:
                    os.replace(path, dst)
                    self._logger(f"💬 Subtítulos guardados: {os.path.basename(dst)}")
            except OSError as e:
                self._logger(f"⚠️ No se pudo guardar {dst}: {e}")

    def _run_convert(self):
        profile, spec, naming, done_msg = CONVERT_PRESETS[self.preset]
        clip = clip_seconds(self.start_time, self.end_time)
        # El recorte lo hace ffmpeg en la misma pasada (una sola codificación).
        res = self._download(spec, cut_with_ytdlp=False, pct_hi=58)
        info = res.info
        subs = self._fetch_subtitles(59, existing_info=info)
        vid = str(info.get("id") or "video").strip()
        if naming == "id":
            output_file = pick_id_output_path(self.carpeta_salida, vid, res.path)
        else:
            title = (info.get("title") or "video").strip()
            output_file = pick_auto_output_path(self.carpeta_salida, title, vid, res.path)
        # Escribir primero a un temporal (.temp.) para no corromper un archivo previo si falla/cancela.
        tmp_output = os.path.splitext(output_file)[0] + ".vlout.temp.mp4"
        self._partial_outputs.append(tmp_output)
        embed = bool(subs) and self.options.subs_mode == SUBS_EMBED
        self._set_phase(PHASE_CONVERTING)
        convert(
            res.path,
            tmp_output,
            profile,
            clip=clip,
            encoder_mode=self.options.encoder_mode,
            target_mb=self.options.target_mb if self.preset == PRESET_TAMANO else None,
            subtitles=subs if embed else (),
            logger=self._logger,
            emit_progress=self._emit_progress,
            cancel_event=self._cancel_event,
            proc_holder=self._proc_holder,
            pct_lo=61,
            pct_hi=99,
        )
        os.replace(tmp_output, output_file)
        self._logger(f"💾 Guardado: {output_file}")
        if embed:
            self._logger(f"💬 Subtítulos incrustados: {', '.join(lang for _p, lang in subs)}")
        elif subs:
            self._place_srt_files(subs, output_file, clip=clip)
        remove_files([res.path], self._logger)
        self._logger(done_msg)
        return output_file, info.get("title") or ""

    def _run_direct(self):
        spec, done_msg = DIRECT_PRESETS[self.preset]
        clip = clip_seconds(self.start_time, self.end_time)
        res = self._download(spec, cut_with_ytdlp=True, pct_hi=92)
        subs = self._fetch_subtitles(93, existing_info=res.info)
        if subs:
            if self.options.subs_mode == SUBS_EMBED and can_embed_subtitles(res.path):
                self._set_phase(PHASE_CONVERTING)
                self._emit_progress(96, "Incrustando subtítulos…")
                embed_subtitles(
                    res.path,
                    subs,
                    clip=clip,
                    logger=self._logger,
                    cancel_event=self._cancel_event,
                    proc_holder=self._proc_holder,
                )
            else:
                self._place_srt_files(subs, res.path, clip=clip)
        self._logger(done_msg)
        return res.path, res.info.get("title") or ""

    def _run_local(self, src_path: str):
        info = probe_media(src_path)
        validate_clip_against_duration(self.start_time, self.end_time, info.duration)
        clip = clip_seconds(self.start_time, self.end_time)
        title = os.path.splitext(os.path.basename(src_path))[0]

        if self.preset == PRESET_MP3:
            output_file = pick_local_output_path(self.carpeta_salida, src_path, ext=".mp3")
            tmp_output = os.path.splitext(output_file)[0] + ".vlout.temp.mp3"
            self._partial_outputs.append(tmp_output)
            self._set_phase(PHASE_CONVERTING)
            convert_to_mp3(
                src_path,
                tmp_output,
                clip=clip,
                logger=self._logger,
                emit_progress=self._emit_progress,
                cancel_event=self._cancel_event,
                proc_holder=self._proc_holder,
                pct_lo=0,
                pct_hi=99,
            )
            os.replace(tmp_output, output_file)
            self._logger(f"💾 Guardado: {output_file}")
            self._logger("✨ Listo. Audio convertido a MP3.")
            return output_file, title

        if self.preset not in LOCAL_VIDEO_PROFILES:
            raise ValueError(f"Preset no reconocido: {self.preset}")
        if not info.has_video:
            raise FfmpegError("Este archivo es solo audio; elige «Solo audio (MP3)» para convertirlo.")

        profile, done_msg = LOCAL_VIDEO_PROFILES[self.preset]
        output_file = pick_local_output_path(self.carpeta_salida, src_path, ext=".mp4")
        tmp_output = os.path.splitext(output_file)[0] + ".vlout.temp.mp4"
        self._partial_outputs.append(tmp_output)
        self._set_phase(PHASE_CONVERTING)
        convert(
            src_path,
            tmp_output,
            profile,
            clip=clip,
            encoder_mode=self.options.encoder_mode,
            target_mb=self.options.target_mb if self.preset == PRESET_TAMANO else None,
            logger=self._logger,
            emit_progress=self._emit_progress,
            cancel_event=self._cancel_event,
            proc_holder=self._proc_holder,
            pct_lo=0,
            pct_hi=99,
        )
        os.replace(tmp_output, output_file)
        self._logger(f"💾 Guardado: {output_file}")
        self._logger(done_msg)
        return output_file, title

    def run(self):
        snapshot = None
        try:
            local_src = extract_local_path(self.url)
            self._logger(("📂 Archivo: " if local_src else "🌐 URL: ") + (local_src or self.url))
            self._logger("📁 Carpeta: " + self.carpeta_salida)
            self._logger(f"🎚 Modo: {self.preset}")
            self._emit_progress(0, "Iniciando…")
            os.makedirs(self.carpeta_salida, exist_ok=True)
            snapshot = FolderSnapshot(self.carpeta_salida)

            if local_src:
                result_path, title = self._run_local(local_src)
            elif self.preset in CONVERT_PRESETS:
                result_path, title = self._run_convert()
            elif self.preset in DIRECT_PRESETS:
                result_path, title = self._run_direct()
            else:
                raise ValueError(f"Preset no reconocido: {self.preset}")

            remove_files(snapshot.leftovers_after_success(result_path), self._logger)
            self._set_phase(PHASE_DONE)
            self._emit_progress(100, "Listo")
            self.on_completed(result_path, title)

        except UserCancelledError as e:
            self._logger("⏹️ " + str(e))
            self._cleanup_failure(snapshot)
        except PlaylistNotSupportedError as e:
            self._logger("📃 " + str(e))
            self.on_playlist(self.url)
        except Exception as e:
            log_exception(f"Error en el trabajo ({self.preset}) {self.url}")
            self._cleanup_failure(snapshot)
            self.on_error(str(e))
        finally:
            self.on_finished()

    def _cleanup_failure(self, snapshot):
        if snapshot is None:
            return
        remove_files(snapshot.leftovers_after_failure(self._partial_outputs), self._logger)
