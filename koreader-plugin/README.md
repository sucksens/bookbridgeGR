# bookbridgeGR — plugin de KOReader

Plugin de KOReader que sincroniza con **Grimmory 3.7.0** a través del puente `bookbridgeGR` (manera B: API REST de Grimmory).

Es una **versión modificada** del plugin de KOReader de [BookOrbit](https://github.com/bookorbit/bookorbit), adaptada para hablar con el puente `bookbridgeGR` en lugar del servidor de BookOrbit. Conserva las rutas (`/api/v1/koreader/…`), cabeceras `x-auth-*`, nombres de campo y capacidades del original; los nombres propios de red se renombraron: cabeceras `x-bookorbit-*` → `x-bookbridgegr-*` y centinela `bookorbit-web` → `bookbridgegr-web`. El puente `bookbridgeGR` implementa esos nombres.

## Avisos legales y atribución

**Powered by BookOrbit**

Copyright (C) 2025-2026 neon.
Additional copyright is held by the respective BookOrbit contributors.
Original project: <https://github.com/bookorbit/bookorbit>

Licensed under the GNU Affero General Public License, version 3 only, with additional terms. This software is provided without warranty. You may redistribute and modify it under those terms.

This is a modified version of BookOrbit and is not an official BookOrbit release. Modified: 2026-12-23 (bookbridgeGR).

- Licencia y términos: `LICENSE`, `NOTICE` y `ADDITIONAL_TERMS.md` (también copiados dentro de `bookbridgegr.koplugin/`).
- Procedencia exacta y qué se importó del upstream: `UPSTREAM.md`.
- La misma atribución se muestra dentro del plugin en **Herramientas › bookbridgeGR › About & legal notices** y en **Ajustes › About & updates**, disponibles sin iniciar sesión.

## Instalación

1. Copia la carpeta `bookbridgegr.koplugin/` completa dentro de `koreader/plugins/` en el dispositivo (o en `<KO_HOME>/plugins/`), o usa el zip preconfigurado que genera el puente.
2. Reinicia KOReader. El icono aparece en la barra de menú y en **Herramientas › bookbridgeGR**.

En el entorno Docker de pruebas ya está montada en `/koreader-data/plugins/bookbridgegr.koplugin` (ver `../docs/entorno-local.md`).

## Inicio de sesión

En **Iniciar sesión** se pide la dirección del puente (`http://bridge:8080` dentro de Docker, la IP del PC para un Kindle en la LAN) y las credenciales KOReader que se crean en Grimmory (sección KOReader de los ajustes de dispositivo). El usuario y la clave (hash MD5) viajan en las cabeceras `x-auth-user` / `x-auth-key`.

## Estructura

- `bookbridgegr.koplugin/`: el plugin (91 módulos Lua renombrados desde BookOrbit, sprites, traducciones y recursos).
- `spec/`: 133 especificaciones (LuaJIT, sin busted) y ayudantes.
- `l10n/`: plantilla de traducción y utilidades.
- `tools/`: generador de sprites.
- `UPSTREAM.md`: procedencia y cómo traer cambios del proyecto original.

## Pruebas

Las especificaciones corren dentro de la imagen de KOReader (que trae LuaJIT 2.1):

```powershell
pwsh tools/koreader/run-specs.ps1
```

o, desde la raíz del repo:

```bash
docker run --rm \
  -v "$PWD/koreader-plugin:/work/koreader-plugin:ro" \
  -v "$PWD/tools/koreader/run-specs.sh:/run-specs.sh:ro" \
  -w /work bookbridgegr/koreader:dev sh /run-specs.sh
```

Estado actual: **133/133 en verde**.

## Botón Wi‑Fi de Inicio (v0.9.3)

El botón Wi‑Fi de Acceso rápido en Inicio tiene tres estados visuales: radio encendido con red (círculo relleno con color, icono blanco y etiqueta en negrita), radio encendido sin red (círculo relleno en gris medio, icono blanco y etiqueta en negrita) y radio apagado (círculo blanco delineado, icono `wifi-off` gris y etiqueta atenuada). La acción consulta `NetworkMgr:isWifiOn()` y alterna `toggleWifiOff`/`toggleWifiOn`; `BoardData.build` separa `wifi_on` de `connected` y el clúster de estado superior también refleja los tres estados. En Docker, `tools/koreader/start.sh` arranca KOReader como perfil Emulator (sin `KO_MULTIUSER`) para que el Wi‑Fi simulado se pueda apagar y encender desde noVNC.

## Rendimiento (v0.9.1, Lotes A y B sin pérdida funcional)

El plugin está en la versión **0.9.3** (el puente sigue en 0.9.0).

- **Persistencia runtime:** `bookbridgegr_runtime.lua` mueve `last_sync`, `last_error`, `last_highlight_sync`, `activity_log` y `catalog_dashboard_cache` fuera de `settings.reader.lua` a dos archivos atómicos (`bookbridgegr_runtime.lua` y `bookbridgegr_dashboard_cache.lua`), con migración única y la misma API `settings.campo` mediante metatabla. `persistSetting` y los cambios de cuenta limpian/escriben el almacén que corresponde.
- **Estado de sync sin reescrituras vanas:** `bookbridgegr_state.lua` y `bookbridgegr_state_manager.lua` comparan contra la última generación persistida; un `flush()` sin cambios no escribe ni publica generación, mientras las mutaciones directas de tablas y los acks siguen persistiendo antes de confirmar.
- **Outbox indexado:** `bookbridgegr_lifecycle_outbox.lua` mantiene listado y metadatos en memoria, actualiza el índice en `publish/acknowledge/prune/removeEntry` y revalida la firma del archivo para detectar corrupción o cambios externos.
- **Peticiones agrupadas:** `bookbridgegr_request_batch.lua` y `bookbridgegr_api.lua:runBatch/requestBatch` ejecutan en un solo subproceso las peticiones del dashboard (cuerpo + estantes + nombres), búsqueda global (capacidades + autores + series + libros), estanterías, serie paginada y detalle (preferencia de entrega + ficha). Si `fetch` está reemplazado (pruebas/observadores), se conserva el contrato por petición.
- **Caché de entrega:** `bookbridgeGRApi:getDeliverySettings`/`setDeliverySettings` cachean por cliente/TTL (300 s, clave cuenta+dispositivo) y propagan la caché a través del fork; `Delivery` conserva su semántica y los clientes falsos de las pruebas no cambian.

Pendientes de rendimiento (Lotes C–E del plan): MD5/sesiones SQLite/lotes offline, tablero incremental y cachés LRU, y hashing/índices de anotaciones.

## Diferencias con el plugin original

- Identidad renombrada a `bookbridgeGR` (carpeta, módulos `bookbridgegr_*`, ajustes, estado local y textos visibles).
- Página de avisos legales y atribución (exigida por la licencia).
- El resto del contrato de red y de la lógica de sincronización se mantiene; ver `UPSTREAM.md`.
