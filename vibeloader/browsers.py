"""Qué navegador usar para tomar la sesión (cookies) cuando un sitio la pide."""
import os

NAMES = {"firefox": "Firefox", "chrome": "Chrome", "edge": "Edge", "brave": "Brave", "opera": "Opera"}


def browser_display_name(browser: str | None) -> str:
    return NAMES.get(browser or "", browser or "")


def _firefox_has_cookies(appdata: str) -> bool:
    profiles_dir = os.path.join(appdata, "Mozilla", "Firefox", "Profiles")
    if not os.path.isdir(profiles_dir):
        return False
    try:
        for entry in os.listdir(profiles_dir):
            if os.path.isfile(os.path.join(profiles_dir, entry, "cookies.sqlite")):
                return True
    except OSError:
        return False
    return False


def detect_cookie_browser() -> str:
    """Firefox si tiene un perfil con cookies (no las bloquea abierto); si no, el primer Chromium instalado."""
    appdata = os.environ.get("APPDATA", "")
    local = os.environ.get("LOCALAPPDATA", "")
    if appdata and _firefox_has_cookies(appdata):
        return "firefox"
    candidates = (
        ("chrome", local, os.path.join("Google", "Chrome", "User Data")),
        ("edge", local, os.path.join("Microsoft", "Edge", "User Data")),
        ("brave", local, os.path.join("BraveSoftware", "Brave-Browser", "User Data")),
        ("opera", appdata, os.path.join("Opera Software", "Opera Stable")),
    )
    for key, base, rel in candidates:
        if base and os.path.isdir(os.path.join(base, rel)):
            return key
    return "edge"
