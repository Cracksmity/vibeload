"""Qué navegador usar para tomar la sesión (cookies) cuando un sitio la pide."""
import os
import sys

NAMES = {
    "firefox": "Firefox",
    "chrome": "Chrome",
    "chromium": "Chromium",
    "edge": "Edge",
    "brave": "Brave",
    "opera": "Opera",
}


def browser_display_name(browser: str | None) -> str:
    return NAMES.get(browser or "", browser or "")


def _dir_has_firefox_cookies(profiles_dir: str) -> bool:
    if not profiles_dir or not os.path.isdir(profiles_dir):
        return False
    try:
        for entry in os.listdir(profiles_dir):
            if os.path.isfile(os.path.join(profiles_dir, entry, "cookies.sqlite")):
                return True
    except OSError:
        return False
    return False


def _firefox_has_cookies(appdata: str) -> bool:
    return _dir_has_firefox_cookies(os.path.join(appdata, "Mozilla", "Firefox", "Profiles"))


def _detect_linux_cookie_browser(home: str | None = None, config_dir: str | None = None) -> str:
    home = home or os.path.expanduser("~")
    cfg = config_dir or os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
    firefox_dirs = (
        os.path.join(home, ".mozilla", "firefox"),
        os.path.join(home, ".var", "app", "org.mozilla.firefox", ".mozilla", "firefox"),
        os.path.join(home, "snap", "firefox", "common", ".mozilla", "firefox"),
    )
    if any(_dir_has_firefox_cookies(d) for d in firefox_dirs):
        return "firefox"
    candidates = (
        ("chrome", cfg, "google-chrome"),
        ("chromium", cfg, "chromium"),
        ("brave", cfg, os.path.join("BraveSoftware", "Brave-Browser")),
        ("edge", cfg, "microsoft-edge"),
        ("opera", cfg, "opera"),
    )
    for key, base, rel in candidates:
        if base and os.path.isdir(os.path.join(base, rel)):
            return key
    return "firefox"


def detect_cookie_browser() -> str:
    """Firefox si tiene un perfil con cookies (no las bloquea abierto); si no, el primer Chromium instalado."""
    if sys.platform != "win32":
        return _detect_linux_cookie_browser()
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
