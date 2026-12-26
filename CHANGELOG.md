# Changelog — bookbridgeGR

Todos los cambios relevantes del proyecto. Las versiones siguen el esquema `v0.x.y` y se marcan con etiquetas anotadas en Git.

> Nota: hasta **v0.9.1** no existía un archivo `CHANGELOG.md`. El historial anterior se reconstruyó a partir de `PLAN.md`, `docs/entorno-local.md`, los README y las etiquetas del repositorio.

## [v0.9.3] — 2026-12-26

### Plugin de KOReader — botón Wi‑Fi de tres estados

- El botón de Wi‑Fi de Acceso rápido en Inicio distingue tres estados: radio encendido con red (círculo relleno con color, icono blanco y etiqueta en negrita), radio encendido sin red (círculo relleno en gris medio, icono blanco y etiqueta en negrita) y radio apagado (círculo blanco delineado, icono `wifi-off` gris y etiqueta atenuada).
- Los datos del tablero separan `wifi_on` (`NetworkMgr:isWifiOn`) de `connected` (`NetworkMgr:isConnected`) y ambos entran en su huella; el clúster de estado superior también muestra los tres estados. El toque usa `toggleWifiOff` o `toggleWifiOn` según el radio esté encendido o apagado.
- Pruebas: **133/133** especificaciones del plugin (nuevas pruebas de los tres estilos, del estado sin red y del apagado/encendido en `boardToggleWifi`) y **66/66** pruebas del puente.

### Entorno de pruebas KOReader en Docker

- `tools/koreader/start.sh` lanza `reader.lua` directamente sin `KO_MULTIUSER` (que `AppRun`/`koreader.sh` exportaba y hacía arrancar el perfil Desktop, sin interruptor de Wi‑Fi). El contenedor arranca ahora con perfil Emulator, con Wi‑Fi y suspensión simulados, y el botón Wi‑Fi de Inicio apaga y vuelve a encender el radio desde noVNC.
- Validado en KOReader Docker/VNC: al pulsar Wi‑Fi el botón pasa a `wifi-off` y aparece «Sin conexión»; al pulsarlo de nuevo vuelve al estado conectado.

## [v0.9.2] — 2026-12-23

### Plugin de KOReader — corregido

- El dashboard vuelve a resolver `boardSources()` en el proceso principal antes de abrir el subproceso de peticiones agrupadas. Llamar a `Screen`/`Device` desde el proceso hijo hacía fallar la carga del dashboard en dispositivos reales y el plugin la reportaba como pérdida de conexión.

### Puente

- El servidor HTTP amplía su timeout de conexión inactiva a 120 s (mayor que el keep-alive de Cloudflare Tunnel) para evitar cierres prematuros de conexiones reutilizadas.
- Las bibliotecas que contienen algún audiolibro se excluyen por completo del cliente KOReader (catálogo, tablero, manifiesto, descargas, medios, acciones, índice hash y sesiones por libro); configurable con `BRIDGE_SKIP_AUDIOBOOK_LIBRARIES` (`1` por defecto).

## [v0.9.1] — 2026-12-23

### Plugin de KOReader — Lotes A y B de rendimiento (sin pérdida funcional)

- **Persistencia runtime:** `last_sync`, `last_error`, `last_highlight_sync`, `activity_log` y `catalog_dashboard_cache` salen de `settings.reader.lua` a `bookbridgegr_runtime.lua` y `bookbridgegr_dashboard_cache.lua`, con escritura atómica, migración única y acceso transparente mediante `settings.campo`. Los ajustes de usuario siguen en KOReader; los cambios de cuenta limpian y persisten la caché.
- **Estado de sync:** `bookbridgegr_state` y `bookbridgegr_state_manager` comparan contra la última generación persistida; un `flush()` sin cambios no escribe ni publica generación. Los acks siguen persistiendo antes de confirmarse.
- **Outbox:** índice en memoria de listado y metadatos, actualizado al publicar, acusar, podar y borrar entradas, con revalidación por firma de archivo ante cambios externos.
- **Peticiones agrupadas:** un solo subproceso/fetch para dashboard (cuerpo + estantes + nombres), búsqueda global (capacidades + autores + series + libros), estanterías, serie paginada y detalle (preferencia de entrega + ficha). `bookbridgeGRApi:runBatch` / `requestBatch` añadidos; si `fetch` está reemplazado se conserva el contrato por petición.
- **Caché de entrega:** `bookbridgeGRApi:getDeliverySettings` / `setDeliverySettings` cachean por cliente con TTL de 300 s y clave cuenta + dispositivo, propagando la caché a través del fork.
- **Pruebas:** 132/132 especificaciones del plugin (4 nuevas) y 62/62 pruebas del puente.
- **Validación en vivo (KOReader Docker):** migración de `settings.reader.lua` de 66 867 a 19 908 B, creación de los archivos runtime y arranque sin `crash.log`.

## [v0.9.0] — 2026-12-23

### Puente — F6 endurecimiento

- Reintentos acotados para métodos idempotentes (429/5xx/408/transporte) con retroceso y `Retry-After`; sin reintentar POST de creación ni login/refresh.
- Cola durable de sesiones de lectura con intentos, próxima fecha, último error, descarte de fallos permanentes y reconciliación contra Grimmory.
- Caché de catálogo por TTL con invalidación en escrituras; índice hash con single-flight y stale-if-error.
- Copias de seguridad SQLite automáticas y CLI `python -m bridge.backup`; `/healthz` con estado de cola y backup; servidor HTTP endurecido con timeouts, límites y parada ordenada.

## [v0.8.1] — 2026-12-23

### Corregido

- Historial por libro de `yearAgo`: pagina `reading-sessions/book/{id}` con `size=100` y recorre todas las páginas para no reducir el cálculo a un solo día.

## [v0.8.0] — 2026-12-23

### Ampliación del tablero

- Zona horaria desde `TZ` en `.env`, compartida con Grimmory.
- `highlightOfTheDay` (solo subrayados con texto), `readingYear` (371 días), `yearAgo` y `achievements: false`.
- Magic shelves en `/api/magic-shelves`, página `/settings/koreader` con `GRIMMORY_PUBLIC_URL`.
- Documentado el plan pendiente de formatos alternativos y PDF en `docs/plan-formatos-y-pdf.md`.

## [v0.7.2] — 2026-12-23

### Plugin

- Los SmartScopes se muestran como **Magic shelves** en la interfaz, con traducciones; los identificadores de red (`smart-scopes`, `smartScopeId`, `smartScopes`) no cambian.

## [v0.7.1] — 2026-12-23

### Corregido

- Cursor del manifiesto ligado a la consulta y su instantánea, y solo archivo primario descargable.

## [v0.7.0] — 2026-12-23

### Puente — F5

- Manifiesto paginado por cursor para descargas masivas.
- Tablero completo (`dashboard`, `discover`, `sections`), estadísticas de lectura y acciones del catálogo.

## [v0.6.0] — 2026-12-23

### Puente — F4

- Catálogo completo: raíz, listas con orden/filtros/búsqueda, autores, series, estanterías, `books/device`, ficha, miniaturas/fotos, descargas y cambios de estado/valoración.

## [v0.5.2] — 2026-12-23

### Decisión

- La pestaña **Notes** de Grimmory (`book-notes`) queda reservada para notas/reseñas personales; subrayados, notas y marcadores viven en **Notebook**.

## [v0.5.1] — 2026-12-23

### Cambiado y revertido en v0.5.2

- Se probó espejar notas de subrayados en `book-notes`; se revirtió para respetar la separación Notes/Notebook.

## [v0.5.0] — 2026-12-23

### Puente — F3

- Sesiones de lectura desde `page-stats`, conversor xpointer ↔ CFI validado con crengine, intercambio bidireccional de subrayados y marcadores con acuses y capacidades.

## [v0.4.3] — 2026-12-23

### Corregido

- Invalidación de la caché de actualización al cambiar la versión instalada del plugin.

## [v0.4.2] — 2026-12-23

### Corregido

- Versión del plugin `bookbridgeGR` propia en lugar de la `2.7.0` heredada.

## [v0.4.1] — 2026-12-23

### Entorno

- KOReader abre en `/books` y guía de prueba de sincronización; limpieza del bloqueo de Xvfb al reiniciar.

## [v0.4.0] — 2026-12-23

### Puente — F2

- Enlace de cuenta, cliente de Grimmory, progreso, estado/valoración, emparejamiento por índice hash y servidor HTTP con autenticación KOReader.

## [v0.3.1] — 2026-12-23

### Plugin

- Cabeceras y centinela de red renombrados a `x-bookbridgegr-*` y `bookbridgegr-web`.

## [v0.3.0] — 2026-12-23

### Plugin — F1

- Bifurcación y renombrado de BookOrbit a `bookbridgeGR`, avisos legales y atribución, 128 especificaciones LuaJIT y carga en KOReader.

## [v0.2.0] — 2026-12-23

### Entorno — F0

- Docker Compose local con Grimmory 3.7.0, MariaDB, puente y KOReader en noVNC.

## [v0.1.0] — 2026-12-23

### Inicio

- Plan de implementación e investigación de partida; convenciones de commits y etiquetas.
