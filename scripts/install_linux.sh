#!/usr/bin/env bash
# Instalador de VibeLoader para Linux Mint / Ubuntu (espacio de usuario, sin sudo para actualizar).
#
# Uso típico en Linux Mint:
#   ./scripts/install_linux.sh --light --desktop
#
# Opciones:
#   --from-archive RUTA   Instala desde un VibeLoader-linux-x86_64.tar.gz ya descargado
#   --from-dir RUTA       Instala desde una carpeta dist/VibeLoader local
#   --light               Deja el tema Claro preconfigurado (ideal para uso de oficina)
#   --desktop             Crea también acceso directo en el Escritorio
#   --with-deno           Instala Deno (mejora la compatibilidad con YouTube)
#   --skip-deps           No intenta instalar libxcb-cursor0 por apt
#   --uninstall           Desinstala VibeLoader (sin borrar tus videos/música)

set -euo pipefail

REPO="${VIBELOADER_REPO:-Cracksmity/vibeload}"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
APP_BASE="$DATA_HOME/VibeLoader"
APP_DIR="$APP_BASE/app"
ICON_DIR="$DATA_HOME/icons/hicolor/256x256/apps"
DESKTOP_DIR="$DATA_HOME/applications"
BIN_DIR="$HOME/.local/bin"

FROM_ARCHIVE=""
FROM_DIR=""
SET_LIGHT=0
MAKE_DESKTOP=0
INSTALL_DENO=0
SKIP_DEPS=0
UNINSTALL=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --from-archive) FROM_ARCHIVE="$2"; shift 2 ;;
    --from-dir)     FROM_DIR="$2"; shift 2 ;;
    --light)        SET_LIGHT=1; shift ;;
    --desktop)      MAKE_DESKTOP=1; shift ;;
    --with-deno)    INSTALL_DENO=1; shift ;;
    --skip-deps)    SKIP_DEPS=1; shift ;;
    --uninstall)    UNINSTALL=1; shift ;;
    -h|--help)
      sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Opción desconocida: $1" >&2
      exit 1
      ;;
  esac
done

if [[ "$UNINSTALL" -eq 1 ]]; then
  echo "Desinstalando VibeLoader..."
  rm -rf "$APP_DIR"
  rm -f "$BIN_DIR/vibeloader"
  rm -f "$DESKTOP_DIR/vibeloader.desktop"
  rm -f "$ICON_DIR/vibeloader.png"
  if command -v xdg-user-dir >/dev/null 2>&1; then
    USER_DESKTOP="$(xdg-user-dir DESKTOP || true)"
    [[ -n "$USER_DESKTOP" ]] && rm -f "$USER_DESKTOP/vibeloader.desktop"
  fi
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" || true
  echo "Listo. Tus descargas, videos y música no fueron tocados."
  exit 0
fi

ARCH="$(uname -m)"
case "$ARCH" in
  x86_64|amd64) ASSET_NAME="VibeLoader-linux-x86_64.tar.gz" ;;
  aarch64|arm64) ASSET_NAME="VibeLoader-linux-aarch64.tar.gz" ;;
  *)
    echo "Arquitectura no soportada: $ARCH" >&2
    exit 1
    ;;
esac

if [[ "$SKIP_DEPS" -eq 0 ]] && command -v apt-get >/dev/null 2>&1; then
  # Qt6 (PySide6) en Linux Mint 22 / Ubuntu 24.04 requiere libxcb-cursor0.
  if ! dpkg -s libxcb-cursor0 >/dev/null 2>&1; then
    echo "Instalando librería gráfica necesaria para Qt6 (libxcb-cursor0)..."
    sudo apt-get update -qq
    sudo apt-get install -y libxcb-cursor0
  fi
fi

if [[ "$INSTALL_DENO" -eq 1 ]] && ! command -v deno >/dev/null 2>&1; then
  echo "Instalando Deno para mejorar descargas de YouTube..."
  curl -fsSL https://deno.land/install.sh | sh -s -- --yes || true
fi

TMP_WORK="$(mktemp -d)"
cleanup() { rm -rf "$TMP_WORK"; }
trap cleanup EXIT

STAGED_DIR=""

if [[ -n "$FROM_DIR" ]]; then
  if [[ ! -x "$FROM_DIR/VibeLoader" ]]; then
    echo "No se encontró el ejecutable VibeLoader en $FROM_DIR" >&2
    exit 1
  fi
  mkdir -p "$TMP_WORK/app"
  cp -a "$FROM_DIR/." "$TMP_WORK/app/"
  STAGED_DIR="$TMP_WORK/app"
else
  ARCHIVE_PATH="$FROM_ARCHIVE"
  if [[ -z "$ARCHIVE_PATH" ]]; then
    echo "Buscando la última versión de VibeLoader en GitHub ($REPO)..."
    REL_JSON="$TMP_WORK/release.json"
    curl -fsSL -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/$REPO/releases/latest" -o "$REL_JSON"

    DOWNLOAD_URL="$(python3 -c '
import json, sys
rel = json.load(open(sys.argv[1], encoding="utf-8"))
want = sys.argv[2]
for a in rel.get("assets") or []:
    if a.get("name") == want:
        print(a["browser_download_url"])
        break
' "$REL_JSON" "$ASSET_NAME")"

    SUMS_URL="$(python3 -c '
import json, sys
rel = json.load(open(sys.argv[1], encoding="utf-8"))
for a in rel.get("assets") or []:
    if a.get("name") == "SHA256SUMS.txt":
        print(a["browser_download_url"])
        break
' "$REL_JSON")"

    if [[ -z "$DOWNLOAD_URL" ]]; then
      echo "No se encontró $ASSET_NAME en el último Release de $REPO." >&2
      exit 1
    fi
    if [[ -z "$SUMS_URL" ]]; then
      echo "No se encontró SHA256SUMS.txt en el Release; se cancela por seguridad." >&2
      exit 1
    fi

    ARCHIVE_PATH="$TMP_WORK/$ASSET_NAME"
    echo "Descargando $ASSET_NAME..."
    curl -fL --progress-bar "$DOWNLOAD_URL" -o "$ARCHIVE_PATH"
    curl -fsSL "$SUMS_URL" -o "$TMP_WORK/SHA256SUMS.txt"

    echo "Verificando integridad (SHA-256)..."
    (cd "$TMP_WORK" && grep -E "[ *]${ASSET_NAME}\$" SHA256SUMS.txt | sha256sum -c -)
  fi

  mkdir -p "$TMP_WORK/extract"
  tar -xzf "$ARCHIVE_PATH" -C "$TMP_WORK/extract"
  if [[ -x "$TMP_WORK/extract/VibeLoader/VibeLoader" ]]; then
    STAGED_DIR="$TMP_WORK/extract/VibeLoader"
  elif [[ -x "$TMP_WORK/extract/VibeLoader" ]]; then
    STAGED_DIR="$TMP_WORK/extract"
  else
    echo "El archivo no contiene el ejecutable VibeLoader." >&2
    exit 1
  fi
fi

mkdir -p "$APP_BASE" "$ICON_DIR" "$DESKTOP_DIR" "$BIN_DIR"
chmod +x "$STAGED_DIR/VibeLoader"

OLD_BACKUP=""
if [[ -d "$APP_DIR" ]]; then
  OLD_BACKUP="$APP_DIR.old.$$"
  mv "$APP_DIR" "$OLD_BACKUP"
fi
mv "$STAGED_DIR" "$APP_DIR"
[[ -n "$OLD_BACKUP" ]] && rm -rf "$OLD_BACKUP"

ln -sf "$APP_DIR/VibeLoader" "$BIN_DIR/vibeloader"

for ICON_SRC in "$APP_DIR/_internal/assets/icono.png" "$APP_DIR/assets/icono.png"; do
  if [[ -f "$ICON_SRC" ]]; then
    cp -f "$ICON_SRC" "$ICON_DIR/vibeloader.png"
    break
  fi
done

DESKTOP_FILE="$DESKTOP_DIR/vibeloader.desktop"
cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=VibeLoader
GenericName=Descargador y conversor de video
Comment=Descarga y convierte videos y música fácilmente
Exec=$APP_DIR/VibeLoader
Icon=vibeloader
Terminal=false
Categories=AudioVideo;Video;Audio;
StartupWMClass=vibeloader
EOF
chmod 644 "$DESKTOP_FILE"

if [[ "$MAKE_DESKTOP" -eq 1 ]] && command -v xdg-user-dir >/dev/null 2>&1; then
  USER_DESKTOP="$(xdg-user-dir DESKTOP || true)"
  if [[ -n "$USER_DESKTOP" && -d "$USER_DESKTOP" ]]; then
    cp -f "$DESKTOP_FILE" "$USER_DESKTOP/vibeloader.desktop"
    chmod +x "$USER_DESKTOP/vibeloader.desktop"
    echo "Acceso directo creado en: $USER_DESKTOP/vibeloader.desktop"
  fi
fi

if [[ "$SET_LIGHT" -eq 1 ]]; then
  CONF_DIR="$CONFIG_HOME/VibeLoader"
  CONF_FILE="$CONF_DIR/VibeLoader.conf"
  mkdir -p "$CONF_DIR"
  python3 - "$CONF_FILE" <<'PY'
import configparser, os, sys

path = sys.argv[1]
cp = configparser.RawConfigParser()
cp.optionxform = str
if os.path.exists(path):
    cp.read(path, encoding="utf-8")
if not cp.has_section("General"):
    cp.add_section("General")
cp.set("General", "theme_mode", "light")
cp.set("General", "last_view", "simple")
cp.set("General", "auto_update_ytdlp", "true")
cp.set("General", "auto_update_ffmpeg", "true")
cp.set("General", "auto_update_app", "true")
with open(path, "w", encoding="utf-8") as f:
    cp.write(f, space_around_delimiters=False)
PY
  echo "Tema Claro y actualizaciones automáticas configurados."
fi

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" 2>/dev/null || true

echo ""
echo "✅ VibeLoader instalado correctamente en: $APP_DIR"
echo "   Puedes abrirlo desde el Menú de Linux Mint buscando «VibeLoader»."
echo "   Al abrirlo por primera vez, pulsa «Instalar ffmpeg» para dejarlo listo."
