#!/bin/sh
# -*- sh -*-
# Validado el 2026-12-23 (ver el Dockerfile de esta carpeta).
#
# Arranca Xvfb (pantalla virtual), x11vnc y noVNC, y luego KOReader en bucle:
# cuando se sale de KOReader vuelve a arrancar, que es lo que se quiere tras
# cambiar el plugin. Para parar el contenedor: docker compose stop koreader.

set -eu

: "${KO_HOME:=/koreader-data}"
: "${SCREEN_W:=1280}"
: "${SCREEN_H:=1720}"
: "${DISPLAY:=:99}"
export KO_HOME DISPLAY
# Sin tarjeta de sonido ni Wayland dentro del contenedor.
export SDL_VIDEODRIVER=x11 SDL_AUDIODRIVER=dummy

mkdir -p "${KO_HOME}"

# Un docker stop/start conserva /tmp del contenedor: el bloqueo de Xvfb de la
# ejecución anterior impediría abrir el display :99 y KOReader fallaría al arrancar.
rm -f "/tmp/.X${DISPLAY#:}-lock" "/tmp/.X11-unix/X${DISPLAY#:}" 2>/dev/null || true

Xvfb "${DISPLAY}" -screen 0 "${SCREEN_W}x${SCREEN_H}x24" -nolisten tcp &
sleep 1
fluxbox -display "${DISPLAY}" >/dev/null 2>&1 &
x11vnc -display "${DISPLAY}" -forever -shared -nopw -listen 0.0.0.0 -rfbport 5900 >/dev/null 2>&1 &
websockify --web=/usr/share/novnc 0.0.0.0:6080 localhost:5900 >/dev/null 2>&1 &

echo "KOReader arrancando. Pantalla remota en http://localhost:6080/vnc.html"

# /opt/koreader/AppRun (koreader.sh) exporta KO_MULTIUSER=1 y KOReader elige el
# perfil Desktop: hasWifiToggle=no y turnOffWifi vacío, así que el botón de
# Wi-Fi no puede apagar el radio. Se lanza reader.lua directamente para que
# corra como Emulator, con Wi-Fi y suspensión simulados (docs/entorno-local.md).
unset KO_MULTIUSER APPIMAGE FLATPAK UBUNTU_APPLICATION_ISOLATION
export LC_ALL=en_US.UTF-8
cd /opt/koreader/usr/lib/koreader
while true; do
    ./reader.lua || echo "KOReader terminó con código $?"
    echo "Reiniciando KOReader en 2 segundos…"
    sleep 2
done
