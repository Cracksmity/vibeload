"""Quita del build de PyInstaller las partes de Qt que VibeLoader no usa.

La app usa solo Qt Widgets. El hook de PySide6 arrastra Qt Quick/QML (por el
teclado virtual), Qt PDF (por el plugin de imágenes PDF), el OpenGL por
software y las traducciones de Qt, que no se cargan.

Uso: python scripts/slim_dist.py [dist/VibeLoader]
"""
import glob
import os
import shutil
import sys

QT_PATTERNS = (
    # Windows
    "opengl32sw.dll",
    "Qt6Pdf.dll",
    "Qt6Qml.dll",
    "Qt6QmlMeta.dll",
    "Qt6QmlModels.dll",
    "Qt6QmlWorkerScript.dll",
    "Qt6Quick.dll",
    "Qt6VirtualKeyboard.dll",
    "Qt6OpenGL.dll",
    os.path.join("plugins", "platforms", "qdirect2d.dll"),
    os.path.join("plugins", "platforms", "qminimal.dll"),
    os.path.join("plugins", "platforms", "qoffscreen.dll"),
    os.path.join("plugins", "imageformats", "qpdf.dll"),
    os.path.join("plugins", "imageformats", "qicns.dll"),
    os.path.join("plugins", "imageformats", "qtga.dll"),
    os.path.join("plugins", "imageformats", "qtiff.dll"),
    os.path.join("plugins", "imageformats", "qwbmp.dll"),
    # Linux
    os.path.join("Qt", "lib", "libQt6Pdf.so*"),
    os.path.join("Qt", "lib", "libQt6Qml*.so*"),
    os.path.join("Qt", "lib", "libQt6Quick*.so*"),
    os.path.join("Qt", "lib", "libQt6VirtualKeyboard.so*"),
    os.path.join("Qt", "lib", "libQt6OpenGL*.so*"),
    os.path.join("Qt", "translations"),
    os.path.join("Qt", "plugins", "platforminputcontexts"),
    os.path.join("Qt", "plugins", "generic"),
    os.path.join("Qt", "plugins", "platforms", "libqminimal*.so"),
    os.path.join("Qt", "plugins", "platforms", "libqoffscreen.so"),
    os.path.join("Qt", "plugins", "platforms", "libqvkkhrdisplay.so"),
    os.path.join("Qt", "plugins", "platforms", "libqvnc.so"),
    os.path.join("Qt", "plugins", "imageformats", "libqpdf.so"),
    os.path.join("Qt", "plugins", "imageformats", "libqicns.so"),
    os.path.join("Qt", "plugins", "imageformats", "libqtga.so"),
    os.path.join("Qt", "plugins", "imageformats", "libqtiff.so"),
    os.path.join("Qt", "plugins", "imageformats", "libqwbmp.so"),
    # Común
    "translations",
    os.path.join("plugins", "platforminputcontexts"),
    os.path.join("plugins", "generic"),
)


def _size(path: str) -> int:
    if os.path.islink(path):
        return 0
    if os.path.isfile(path):
        return os.path.getsize(path)
    return sum(
        os.path.getsize(os.path.join(r, f))
        for r, _d, fs in os.walk(path)
        for f in fs
        if not os.path.islink(os.path.join(r, f))
    )


def slim(dist_dir: str) -> int:
    qt_dir = os.path.join(dist_dir, "_internal", "PySide6")
    if not os.path.isdir(qt_dir):
        raise SystemExit(f"No encontré {qt_dir}")
    freed = 0
    seen = set()
    for rel in QT_PATTERNS:
        pattern = os.path.join(qt_dir, rel)
        matches = glob.glob(pattern) if any(ch in rel for ch in "*?[") else [pattern]
        for path in matches:
            if path in seen or not (os.path.exists(path) or os.path.islink(path)):
                continue
            seen.add(path)
            freed += _size(path)
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
    return freed


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.path.join("dist", "VibeLoader")
    before = _size(target)
    freed = slim(target)
    print(f"Build adelgazado: {before / 2**20:.0f} MB -> {(before - freed) / 2**20:.0f} MB (-{freed / 2**20:.0f} MB)")
