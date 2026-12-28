"""Actualización de yt-dlp sin recompilar el .exe.

YouTube cambia seguido y un yt-dlp congelado dentro del .exe deja de funcionar
en semanas. Solución: se descarga la wheel oficial de PyPI (verificando su
SHA-256) a %LOCALAPPDATA%/VibeLoader/ytdlp_lib y, al arrancar, esa carpeta va
primero en sys.path, así gana sobre la copia embebida.

- yt-dlp y yt-dlp-ejs son Python puro: una wheel es un zip que se extrae tal cual.
- activate_overlay() debe llamarse antes de cualquier `import yt_dlp`.
- En modo desarrollo (sin congelar) no se usa: ahí se actualiza con pip.
"""
import hashlib
import io
import json
import os
import platform
import re
import shutil
import sys
import tarfile
import time
import urllib.request
import zipfile

from .config import APP_VERSION, BROWSER_UA, GITHUB_REPO, is_frozen
from .tools import app_data_dir

PYPI_URL = "https://pypi.org/pypi/{name}/json"
PYPI_VERSION_URL = "https://pypi.org/pypi/{name}/{version}/json"

MAX_JSON_BYTES = 5 * 1024 * 1024
MAX_CHECKSUM_BYTES = 1 * 1024 * 1024
MAX_WHEEL_BYTES = 50 * 1024 * 1024
MAX_FFMPEG_BYTES = 400 * 1024 * 1024
MAX_APP_ARCHIVE_BYTES = 300 * 1024 * 1024


def overlay_dir() -> str:
    return os.path.join(app_data_dir(), "ytdlp_lib")


def _marker_path(base: str) -> str:
    return os.path.join(base, "VIBELOADER_OVERLAY.json")


def parse_version(v: str) -> tuple:
    """'2026.08.19' / '2026.8.19.1' → (2026, 8, 19, 1). Comparación numérica."""
    return tuple(int(x) for x in re.findall(r"\d+", v or "")) or (0,)


def embedded_ytdlp_version() -> str:
    """Versión de yt-dlp que viene dentro del .exe (la escribe el script de build)."""
    try:
        from ._build_info import YTDLP_VERSION

        return YTDLP_VERSION
    except Exception:
        return "0"


def read_overlay_info(base: str | None = None) -> dict:
    try:
        with open(_marker_path(base or overlay_dir()), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def activate_overlay() -> str | None:
    """Pone la copia actualizada de yt-dlp primero en sys.path si es más nueva
    que la embebida. Devuelve la versión activada o None."""
    if not is_frozen():
        return None
    base = overlay_dir()
    info = read_overlay_info(base)
    ver = info.get("yt_dlp")
    if not ver or not os.path.isdir(os.path.join(base, "yt_dlp")):
        return None
    if parse_version(ver) <= parse_version(embedded_ytdlp_version()):
        return None  # el .exe nuevo ya trae una versión igual o más reciente
    if base not in sys.path:
        sys.path.insert(0, base)
    return ver


# ------------------------------------------------------------
# Descarga desde PyPI
# ------------------------------------------------------------


def _read_bounded(resp, max_bytes: int, label: str) -> bytes:
    data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise RuntimeError(f"La respuesta de {label} excede el tamaño máximo esperado.")
    return data


def _get_json(url: str, timeout: float = 20) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(_read_bounded(r, MAX_JSON_BYTES, "JSON").decode("utf-8"))


def _pick_wheel(release_files: list) -> dict:
    for f in release_files:
        if f.get("packagetype") == "bdist_wheel" and f.get("filename", "").endswith("py3-none-any.whl"):
            return f
    raise RuntimeError("No hay wheel universal en PyPI.")


def _download_verified(file_info: dict, timeout: float = 60) -> bytes:
    req = urllib.request.Request(file_info["url"], headers={"User-Agent": BROWSER_UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = _read_bounded(r, MAX_WHEEL_BYTES, "wheel")
    expected = (file_info.get("digests") or {}).get("sha256")
    if not expected or hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError("La descarga de PyPI no coincide con su SHA-256; se descarta.")
    return data


def _ejs_requirement(info: dict) -> str | None:
    """Versión exacta de yt-dlp-ejs que pide esa versión de yt-dlp (extra 'default')."""
    for req in info.get("requires_dist") or []:
        m = re.match(r"yt-dlp-ejs\s*==\s*([\w.]+)", req)
        if m:
            return m.group(1)
    return None


def _requires_ejs(info: dict) -> bool:
    """True si la release declara yt-dlp-ejs (con ==, >=, ~= o sin pin exacto)."""
    for req in info.get("requires_dist") or []:
        if re.match(r"yt-dlp-ejs(?:\s|\[|[=<>~!;,]|$)", req):
            return True
    return False


def _extract_wheel(data: bytes, dest: str):
    dest_real = os.path.realpath(dest)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for zi in z.infolist():
            if zi.is_dir():
                continue
            # Rechazar enlaces simbólicos dentro del zip.
            if ((zi.external_attr >> 16) & 0o170000) == 0o120000:
                continue
            norm = zi.filename.replace("\\", "/")
            if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
                raise RuntimeError(f"Ruta inválida dentro del paquete: {zi.filename}")
            parts = [p for p in norm.split("/") if p]
            if not parts or any(p in (".", "..") for p in parts):
                raise RuntimeError(f"Ruta inválida dentro del paquete: {zi.filename}")
            # Solo el código; .dist-info y .data (manuales, completions) no hacen falta.
            if any(p.endswith((".dist-info", ".data")) for p in parts[:-1]):
                continue
            target = os.path.realpath(os.path.join(dest_real, *parts))
            if os.path.commonpath([dest_real, target]) != dest_real:
                raise RuntimeError(f"Ruta fuera de destino dentro del paquete: {zi.filename}")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(zi) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)


def _cleanup_stale_dirs(base: str):
    parent = os.path.dirname(base)
    prefix = os.path.basename(base) + ".old"
    try:
        names = os.listdir(parent)
    except OSError:
        return
    for name in names:
        if name == prefix or name.startswith(prefix + "."):
            shutil.rmtree(os.path.join(parent, name), ignore_errors=True)


def _swap_overlay_dir(tmp: str, base: str):
    """Reemplaza base por tmp con respaldo único y rollback si falla el segundo rename."""
    _cleanup_stale_dirs(base)
    backup = f"{base}.old.{os.getpid()}.{int(time.time() * 1000)}"
    moved_old = False
    try:
        if os.path.isdir(base):
            os.replace(base, backup)
            moved_old = True
        os.replace(tmp, base)
    except OSError:
        if moved_old and not os.path.exists(base) and os.path.isdir(backup):
            try:
                os.replace(backup, base)
            except OSError:
                pass
        raise
    if moved_old:
        shutil.rmtree(backup, ignore_errors=True)


def latest_ytdlp_version() -> str:
    return _get_json(PYPI_URL.format(name="yt-dlp"))["info"]["version"]


def install_latest_ytdlp(current_version: str, logger=print) -> str | None:
    """Descarga e instala la última versión si es más nueva que current_version.

    Devuelve la versión instalada, o None si ya estaba al día. Se aplica al
    reiniciar la app (los módulos ya importados no se pueden reemplazar en caliente).
    """
    data = _get_json(PYPI_URL.format(name="yt-dlp"))
    latest = data["info"]["version"]
    if parse_version(latest) <= parse_version(current_version):
        logger(f"✅ yt-dlp está al día ({current_version}).")
        return None

    logger(f"⬇️ Descargando yt-dlp {latest} desde PyPI…")
    wheel = _download_verified(_pick_wheel(data["urls"]))

    ejs_ver = _ejs_requirement(data["info"])
    ejs_wheel = None
    if ejs_ver:
        ejs_data = _get_json(PYPI_VERSION_URL.format(name="yt-dlp-ejs", version=ejs_ver))
        ejs_wheel = _download_verified(_pick_wheel(ejs_data["urls"]))
    elif _requires_ejs(data["info"]):
        ejs_data = _get_json(PYPI_URL.format(name="yt-dlp-ejs"))
        ejs_ver = ejs_data["info"]["version"]
        ejs_wheel = _download_verified(_pick_wheel(ejs_data["urls"]))

    base = overlay_dir()
    tmp = f"{base}.new.{os.getpid()}.{int(time.time() * 1000)}"
    os.makedirs(tmp, exist_ok=True)
    try:
        _extract_wheel(wheel, tmp)
        if ejs_wheel:
            _extract_wheel(ejs_wheel, tmp)
        with open(_marker_path(tmp), "w", encoding="utf-8") as f:
            json.dump({"yt_dlp": latest, "yt_dlp_ejs": ejs_ver, "installed": time.time()}, f)
        _swap_overlay_dir(tmp, base)
    finally:
        if os.path.isdir(tmp):
            shutil.rmtree(tmp, ignore_errors=True)
    logger(f"✅ yt-dlp {latest} instalado. Reinicia VibeLoader para usarlo.")
    return latest


def _installed_ytdlp_version_subprocess() -> str:
    import subprocess

    from .tools import no_window_flags

    try:
        r = subprocess.run(
            [sys.executable, "-c", "import yt_dlp.version; print(yt_dlp.version.__version__)"],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=no_window_flags(),
        )
        return (r.stdout or "").strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def pip_update_ytdlp(current_version: str = "", logger=print) -> str | None:
    """Modo desarrollo: actualiza con pip en el entorno actual.

    Devuelve la nueva versión si efectivamente se actualizó, o None si ya estaba al día.
    """
    import subprocess

    from .tools import no_window_flags

    before = current_version or _installed_ytdlp_version_subprocess()
    r = subprocess.run(
        [sys.executable, "-m", "pip", "install", "--upgrade", "--quiet", "yt-dlp[default,curl-cffi]"],
        capture_output=True,
        text=True,
        timeout=300,
        creationflags=no_window_flags(),
    )
    if r.returncode != 0:
        raise RuntimeError("pip no pudo actualizar yt-dlp: " + (r.stderr or "").strip()[-300:])
    after = _installed_ytdlp_version_subprocess()
    if after and parse_version(after) > parse_version(before):
        logger(f"✅ yt-dlp actualizado con pip a {after} (se usa al reiniciar la app).")
        return after
    logger(f"✅ yt-dlp está al día ({after or before or 'desconocida'}).")
    return None


def should_check_now(last_check: float, interval_hours: float = 24) -> bool:
    return (time.time() - (last_check or 0)) >= interval_hours * 3600


# ------------------------------------------------------------
# ffmpeg bajo demanda y actualización por versiones estables (BtbN)
# ------------------------------------------------------------

FFMPEG_RELEASE_API = "https://api.github.com/repos/BtbN/FFmpeg-Builds/releases/latest"
_FFMPEG_WIN_RE = re.compile(r"ffmpeg-n(\d+)\.(\d+)-latest-win64-gpl-\d+\.\d+\.zip$")
_FFMPEG_LINUX64_RE = re.compile(r"ffmpeg-n(\d+)\.(\d+)-latest-linux64-gpl-\d+\.\d+\.tar\.xz$")
_FFMPEG_LINUXARM64_RE = re.compile(r"ffmpeg-n(\d+)\.(\d+)-latest-linuxarm64-gpl-\d+\.\d+\.tar\.xz$")
_FFMPEG_STABLE_NAME_RE = re.compile(r"ffmpeg-n(\d+)\.(\d+)-latest-")
_FFMPEG_VER_LINE_RE = re.compile(r"ffmpeg\s+version\s+n?(\d+)\.(\d+)(?:\.\d+)?(?:[-.\s]|$)")
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def parse_sha256sums(body: str) -> dict[str, str]:
    """Parsea archivos checksums.sha256 / SHA256SUMS.txt → {nombre: sha256_hex}."""
    out = {}
    for line in (body or "").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and _SHA256_HEX_RE.match(parts[0]):
            name = parts[1].strip().lstrip("*").rsplit("/", 1)[-1]
            out[name] = parts[0].lower()
    return out


def ffmpeg_asset_stable_version(name: str) -> tuple[int, int] | None:
    """'ffmpeg-n7.1-latest-linux64-gpl-7.1.tar.xz' → (7, 1); 'master' → None."""
    m = _FFMPEG_STABLE_NAME_RE.match(name or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def parse_ffmpeg_version_output(first_line: str) -> tuple[int, int] | None:
    """Extrae (major, minor) de `ffmpeg -version` si es release estable (no master N-...)."""
    m = _FFMPEG_VER_LINE_RE.search(first_line or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def ffmpeg_marker_path(dest_bin: str) -> str:
    return os.path.join(os.path.dirname(dest_bin), "VIBELOADER_FFMPEG.json")


def read_ffmpeg_info(dest_bin: str) -> dict:
    try:
        with open(ffmpeg_marker_path(dest_bin), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _linux_ffmpeg_arch(arch: str | None = None) -> str:
    m = (arch or platform.machine() or "").lower()
    return "linuxarm64" if m in ("aarch64", "arm64") else "linux64"


def pick_ffmpeg_asset(assets: list, platform_name: str | None = None, arch: str | None = None) -> dict:
    """La versión estable más nueva (gpl: trae libx264, libx265 y aceleración por GPU)."""
    plat = platform_name or sys.platform
    if plat == "win32":
        pattern = _FFMPEG_WIN_RE
        fallback = "ffmpeg-master-latest-win64-gpl.zip"
        label = "Windows"
    else:
        target = _linux_ffmpeg_arch(arch)
        pattern = _FFMPEG_LINUXARM64_RE if target == "linuxarm64" else _FFMPEG_LINUX64_RE
        fallback = f"ffmpeg-master-latest-{target}-gpl.tar.xz"
        label = f"Linux ({target})"

    best, best_v = None, (-1, -1)
    for a in assets:
        m = pattern.match(a.get("name", ""))
        if m:
            v = (int(m.group(1)), int(m.group(2)))
            if v > best_v:
                best, best_v = a, v
    if best is None:
        for a in assets:
            if a.get("name") == fallback:
                return a
        raise RuntimeError(f"No se encontró un ffmpeg para {label} en la última versión de BtbN.")
    return best


def ffmpeg_release_info(platform_name: str | None = None, arch: str | None = None) -> tuple:
    """(asset del archivo, sha256 esperado) de la última versión publicada."""
    rel = _get_json(FFMPEG_RELEASE_API)
    assets = rel.get("assets") or []
    asset = pick_ffmpeg_asset(assets, platform_name=platform_name, arch=arch)
    sums = next((a for a in assets if a.get("name") == "checksums.sha256"), None)
    expected = None
    if sums:
        req = urllib.request.Request(sums["browser_download_url"], headers={"User-Agent": BROWSER_UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            body = _read_bounded(r, MAX_CHECKSUM_BYTES, "checksums").decode("utf-8", "replace")
            expected = parse_sha256sums(body).get(asset["name"])
    if not expected:
        raise RuntimeError("No se pudo obtener la suma SHA-256 de ffmpeg; se cancela por seguridad.")
    return asset, expected


def _download_file_verified(
    url: str,
    dest_part: str,
    expected_sha256: str,
    *,
    total: int = 0,
    max_bytes: int = MAX_FFMPEG_BYTES,
    progress=None,
    is_cancelled=lambda: False,
    cancel_msg: str = "Descarga cancelada.",
    label: str = "archivo",
):
    if not str(url).startswith("https://"):
        raise RuntimeError(f"URL de descarga de {label} inválida.")
    h = hashlib.sha256()
    done = 0
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest_part, "wb") as f:
        while True:
            if is_cancelled():
                raise InterruptedError(cancel_msg)
            chunk = r.read(1 << 20)
            if not chunk:
                break
            done += len(chunk)
            if done > max_bytes:
                raise RuntimeError(f"La descarga de {label} excede el tamaño máximo permitido.")
            f.write(chunk)
            h.update(chunk)
            if progress:
                progress(done, total)
    if h.hexdigest() != expected_sha256.lower():
        raise RuntimeError(f"El archivo de {label} descargado no coincide con su SHA-256; se descarta.")


def _extract_ffmpeg_zip(archive_path: str, dest_bin: str, staged: list) -> tuple[str, str]:
    wanted = {"ffmpeg.exe", "ffprobe.exe"}
    with zipfile.ZipFile(archive_path) as z:
        for zi in z.infolist():
            if zi.is_dir():
                continue
            if ((zi.external_attr >> 16) & 0o170000) == 0o120000:
                continue
            member = zi.filename.replace("\\", "/")
            name = member.rsplit("/", 1)[-1]
            if name in wanted and "/bin/" in member:
                dst_new = os.path.join(dest_bin, name + ".new")
                staged.append(dst_new)
                with z.open(zi) as src, open(dst_new, "wb") as out:
                    shutil.copyfileobj(src, out)
                wanted.discard(name)
    if wanted:
        raise RuntimeError("El zip de ffmpeg no trae " + ", ".join(sorted(wanted)))
    return ("ffmpeg.exe", "ffprobe.exe")


def _extract_ffmpeg_tar(archive_path: str, dest_bin: str, staged: list) -> tuple[str, str]:
    wanted = {"ffmpeg", "ffprobe"}
    with tarfile.open(archive_path, "r:*") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            norm = member.name.replace("\\", "/")
            name = norm.rsplit("/", 1)[-1]
            if name in wanted and "/bin/" in norm:
                dst_new = os.path.join(dest_bin, name + ".new")
                staged.append(dst_new)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, open(dst_new, "wb") as out:
                    shutil.copyfileobj(src, out)
                try:
                    os.chmod(dst_new, 0o755)
                except OSError:
                    pass
                wanted.discard(name)
    if wanted:
        raise RuntimeError("El archivo de ffmpeg no trae " + ", ".join(sorted(wanted)))
    return ("ffmpeg", "ffprobe")


def install_ffmpeg(dest_bin: str, progress=None, is_cancelled=lambda: False, asset_info=None) -> str:
    """Descarga el paquete de ffmpeg (zip en Windows, tar.xz en Linux), verifica SHA-256 e instala los binarios."""
    asset, expected = asset_info or ffmpeg_release_info()
    total = int(asset.get("size") or 0)
    os.makedirs(os.path.dirname(dest_bin), exist_ok=True)
    tmp_archive = os.path.join(os.path.dirname(dest_bin), "ffmpeg_download.part")
    staged = []
    try:
        _download_file_verified(
            asset["browser_download_url"],
            tmp_archive,
            expected,
            total=total,
            max_bytes=MAX_FFMPEG_BYTES,
            progress=progress,
            is_cancelled=is_cancelled,
            cancel_msg="Descarga de ffmpeg cancelada.",
            label="ffmpeg",
        )
        os.makedirs(dest_bin, exist_ok=True)
        asset_name = str(asset.get("name") or "")
        if asset_name.endswith(".zip"):
            bins = _extract_ffmpeg_zip(tmp_archive, dest_bin, staged)
        else:
            bins = _extract_ffmpeg_tar(tmp_archive, dest_bin, staged)
        for name in bins:
            os.replace(os.path.join(dest_bin, name + ".new"), os.path.join(dest_bin, name))
        stable = ffmpeg_asset_stable_version(asset_name)
        meta = {
            "asset": asset_name,
            "stable_version": f"{stable[0]}.{stable[1]}" if stable else None,
            "sha256": expected.lower(),
            "installed": time.time(),
        }
        try:
            with open(ffmpeg_marker_path(dest_bin), "w", encoding="utf-8") as f:
                json.dump(meta, f)
        except OSError:
            pass
        return asset_name
    finally:
        for p in [tmp_archive, *staged]:
            try:
                if os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass


def installed_ffmpeg_stable_version(dest_bin: str, version_line: str = "") -> tuple[int, int] | None:
    info = read_ffmpeg_info(dest_bin)
    sv = info.get("stable_version")
    if sv:
        nums = parse_version(str(sv))
        if len(nums) >= 2:
            return (nums[0], nums[1])
    return parse_ffmpeg_version_output(version_line)


def check_and_update_ffmpeg_stable(
    dest_bin: str,
    *,
    current_version_line: str = "",
    progress=None,
    is_cancelled=lambda: False,
    logger=print,
    asset_info=None,
) -> str | None:
    """Actualiza ffmpeg solo cuando sale una versión estable nueva (p. ej. n7.1 → n8.0).

    Devuelve 'X.Y' si instaló una nueva versión estable, o None si ya estaba al día.
    """
    asset, expected = asset_info or ffmpeg_release_info()
    remote_ver = ffmpeg_asset_stable_version(asset.get("name", ""))
    if remote_ver is None:
        logger("ℹ️ No hay versión estable de ffmpeg listada; se omite la actualización automática.")
        return None
    local_ver = installed_ffmpeg_stable_version(dest_bin, current_version_line)
    if local_ver is not None and remote_ver <= local_ver:
        logger(f"✅ ffmpeg está en la última versión estable ({local_ver[0]}.{local_ver[1]}).")
        return None
    ver_str = f"{remote_ver[0]}.{remote_ver[1]}"
    logger(f"⬇️ Hay una nueva versión estable de ffmpeg ({ver_str}); descargando…")
    install_ffmpeg(dest_bin, progress=progress, is_cancelled=is_cancelled, asset_info=(asset, expected))
    logger(f"✅ ffmpeg actualizado a la versión estable {ver_str}.")
    return ver_str


# ------------------------------------------------------------
# Auto-actualizador de VibeLoader vía GitHub Releases
# ------------------------------------------------------------

APP_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
_WIN_SETUP_NAME_RE = re.compile(r"^VibeLoader-Setup-[\w.-]+\.exe$")


def app_install_dir() -> str | None:
    """Carpeta donde vive el binario congelado actual (None en modo desarrollo)."""
    if not is_frozen():
        return None
    return os.path.dirname(os.path.realpath(sys.executable))


def app_can_self_update() -> bool:
    """True si VibeLoader puede auto-actualizarse en esta plataforma (Linux en ~/.local o Windows instalado)."""
    if not is_frozen():
        return False
    if sys.platform == "win32":
        return True
    if sys.platform.startswith("linux"):
        d = app_install_dir()
        return bool(d and os.path.isdir(d) and os.access(os.path.dirname(d), os.W_OK))
    return False


def app_updates_dir() -> str:
    return os.path.join(app_data_dir(), "updates")


def cleanup_old_installers(dest_dir: str | None = None):
    """Borra instaladores previos o descargas parciales de actualizaciones en Windows."""
    base = dest_dir or app_updates_dir()
    if not os.path.isdir(base):
        return
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        if name.endswith(".part") or _WIN_SETUP_NAME_RE.match(name):
            try:
                os.remove(os.path.join(base, name))
            except OSError:
                pass


def download_windows_app_update(
    update_info: dict,
    dest_dir: str | None = None,
    *,
    progress=None,
    is_cancelled=lambda: False,
) -> str:
    """Descarga VibeLoader-Setup-*.exe, verifica su SHA-256 y devuelve la ruta lista para ejecutar."""
    asset = update_info.get("asset")
    expected = update_info.get("sha256")
    if not asset or not asset.get("browser_download_url"):
        raise RuntimeError("Esta versión no incluye un instalador para Windows.")
    if not expected:
        raise RuntimeError("No se encontró SHA-256 para verificar la actualización; se cancela por seguridad.")
    asset_name = os.path.basename(str(asset.get("name") or ""))
    if not _WIN_SETUP_NAME_RE.match(asset_name):
        raise RuntimeError(f"Nombre de instalador no válido: {asset_name}")

    base = dest_dir or app_updates_dir()
    os.makedirs(base, exist_ok=True)
    cleanup_old_installers(base)
    final_path = os.path.join(base, asset_name)
    tmp_path = final_path + f".{os.getpid()}.part"
    try:
        _download_file_verified(
            asset["browser_download_url"],
            tmp_path,
            expected,
            total=int(asset.get("size") or 0),
            max_bytes=MAX_APP_ARCHIVE_BYTES,
            progress=progress,
            is_cancelled=is_cancelled,
            cancel_msg="Actualización de VibeLoader cancelada.",
            label="VibeLoader",
        )
        os.replace(tmp_path, final_path)
        return final_path
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _pick_app_asset(assets: list, platform_name: str, arch: str | None = None) -> dict | None:
    if platform_name.startswith("linux"):
        m = (arch or platform.machine() or "").lower()
        target = "aarch64" if m in ("aarch64", "arm64") else "x86_64"
        expected_name = f"VibeLoader-linux-{target}.tar.gz"
        return next((a for a in assets if a.get("name") == expected_name), None)
    if platform_name == "win32":
        for a in assets:
            name = a.get("name", "")
            if name.startswith("VibeLoader-Setup-") and name.endswith(".exe"):
                return a
    return None


def check_app_update(
    current_version: str = APP_VERSION,
    *,
    platform_name: str | None = None,
    arch: str | None = None,
    release_data: dict | None = None,
) -> dict | None:
    """Consulta GitHub Releases y devuelve info de actualización si hay una versión más nueva."""
    rel = release_data if release_data is not None else _get_json(APP_RELEASE_API)
    tag = str(rel.get("tag_name") or "").strip()
    version = tag.lstrip("vV")
    if not version or parse_version(version) <= parse_version(current_version):
        return None
    plat = platform_name or sys.platform
    assets = rel.get("assets") or []
    asset = _pick_app_asset(assets, plat, arch=arch)
    expected_sha = None
    if asset is not None:
        sums = next((a for a in assets if a.get("name") == "SHA256SUMS.txt"), None)
        if sums and sums.get("browser_download_url"):
            req = urllib.request.Request(sums["browser_download_url"], headers={"User-Agent": BROWSER_UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                body = _read_bounded(r, MAX_CHECKSUM_BYTES, "SHA256SUMS").decode("utf-8", "replace")
                expected_sha = parse_sha256sums(body).get(asset["name"])
    return {
        "version": version,
        "tag": tag,
        "asset": asset,
        "sha256": expected_sha,
        "html_url": str(rel.get("html_url") or ""),
    }


def _extract_tar_safely(archive_path: str, dest: str):
    """Extrae un .tar.gz validando rutas y permitiendo solo enlaces simbólicos relativos dentro de dest."""
    dest_real = os.path.realpath(dest)
    with tarfile.open(archive_path, "r:*") as tf:
        for member in tf.getmembers():
            norm = member.name.replace("\\", "/")
            if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
                raise RuntimeError(f"Ruta inválida dentro del paquete: {member.name}")
            parts = [p for p in norm.split("/") if p and p != "."]
            if not parts:
                continue
            if any(p == ".." for p in parts):
                raise RuntimeError(f"Ruta inválida dentro del paquete: {member.name}")
            target = os.path.realpath(os.path.join(dest_real, *parts))
            if os.path.commonpath([dest_real, target]) != dest_real:
                raise RuntimeError(f"Ruta fuera de destino dentro del paquete: {member.name}")

            if member.isdir():
                os.makedirs(target, exist_ok=True)
            elif member.isfile():
                os.makedirs(os.path.dirname(target), exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                try:
                    os.chmod(target, 0o755 if (member.mode & 0o111) else 0o644)
                except OSError:
                    pass
            elif member.issym():
                link = member.linkname
                if not link or link.startswith("/") or re.match(r"^[A-Za-z]:", link):
                    raise RuntimeError(f"Enlace simbólico absoluto rechazado: {member.name} -> {link}")
                resolved = os.path.realpath(os.path.join(os.path.dirname(target), link))
                if os.path.commonpath([dest_real, resolved]) != dest_real:
                    raise RuntimeError(f"Enlace simbólico fuera de destino: {member.name} -> {link}")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                if os.path.lexists(target):
                    os.remove(target)
                os.symlink(link, target)
            else:
                raise RuntimeError(f"Tipo de entrada no soportado en el paquete: {member.name}")


def install_linux_app_update(
    update_info: dict,
    install_dir: str,
    *,
    progress=None,
    is_cancelled=lambda: False,
) -> str:
    """Descarga el .tar.gz de Linux, verifica SHA-256 y reemplaza install_dir atómicamente."""
    asset = update_info.get("asset")
    expected = update_info.get("sha256")
    if not asset or not asset.get("browser_download_url"):
        raise RuntimeError("Esta versión no incluye un paquete para Linux.")
    if not expected:
        raise RuntimeError("No se encontró SHA-256 para verificar la actualización; se cancela por seguridad.")

    install_dir = os.path.abspath(install_dir)
    parent = os.path.dirname(install_dir)
    os.makedirs(parent, exist_ok=True)
    stamp = f"{os.getpid()}.{int(time.time() * 1000)}"
    tmp_archive = os.path.join(parent, f".vibeloader_update_{stamp}.tar.gz.part")
    stage_dir = os.path.join(parent, f".vibeloader_stage_{stamp}")

    try:
        _download_file_verified(
            asset["browser_download_url"],
            tmp_archive,
            expected,
            total=int(asset.get("size") or 0),
            max_bytes=MAX_APP_ARCHIVE_BYTES,
            progress=progress,
            is_cancelled=is_cancelled,
            cancel_msg="Actualización de VibeLoader cancelada.",
            label="VibeLoader",
        )
        os.makedirs(stage_dir, exist_ok=True)
        _extract_tar_safely(tmp_archive, stage_dir)

        entries = os.listdir(stage_dir)
        app_root = stage_dir
        if len(entries) == 1 and os.path.isdir(os.path.join(stage_dir, entries[0])):
            app_root = os.path.join(stage_dir, entries[0])
        exe_path = os.path.join(app_root, "VibeLoader")
        if not os.path.isfile(exe_path):
            raise RuntimeError("El paquete descargado no contiene el ejecutable VibeLoader.")
        try:
            os.chmod(exe_path, 0o755)
        except OSError:
            pass
        _swap_overlay_dir(app_root, install_dir)
        return str(update_info.get("version") or "")
    finally:
        for p in (tmp_archive, stage_dir):
            try:
                if os.path.isdir(p):
                    shutil.rmtree(p, ignore_errors=True)
                elif os.path.exists(p):
                    os.remove(p)
            except OSError:
                pass
