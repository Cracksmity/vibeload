"""Helpers puros: tiempos, nombres de archivo, herramientas externas."""
import math
import os
import re

_INTERMEDIATE_RE = re.compile(
    r"(\.vlsrc\.|\.vlsub\.|\.temp\.|\.part$|\.part-frag|\.ytdl$|\.f[\w-]+\.(mp4|webm|m4a|mkv|mp3|opus|ogg|aac|flac|wav)$)",
    re.IGNORECASE,
)
_THUMB_EXTS = (".webp", ".jpg", ".jpeg", ".png")


class FolderSnapshot:
    """Recuerda qué había en una carpeta para borrar SOLO lo que creó el trabajo.

    Nunca se borra un archivo que ya existía antes de empezar (p. ej. un .flac
    del usuario con el mismo nombre que la canción descargada).
    """

    def __init__(self, folder: str):
        self.folder = folder
        self.before = self._names()

    def _names(self) -> set:
        try:
            return set(os.listdir(self.folder))
        except OSError:
            return set()

    def new_files(self) -> list:
        out = []
        for name in sorted(self._names() - self.before):
            p = os.path.join(self.folder, name)
            if os.path.isfile(p):
                out.append(p)
        return out

    def leftovers_after_success(self, result_path: str | None) -> list:
        """Intermedios y portadas sueltas creados por el trabajo (no el resultado)."""
        res = os.path.normcase(os.path.abspath(result_path)) if result_path else None
        res_base = os.path.splitext(res)[0] if res else None
        out = []
        for p in self.new_files():
            ap = os.path.normcase(os.path.abspath(p))
            if ap == res:
                continue
            base, ext = os.path.splitext(ap)
            if _INTERMEDIATE_RE.search(os.path.basename(p)) or (
                res_base and base == res_base and ext.lower() in _THUMB_EXTS
            ):
                out.append(p)
        return out

    def leftovers_after_failure(self, partial_outputs=()) -> list:
        """Intermedios creados por el trabajo + salidas a medias que antes no existían."""
        partial = {os.path.normcase(os.path.abspath(p)) for p in partial_outputs if p}
        out = []
        for p in self.new_files():
            ap = os.path.normcase(os.path.abspath(p))
            if ap in partial or _INTERMEDIATE_RE.search(os.path.basename(p)):
                out.append(p)
        return out


def remove_files(paths, logger):
    for p in paths:
        try:
            if os.path.exists(p):
                os.remove(p)
                logger(f"🧹 Borrado archivo temporal: {os.path.basename(p)}")
        except OSError as e:
            logger(f"⚠️ No se pudo borrar {p}: {e}")


def parse_time(t_str):
    """Convierte 'MM:SS', 'HH:MM:SS', segundos solos, '90s', '1m30s', '2m' a segundos."""
    if not t_str or not str(t_str).strip():
        return None
    s = str(t_str).strip().lower().replace(",", ".")
    try:
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*s", s)
        if m:
            val = float(m.group(1))
            return val if math.isfinite(val) else None
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*m(?:\s*(\d+(?:\.\d+)?)\s*s)?", s)
        if m:
            val = float(m.group(1)) * 60.0 + float(m.group(2) or 0)
            return val if math.isfinite(val) else None
        parts = [float(p) for p in s.split(":")]
        if any(not math.isfinite(p) for p in parts):
            return None
        if len(parts) == 1:
            return parts[0]
        if any(p < 0 for p in parts):
            return None
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
    except ValueError:
        return None
    return None


def format_duration(seconds) -> str:
    try:
        s = int(float(seconds))
    except (TypeError, ValueError):
        return ""
    if s < 0:
        return ""
    h = s // 3600
    m = (s % 3600) // 60
    sec = s % 60
    if h:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


def format_file_size(num_bytes) -> str:
    try:
        n = float(num_bytes)
    except (TypeError, ValueError):
        return ""
    if n < 0:
        return ""
    if n >= 1024 ** 3:
        return f"{n / 1024 ** 3:.2f} GB".replace(".", ",")
    if n >= 1024 ** 2:
        return f"{n / 1024 ** 2:.1f} MB".replace(".", ",")
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{int(n)} B"


_WIN_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul"}
    | {f"com{i}" for i in range(1, 10)}
    | {f"lpt{i}" for i in range(1, 10)}
)
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def windows_safe_video_name(name: str, max_len: int = 180) -> str:
    """Nombre de archivo seguro en Windows, conservando espacios (sin guiones bajos forzados)."""
    if not name or not str(name).strip():
        return "video"
    s = _CTRL_CHARS_RE.sub(" ", str(name)).strip()
    for c in '<>:"/\\|?*':
        s = s.replace(c, "")
    s = re.sub(r"\s+", " ", s).strip(" .")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .")
    if not s:
        return "video"
    # Nombres de dispositivo reservados en Windows (p. ej. "CON", "NUL", "COM1.txt").
    stem = s.split(".", 1)[0].strip().lower()
    if stem in _WIN_RESERVED_NAMES:
        s = "_" + s
        if len(s) > max_len:
            s = s[:max_len].rstrip(" .")
    return s or "video"


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _with_suffix_within(base: str, suffix: str, max_len: int) -> str:
    room = max(1, max_len - len(suffix))
    head = base[:room].rstrip(" .") or "video"
    return windows_safe_video_name(head + suffix, max_len=max_len)


def _unique_mp4_path(folder: str, base_name: str, input_path: str | None, max_len: int = 160) -> str:
    """Devuelve «base_name.mp4» o, si ya existe otro archivo, «base_name (2).mp4», etc."""
    candidate = os.path.join(folder, base_name + ".mp4")
    if not os.path.exists(candidate) or (input_path and _same_path(candidate, input_path)):
        return candidate
    for n in range(2, 1000):
        name = _with_suffix_within(base_name, f" ({n})", max_len=max_len)
        candidate = os.path.join(folder, name + ".mp4")
        if not os.path.exists(candidate) or (input_path and _same_path(candidate, input_path)):
            return candidate
    return candidate


def pick_id_output_path(folder: str, video_id: str, input_path: str | None = None) -> str:
    """Salida por ID (Modo WhatsApp): sanitiza el ID y evita pisar archivos ya existentes."""
    safe_id = windows_safe_video_name(video_id, max_len=120)
    return _unique_mp4_path(folder, safe_id, input_path, max_len=120)


def pick_auto_output_path(folder: str, title: str, video_id: str, input_path: str) -> str:
    """Salida por título: «Título.mp4»; si ya existe otro archivo, «Título [id].mp4» (y «(2)» si repite)."""
    max_len = 160
    safe = windows_safe_video_name(title, max_len=max_len)
    candidate = os.path.join(folder, safe + ".mp4")
    if not os.path.exists(candidate) or _same_path(candidate, input_path):
        return candidate
    safe_id = windows_safe_video_name(video_id, max_len=40)
    with_id = _with_suffix_within(safe, f" [{safe_id}]", max_len=max_len)
    return _unique_mp4_path(folder, with_id, input_path, max_len=max_len)


def pick_local_output_path(folder: str, src_path: str, ext: str = ".mp4", max_len: int = 160) -> str:
    """Salida para conversión local: nunca pisa el archivo original ni uno existente."""
    ext = ext if ext.startswith(".") else "." + ext
    stem = os.path.splitext(os.path.basename(src_path))[0]
    safe = windows_safe_video_name(stem, max_len=max_len)
    candidate = os.path.join(folder, safe + ext)
    if not os.path.exists(candidate) and not _same_path(candidate, src_path):
        return candidate
    conv = os.path.join(folder, _with_suffix_within(safe, " (convertido)", max_len) + ext)
    if not os.path.exists(conv) and not _same_path(conv, src_path):
        return conv
    for n in range(2, 1000):
        name = _with_suffix_within(safe, f" (convertido {n})", max_len=max_len)
        candidate = os.path.join(folder, name + ext)
        if not os.path.exists(candidate) and not _same_path(candidate, src_path):
            return candidate
    return candidate


_SRT_TIME_RE = re.compile(
    r"^(\d{1,3}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,3}):(\d{2}):(\d{2})[,.](\d{3})(.*)$"
)


def _srt_to_sec(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def _sec_to_srt(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def trim_srt_text(text: str, start: float = 0.0, end: float | None = None) -> tuple[str, int]:
    """Desplaza y recorta un texto .srt al rango [start, end]. Devuelve (srt, cantidad_de_cues)."""
    s = max(0.0, float(start or 0.0))
    e = float(end) if end is not None else None
    normalized = text.lstrip("\ufeff").replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n").strip()
    blocks = re.split(r"\n\s*\n", normalized)
    out = []
    idx = 0
    for block in blocks:
        lines = block.splitlines()
        if not lines:
            continue
        time_i = next((i for i, ln in enumerate(lines) if _SRT_TIME_RE.match(ln.strip())), None)
        if time_i is None:
            continue
        m = _SRT_TIME_RE.match(lines[time_i].strip())
        c_start = _srt_to_sec(*m.groups()[:4])
        c_end = _srt_to_sec(*m.groups()[4:8])
        tail = m.group(9)
        if c_end <= s or (e is not None and c_start >= e):
            continue
        ns = max(0.0, c_start - s)
        ne = (min(c_end, e) - s) if e is not None else (c_end - s)
        if ne <= ns:
            continue
        body = lines[time_i + 1 :]
        if not body:
            continue
        idx += 1
        out.append("\n".join([str(idx), f"{_sec_to_srt(ns)} --> {_sec_to_srt(ne)}{tail}", *body]))
    return ("\n\n".join(out) + "\n" if out else ""), idx


def trim_srt_file(src: str, dst: str, start: float = 0.0, end: float | None = None) -> int:
    """Lee un .srt, lo recorta a [start, end] y lo guarda en dst. Devuelve cuántos cues quedaron."""
    with open(src, encoding="utf-8-sig", errors="replace", newline="") as f:
        raw = f.read()
    trimmed, count = trim_srt_text(raw, start=start, end=end)
    if count > 0:
        with open(dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(trimmed)
    return count
