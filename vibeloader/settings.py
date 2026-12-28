"""Persistencia en QSettings: carpetas por formato."""
import os
import re
import sys

from .config import (
    PRESET_CAR,
    PRESET_CURSOS,
    PRESET_DIRECTO,
    PRESET_TAMANO,
    PRESET_MAX,
    PRESET_MP3,
    PRESET_WHATSAPP,
    SETTINGS_KEYS,
)

_XDG_DIR_RE = re.compile(r'^\s*(XDG_[A-Z_]+_DIR)\s*=\s*"([^"]+)"\s*$')


def _xdg_user_dir(home: str, key: str) -> str | None:
    """Lee ~/.config/user-dirs.dirs (Linux Mint/Ubuntu en español usa Vídeos y Música)."""
    if sys.platform == "win32":
        return None
    cfg_base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    cfg_file = os.path.join(cfg_base, "user-dirs.dirs")
    try:
        with open(cfg_file, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = _XDG_DIR_RE.match(line)
                if not m or m.group(1) != key:
                    continue
                raw = m.group(2).replace("$HOME", home)
                path = os.path.normpath(os.path.expandvars(raw))
                if os.path.isdir(path):
                    return path
    except OSError:
        return None
    return None


def _first_existing_dir(candidates) -> str | None:
    for p in candidates:
        if p and os.path.isdir(p):
            return p
    return None


def suggested_default_dirs():
    home = os.path.expanduser("~")
    videos = _first_existing_dir(
        (
            _xdg_user_dir(home, "XDG_VIDEOS_DIR"),
            os.path.join(home, "Videos"),
            os.path.join(home, "Vídeos"),
        )
    )
    base = videos or home
    music = _first_existing_dir(
        (
            _xdg_user_dir(home, "XDG_MUSIC_DIR"),
            os.path.join(home, "Music"),
            os.path.join(home, "Música"),
        )
    )
    music_dir = music or base
    return {
        PRESET_WHATSAPP: os.path.join(base, "VibeLoader", "WhatsApp"),
        PRESET_MAX: os.path.join(base, "VibeLoader", "HD"),
        PRESET_MP3: music_dir,
        PRESET_CAR: os.path.join(base, "VibeLoader", "Auto"),
        PRESET_DIRECTO: os.path.join(base, "VibeLoader", "Directo"),
        PRESET_CURSOS: os.path.join(base, "VibeLoader", "Cursos"),
        PRESET_TAMANO: os.path.join(base, "VibeLoader", "Comprimidos"),
    }


def load_default_dirs_from_settings(settings):
    if not settings.value("defaults_configured", False, type=bool):
        return None
    out = {}
    for preset, key in SETTINGS_KEYS.items():
        out[preset] = str(settings.value(key) or "").strip()
    if not all(out.get(p) for p in (PRESET_WHATSAPP, PRESET_MAX, PRESET_MP3)):
        return None
    # Modos agregados después de la primera configuración: usar la carpeta sugerida.
    suggested = suggested_default_dirs()
    for preset in SETTINGS_KEYS:
        if not out.get(preset):
            out[preset] = suggested[preset]
    return out


def save_default_dirs_to_settings(settings, dirs: dict):
    settings.setValue("defaults_configured", True)
    for preset, key in SETTINGS_KEYS.items():
        if dirs.get(preset):
            settings.setValue(key, dirs[preset])
