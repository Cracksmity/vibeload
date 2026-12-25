"""Descarga de miniaturas para la vista previa."""
import urllib.request
from urllib.parse import urlparse

from .config import BROWSER_UA


def _referer_for_image_url(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return "https://www.youtube.com/"
    if "ytimg.com" in host or "ggpht.com" in host or "youtube.com" in host or "youtu.be" in host:
        return "https://www.youtube.com/"
    return f"https://{host}/"


MAX_THUMBNAIL_BYTES = 10 * 1024 * 1024  # 10 MB


def _is_http_image_url(url) -> bool:
    return isinstance(url, str) and url.startswith(("http://", "https://"))


def fetch_thumbnail_bytes(url: str, timeout: float = 12.0, max_bytes: int = MAX_THUMBNAIL_BYTES) -> bytes:
    if not _is_http_image_url(url):
        raise ValueError("URL de miniatura no válida")
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": BROWSER_UA,
            "Accept": "image/avif,image/webp,image/apng,image/png,image/jpeg,image/*,*/*;q=0.8",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            "Referer": _referer_for_image_url(url),
            "Sec-Fetch-Dest": "image",
            "Sec-Fetch-Mode": "no-cors",
            "Sec-Fetch-Site": "cross-site",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Miniatura demasiado grande")
    return data


def collect_thumbnail_urls(info: dict) -> list:
    """Ordena por resolución y devuelve URLs únicas (YouTube a veces solo sirve bien algunas)."""
    out = []
    thumbs = info.get("thumbnails") or []
    if thumbs:

        def area(t):
            return (t.get("height") or 0) * (t.get("width") or 0)

        for t in sorted(thumbs, key=area, reverse=True):
            u = t.get("url")
            if _is_http_image_url(u) and u not in out:
                out.append(u)
    main = info.get("thumbnail")
    if _is_http_image_url(main) and main not in out:
        out.insert(0, main)
    return out
