"""Genera vibeloader/_build_info.py y build/version_info.txt al compilar.

El actualizador del .exe usa _build_info.py para saber si la copia descargada en
%LOCALAPPDATA% es más nueva que la embebida; PyInstaller usa version_info.txt
para rellenar Propiedades → Detalles en VibeLoader.exe. Lo llama build_vibeload.bat.
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def pe_version_tuple(version: str) -> tuple[int, int, int, int]:
    """'4.0' → (4, 0, 0, 0); '4.1.2' → (4, 1, 2, 0)."""
    nums = [int(n) for n in re.findall(r"\d+", version or "")][:4]
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums)


def render_pe_version_info(app_version: str) -> str:
    vt = pe_version_tuple(app_version)
    ver_str = ".".join(str(x) for x in vt)
    return f"""# UTF-8
# Generado por scripts/write_build_info.py. No editar.
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={vt},
    prodvers={vt},
    mask=0x3F,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0),
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '0c0a04b0',
        [
          StringStruct('CompanyName', 'Cracksmity'),
          StringStruct('FileDescription', 'VibeLoader — Descargador y compresor de video'),
          StringStruct('FileVersion', {ver_str!r}),
          StringStruct('InternalName', 'VibeLoader'),
          StringStruct('OriginalFilename', 'VibeLoader.exe'),
          StringStruct('ProductName', 'VibeLoader'),
          StringStruct('ProductVersion', {app_version!r}),
        ],
      )
    ]),
    VarFileInfo([VarStruct('Translation', [0x0C0A, 1200])]),
  ],
)
"""


def main():
    sys.path.insert(0, ROOT)
    import yt_dlp.version

    from vibeloader.config import APP_VERSION

    info_path = os.path.join(ROOT, "vibeloader", "_build_info.py")
    with open(info_path, "w", encoding="utf-8") as f:
        f.write('"""Generado por scripts/write_build_info.py al compilar. No editar."""\n')
        f.write(f"YTDLP_VERSION = {yt_dlp.version.__version__!r}\n")
        f.write(f"APP_VERSION = {APP_VERSION!r}\n")

    ver_path = os.path.join(ROOT, "build", "version_info.txt")
    os.makedirs(os.path.dirname(ver_path), exist_ok=True)
    with open(ver_path, "w", encoding="utf-8") as f:
        f.write(render_pe_version_info(APP_VERSION))

    print(f"VibeLoader {APP_VERSION} con yt-dlp {yt_dlp.version.__version__}")


if __name__ == "__main__":
    main()
