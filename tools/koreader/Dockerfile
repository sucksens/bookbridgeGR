# Validada el 2026-12-23: la imagen construye y KOReader arranca.
#
# KOReader oficial (AppImage de Linux, extraída) + Xvfb + x11vnc + noVNC.
# Se ve y se maneja desde el navegador en http://localhost:6080
#
# Por qué el AppImage extraído: se lanza reader.lua directamente en lugar de
# AppRun. AppRun (koreader.sh) exporta KO_MULTIUSER=1 y eso hace que KOReader
# elija el perfil «Desktop» (hasWifiToggle=no, sin interruptor de Wi-Fi real ni
# simulado). Sin KO_MULTIUSER y sin APPIMAGE, arranca con el perfil «Emulator»
# (frontend/device/sdl/device.lua de KOReader): pantalla de tinta electrónica,
# interruptor de Wi-Fi simulado y suspensión simulada. Es justo lo que hace
# falta para probar la lógica de ciclo de vida del plugin.
#
# Comprobado: perfil Emulator; SDL3 sobre X11; luajit en
# /opt/koreader/usr/lib/koreader/luajit (LuaJIT 2.1); las especificaciones del
# plugin pasan dentro; tamaño 1,09 GB. El log muestra un aviso
# «mount: /sys/kernel/debug: permission denied» que no afecta al arranque.

FROM ubuntu:24.04

ARG KOREADER_URL=https://github.com/koreader/koreader/releases/download/v2026.07.1/koreader-v2026.07.1-x86_64.AppImage
# Rellénalo con el sha256 del AppImage para fijar la descarga.
ARG KOREADER_SHA256=

ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8

RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb x11vnc novnc websockify fluxbox xauth \
        libgl1 libegl1 libglx-mesa0 libgl1-mesa-dri \
        libx11-6 libxcb1 libxau6 libxdmcp6 libxext6 libxrender1 libxi6 \
        libxrandr2 libxcursor1 libxinerama1 libxss1 libxkbcommon0 \
        libwayland-client0 libbsd0 libdrm2 libgbm1 libdbus-1-3 \
        libasound2t64 libfontconfig1 fontconfig fonts-dejavu-core fonts-liberation \
        ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

# --appimage-extract lo gestiona el propio runtime del AppImage: no necesita FUSE.
RUN cd /opt \
    && curl -fsSL -o koreader.AppImage "${KOREADER_URL}" \
    && chmod +x koreader.AppImage \
    && if [ -n "${KOREADER_SHA256}" ]; then echo "${KOREADER_SHA256}  koreader.AppImage" | sha256sum -c -; fi \
    && ./koreader.AppImage --appimage-extract > /dev/null \
    && mv squashfs-root koreader \
    && rm koreader.AppImage

COPY start.sh /usr/local/bin/start-koreader.sh
RUN chmod +x /usr/local/bin/start-koreader.sh

EXPOSE 6080

CMD ["/usr/local/bin/start-koreader.sh"]
