#!/usr/bin/env bash
# Compila el paquete Linux (carpeta PyInstaller) en dist/VibeLoader.
# Se ejecuta tanto desde .github/workflows/release-linux.yml como localmente en Linux Mint/Ubuntu.
set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"

echo "=== Info de build ==="
"$PYTHON" scripts/write_build_info.py

echo "=== PyInstaller (Linux --onedir) ==="
"$PYTHON" -m PyInstaller --noconfirm --clean --onedir --windowed --noupx \
  --name VibeLoader \
  --add-data "assets/icono.png:assets" \
  --add-data "assets/icono.ico:assets" \
  --add-data "assets/splash.png:assets" \
  --exclude-module PySide6.QtQml \
  --exclude-module PySide6.QtQuick \
  --exclude-module PySide6.QtQuickWidgets \
  --exclude-module PySide6.QtPdf \
  --exclude-module PySide6.QtPdfWidgets \
  --exclude-module PySide6.QtOpenGL \
  --exclude-module PySide6.QtOpenGLWidgets \
  --exclude-module PySide6.QtNetwork \
  --exclude-module PySide6.QtSql \
  --exclude-module PySide6.QtTest \
  --exclude-module PySide6.QtPrintSupport \
  --collect-all curl_cffi \
  --collect-all yt_dlp_ejs \
  --collect-submodules yt_dlp \
  vibeload_whatsapp.py

echo "=== Quitar partes de Qt que no se usan ==="
"$PYTHON" scripts/slim_dist.py dist/VibeLoader

echo "=== Verificando ejecutable ==="
test -x dist/VibeLoader/VibeLoader
./dist/VibeLoader/VibeLoader --version
echo "Listo: dist/VibeLoader/VibeLoader"
