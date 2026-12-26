# Puente bookbridgeGR (F2–F5)

Servicio externo que implementa el contrato HTTP del plugin `bookbridgeGR` y lo traduce a la API REST de **Grimmory 3.7.0** (manera B: no escribe en la base de datos). Python 3.13, solo biblioteca estándar.

## Arranque con Docker Compose

```bash
docker compose --profile bridge up -d --build
```

- Página de enlace: <http://localhost:8080/> (enlaza la cuenta de Grimmory y las credenciales KOReader). En `/settings/koreader` hay una página breve (destino del QR de la pantalla de login del plugin) que enlaza a Settings › KOReader de Grimmory.
- Salud: `/healthz` (`ok`, `linked`, `pendingSessions`, `deadSessions`, `lastBackupAt`; responde 503 si el registro SQLite no responde).
- Datos persistentes: volumen `bridge-data` (`/data/bridge.sqlite3`); copias automáticas en `/data/backups`.
- La biblioteca de pruebas se monta en `/books:ro` para el conversor de posiciones; si un EPUB no está ahí, se descarga por API y se cachea en memoria. Solo se leen rutas reales dentro de `BRIDGE_BOOKS_DIR` (`/books`).
- Variables: `GRIMMORY_BASE_URL` (por defecto `http://grimmory:6060`), `GRIMMORY_PUBLIC_URL` (dirección de Grimmory que abre el QR; si falta, la del enlace), `TZ` (zona horaria de las estadísticas y del tablero; por defecto `Etc/UTC`), `BRIDGE_DATA_DIR`, `BRIDGE_SECRET`, `BRIDGE_PORT`, `BRIDGE_PLUGIN_DIR`, `BRIDGE_INDEX_TTL`, `BRIDGE_INDEX_REFETCH_MIN`, `BRIDGE_WANT_TO_READ_SHELF` (nombre de la estantería para «Quiero leer», por defecto `Quiero leer`), `BRIDGE_SKIP_AUDIOBOOK_LIBRARIES` (por defecto `1`: oculta por completo las bibliotecas que contengan algún audiolibro; `0` lo desactiva) y las de endurecimiento de abajo.

En local sin Docker (desde la raíz del repo):

```bash
python -m bridge
```

## Qué implementa

Bajo `/api/v1/koreader`, con `x-auth-user` / `x-auth-key` (usuario KOReader y MD5 de su contraseña):

| Endpoint | Comportamiento |
|---|---|
| `GET /users/auth` | Valida las credenciales KOReader guardadas en el enlace |
| `GET /syncs/progress/{hash}` | Progreso nativo de Grimmory (`GET /api/koreader/syncs/progress/{hash}`) |
| `PUT /syncs/progress` | Reenvía a `PUT /api/koreader/syncs/progress`: Grimmory guarda el xpointer, convierte a CFI y actualiza estado |
| `POST /plugin/match-check` | Índice `current_hash` → libro/archivo/tipo construido por API con peticiones `Range` (opción B3); `positionCompatible` es `false` para libros que no son EPUB; devuelve `libraryVersion` |
| `GET /plugin/version` | `serverVersion` (`0.9.0`), `pluginVersion` (`0.9.3`, leído de `main.lua`) y `capabilities` (`bookStateEditTimes`, `sidecarState`, `annotationPendingBooks`, `bookmarkSync`, `catalogListsV2`, `catalogPublishedSort`, `catalogBooksQuery`, `catalogDeviceBooks`, `catalogBulkManifest`, `catalogDashboardSections`) |
| `GET /plugin/package` | Zip de `bookbridgegr.koplugin` (`main.lua` bajo `bookbridgegr.koplugin/`) |
| `POST /plugin/page-stats` | Eventos por página → sesiones de lectura en Grimmory (`POST /api/v1/reading-sessions`) |
| `POST /plugin/annotations/exchange` | Subida de subrayados locales, detección de borrados por `keys` y entrega de cambios de Grimmory (`toApply.add/edit/delete`) |
| `POST /plugin/annotations/exchange-ack` | Acuses de aplicación/borrado: solo un acuse `applied` + `verified` confirma la entrega; adopta posiciones corregidas |
| `POST /plugin/annotations/pending` | Hashes con cambios pendientes (enlaces sin confirmar, por borrar, o distintos en Grimmory) |
| `POST /plugin/bookmarks/exchange` | Intercambio bidireccional de marcadores de posición (dogears) |
| `POST /plugin/bookmarks/exchange-ack` | Acuses de marcadores; adopta la clave local (`md5(datetime|pos)`) que envía el dispositivo |
| `POST /plugin/book-states` | Estado y valoración en ambos sentidos, regla de conflicto por fecha; `reviewNoteSet: false` |
| `POST /plugin/progress` | Progreso masivo (lotes de 100 del barrido) |
| `POST /plugin/sweeps` | Registra el resumen y devuelve `libraryVersion` |
| `GET /plugin/catalog/root` | Menú del catálogo: `continue-reading`, `recent`, `all-books`, `authors`, `series`, `shelves` |
| `GET /plugin/catalog/books` | Lista paginada de libros con orden, filtros, búsqueda, `ids`, `offset` y `buckets` A–Z |
| `POST /plugin/catalog/books/query` | Igual que la lista, aceptando `excludeIds` («No está en este dispositivo») |
| `POST /plugin/catalog/books/device` | Entradas enriquecidas de los libros en el dispositivo (`ids` ≤ 200) y lista de estanterías |
| `GET /plugin/catalog/sections/{section}` | Secciones `authors`, `series`, `libraries`, `collections` (estanterías de Grimmory), `smart-scopes` (magic shelves de Grimmory) |
| `GET /plugin/catalog/books/{id}` | Ficha completa con géneros, etiquetas, descripción, serie, relacionados, colecciones y archivos (`sizeBytes`, `fileHash`, `devicePath`) |
| `GET /plugin/catalog/files/{id}/download` | Descarga el archivo primario desde Grimmory con `Content-Length` exacto y cabecera `x-bookbridgegr-file-hash` (MD5 parcial) |
| `GET /plugin/catalog/books/{id}/thumbnail` | Miniatura JPEG proxeada de `/api/v1/media/book/{id}/thumbnail` |
| `GET /plugin/catalog/authors/{id}/photo` | Foto del autor proxeada de `/api/v1/media/author/{id}/photo` |
| `PUT /plugin/catalog/books/{id}/read-status` | Cambia el estado de lectura en Grimmory y devuelve `{"readStatus": ...}`; `want_to_read` usa la estantería `BRIDGE_WANT_TO_READ_SHELF` |
| `PUT /plugin/catalog/books/{id}/rating` | Fija o borra (`null`) la valoración personal en Grimmory y devuelve `{"rating": ...}` |
| `GET /plugin/catalog/manifest` | Manifiesto paginado por cursor de libros+archivos para la descarga masiva (`items`, `hasNext`, `nextCursor`, `manifestVersion`, `restartRequired`) |
| `GET /plugin/catalog/dashboard` | Cuerpo del tablero: lectura en curso, terminados del año, descubrimiento, contadores, bibliotecas, racha, highlight del día, año de lectura y «hace un año» (`achievements: false`) |
| `GET /plugin/catalog/dashboard/discover` | Lista aleatoria de libros para el estante Discover |
| `GET /plugin/catalog/dashboard/sections/{type}` | Estantes `want-to-read` y `up-next-in-series` (`{section: {type, books}}`); otro tipo responde 404 |

Cualquier otra ruta responde 404 (el plugin degrada lo que no anuncia). No se anuncia `annotationExchangeLongText`: el texto y la nota se recortan a 5000 caracteres (límite de Grimmory), el capítulo a 500 y el título de marcador a 255.

### Enlace de cuenta

`POST /link` (formulario de la página web) hace login en Grimmory, crea/actualiza las credenciales KOReader de la cuenta (`PUT /api/v1/koreader-users/me`, `PATCH .../sync?enabled=true`), guarda el refresh token cifrado (XOR con flujo HMAC-SHA256 + etiqueta, clave `BRIDGE_SECRET`) y descarta la contraseña. El access token vive en memoria y se renueva con el refresh token rotado en exclusión mutua. Desenlazar borra el registro local (índice, estados, enlaces y estadísticas).

### Sesiones de lectura (`page-stats`)

- Cada evento se deduplica por clave natural `(book_id, device_id, startTime, page, totalPages)`: reenviar un lote (reintentos, solapes del límite de 500) no duplica nada. El puente responde `watermark` = mayor `startTime` recibido por libro.
- Los eventos nuevos se agrupan por `device_id`: se abre sesión nueva cuando el hueco entre eventos supera **300 s**; la duración es la suma de duraciones y el fin es el inicio del último evento más su duración.
- Se descartan sesiones de menos de **30 s**. Se descartan también los eventos sueltos que no llegan a sesión.
- Progreso inicial/final = `page / totalPages * 100` con dos decimales; `startLocation`/`endLocation` = `page N of T`.
- Las sesiones se envían a `POST /api/v1/reading-sessions`: primero un intento síncrono acotado (25 sesiones) y si Grimmory falla quedan `posted=0` en una cola durable que drena el trabajador de mantenimiento con retroceso exponencial (15 s → 1 h); errores permanentes (400/404/409/422) pasan a `posted=2` (descartadas). Ante un reintento ambiguo se comprueba antes `GET /api/v1/reading-sessions/book/{id}` para no duplicar. El `watermark` solo avanza tras registrar los eventos en SQLite (aunque la sesión quede pendiente de envío).

### Conversor xpointer ↔ CFI (`epubcfi.py`)

- Port en Python de la lógica de Grimmory 3.7.0 (`CfiConverter`/`CfiParser`/`EpubCfiService`, AGPL-3.0) con `xml.etree.ElementTree` en lugar de jsoup.
- Lee el EPUB por `META-INF/container.xml` → OPF → spine y carga solo el documento XHTML necesario (con caché por libro).
- **Índices por hermanos** en cada segmento (`/body/div[2]/p[3]` = tercer `p` hijo del segundo `div`), como interpreta crengine en KOReader; validado contra KOReader real en Docker. (El `locateXPointerElement` de Grimmory busca el último segmento indexado de forma global, lo que falla con `p[N]` anidados; aquí no se replica ese defecto.)
- CFI de punto: `epubcfi(/6/<spine>!/4/...:offset)`. CFI de rango estándar de tres tramos: `epubcfi(/6/<spine>!/4/...,/...:inicio,/...:fin)`; al leer se acepta también la forma heredada de dos tramos.
- Los estilos y colores de los subrayados no afectan al CFI. Si el EPUB no se puede leer o el libro no es EPUB, el intercambio responde `positionIncompatible` para ese hash (el libro sigue sincronizando progreso).

### Subrayados (`annotations`)

- Identidad del dispositivo: `md5(datetime | pos0)`. La tabla `note_link` guarda por libro y clave: `server_id`, `cfi`, posiciones xpointer conocidas por el dispositivo, campos visibles, `acked_sig`, `pending_sig` y `deleted` (0 activo, 1 borrado pendiente de entregar, 2 túmulo).
- **Subida**: cada cambio se convierte a CFI; si el enlace no existe se crea la anotación en Grimmory (`POST /api/v1/annotations`). Si existe en la misma posición y texto se actualiza color/estilo/nota (`PUT`); si cambian posición o texto se borra y se recrea (Grimmory no permite editar `cfi`/`text`). Grimmory no permite cambiar `chapterTitle` por `PUT`, así que se conserva el capítulo guardado al crear. Un 409 por CFI duplicado reemplaza la anotación anterior. Los colores se normalizan a `#RRGGBB` (por defecto `#FFFF00`) y los estilos `lighten→highlight`, `underscore→underline`, `strikeout→strikethrough`, `invert→highlight`.
- **Borrados del dispositivo**: con `keysComplete: true` y `sidecarState != "new"`, todo enlace confirmado cuya clave no esté en `keys` se borra en Grimmory y queda como túmulo. `sidecarState: "new"` (sidecar recién creado) nunca borra. Un túmulo impide resucitar una anotación si se reenvía una subida vieja.
- **Bajada**: las anotaciones de Grimmory sin enlace se convierten CFI → xpointer y se envían como `add` (con `datetime` derivado de `createdAt`); las que cambiaron respecto a `acked_sig` se envían como `edit`; las desaparecidas de Grimmory se envían como `delete` (se reenvían hasta acuse). Los campos viajan como `drawer`, `color`, `text`, `note` (si no está vacía), `chapter` (si no está vacía), `posFormat: "xpointer"`, `pos0`, `pos1`.
- **Acuses**: solo `status: "applied"` con `verified: true` confirma la entrega. Un sidecar cerrado aplica sin verificar (`verified: false`), así que el puente lo sigue reenviando hasta que el libro se abre y se verifica. El acuse con posición corregida actualiza `pos0`/`pos1` y recoloca el enlace a la nueva clave `md5(datetime | pos0)`.
- **Pendientes** (`annotations/pending`): para cada hash EPUB consulta anotaciones y marcadores de Grimmory; devuelve el hash si hay enlaces sin confirmar, borrados pendientes o cualquier diferencia entre Grimmory y lo último confirmado por el dispositivo.
- **Pestaña Notes del detalle del libro**: Grimmory 3.7.0 la respalda con `/api/v1/book-notes` (notas libres con título y contenido). El puente **no la toca**: queda reservada para notas o reseñas personales del libro escritas desde Grimmory. Los subrayados y marcadores viven en `/api/v1/annotations` y `/api/v1/bookmarks`, que es lo que muestra **Notebook**.

### Marcadores (`bookmarks`)

- Misma estructura de enlaces y túmulos, con identidad `md5(datetime | pos)` (el plugin sube el conjunto completo de dogears en cada cambio, no un delta por marca de agua).
- Título en Grimmory = nota del usuario si existe; si no, capítulo; si no, `page N` o `bookmark` (máx. 255). Al bajar, el plugin muestra el título como nota salvo que coincida con el capítulo.
- Subida: `POST` si es nuevo; `PUT` del título si cambia en la misma posición; borrar y recrear si cambia la posición.
- Bajada: `toApply.add` (`serverId`, `pos`, `title`) para nuevos o con título cambiado; `toApply.delete` (`serverId`, `key`, `datetime`) para los borrados en Grimmory.
- Acuse: adopta la identidad local que manda el dispositivo (`key`, `datetime`, `pos`), porque al crear un dogear KOReader le pone su propia hora; sin esa adopción la siguiente lista de claves del dispositivo parecería un borrado.

### Estado y valoración

- `reading` ↔ `READING`/`RE_READING`/`PARTIALLY_READ`; `complete` ↔ `READ`; `abandoned` ↔ `PAUSED`/`ABANDONED`.
- Gana el cambio más reciente por fecha (`YYYY-MM-DD` UTC; los `*EditedAt` en epoch se convierten a fecha). Empate del mismo día: se queda el servidor, salvo `complete` o `abandoned` del dispositivo frente a `reading` del servidor. Borrar valoración (`ratingCleared`) sigue la misma regla.
- Los cambios hechos en la web se detectan releyendo el libro (`GET /api/v1/books/{id}`); la fecha de modificación del lado web no la expone la API, así que se registra el día en que el puente lo detecta.
- Limitación conocida: las reseñas personales no tienen equivalente en Grimmory (`reviewNoteSet: false`).

### Catálogo (`catalog`, F4)

- **Listas**: el puente lee la biblioteca de Grimmory (`/api/v1/books/page` paginado), la mapea al vocabulario del plugin y hace en Python filtros, orden, búsqueda (`q` en título, autor, serie, ISBN, editorial y categorías), `ids`, `excludeIds`, paginación (`page` 1-based u `offset` 0-based) y `buckets` A–Z (índices 0-based sobre la lista completa ordenada). Las capacidades `catalogListsV2`, `catalogPublishedSort`, `catalogBooksQuery` y `catalogDeviceBooks` están anunciadas.
- **Estados de lectura**: `UNSET/UNREAD→unread`, `READING/PARTIALLY_READ→reading`, `RE_READING→rereading`, `READ→read`, `PAUSED→on_hold`, `ABANDONED/WONT_READ→abandoned`. Filtros `unread`/`reading`/`finished` agrupan por cubos: `reading` incluye `on_hold` y `rereading`; `finished` incluye `read`, `skimmed` y `abandoned`.
- **«Quiero leer» (`want_to_read`)**: se guarda como pertenencia a la estantería de Grimmory indicada por `BRIDGE_WANT_TO_READ_SHELF` (`Quiero leer` por defecto, se crea al primer uso). Se muestra como `want_to_read` mientras el estado de Grimmory sea `UNSET`/`UNREAD`; poner otro estado la quita de la estantería. `reading`, `on_hold`, `read`, `abandoned` y `unread` se mapean a `READING`, `PAUSED`, `READ`, `ABANDONED` y `UNSET`.
- **Secciones**: `authors` y `series` se construyen desde los metadatos de los libros y la lista de autores de Grimmory (`/api/v1/authors`, con `authorId` y `hasPhoto` para las fotos); `seriesId` es un entero sintético estable derivado del nombre de la serie. `libraries`, `collections` (estanterías `/api/v1/shelves`) y `smart-scopes` (las magic shelves de Grimmory: filtros guardados que se crean en su web, listadas por `/api/magic-shelves` con `fallback` a `/api/v1/app/shelves/magic`; sus libros se leen de la ruta de la app) son estanterías de Grimmory. En la interfaz del plugin la sección se llama **Magic shelves**; los identificadores de red (`smart-scopes`, `smartScopeId`, `smartScopes`) se conservan por el contrato heredado. Se soportan `q`, `size`, `page`/`offset`, `sort=name|name_desc|books`, `filter=reading|finished` y `buckets`.
- **Ficha**: los campos de la ficha del plugin se derivan de `/api/v1/books/{id}?withDescription=true`. `files` describe el archivo primario descargable (`id`, `format`, `role`, `sizeBytes` exacto de `HEAD /content`, `fileHash` del índice B3, `devicePath`, `sourceSizeBytes`); los formatos alternativos de Grimmory siguen en `formats` pero no se listan como archivos porque el puente aún no sirve su descarga. `relatedSections` incluye `series` y `author`; `seriesMembers` va ordenado por índice de serie. Sin variantes de entrega (`readAloudDelivery*` no se anuncian).
- **Descargas y miniaturas**: descarga y media se proxean desde Grimmory. La descarga responde 200 con el cuerpo exacto, `Content-Length` exacto y `x-bookbridgegr-file-hash` calculado sobre el archivo; miniaturas y fotos de autor exigen `Content-Type: image/*` y 200. Se anuncian `catalogBulkManifest` y `catalogDashboardSections`: la descarga masiva usa `/catalog/manifest` y el catálogo abre el tablero (`/catalog/dashboard`).
- **Manifiesto (`catalog/manifest`, F5)**: cursor opaco (base64 de versión, offset, firma canónica de la consulta —filtros e `ids` ordenados— y huella de la lista ordenada de ids). Si cambia `libraryVersion`, la consulta o la instantánea de resultados, o el cursor no es válido (incluidos los de la versión anterior sin firma), responde 200 con `restartRequired: true` e `items: []` para que el plugin reinicie la enumeración; nunca lo devuelve sin cursor. Acepta `size` (hasta 500), `ids`, los filtros de `/catalog/books` y `q`; ignora `sort`/`order`/`page`/`offset` y ordena siempre por título plegado e id. Cada libro trae `files` con el archivo primario (`id`, `format`, `role`, `sizeBytes` exacto, `fileHash`, `devicePath`), que es el único que la descarga puede servir. La descarga masiva del plugin ya no cae a la enumeración con ficha por libro; la consulta de tamaños de libros en espera usa el mismo endpoint con `ids`.
- **Tablero (`dashboard`, F5 + v0.8.0)**: `continueReading` (estado `reading`/`rereading`/`on_hold`, por `lastReadTime`), `finishedThisYear` (estado `read`/`skimmed` con fecha de fin del año en la zona `TZ`), `discover` (muestra aleatoria), `totalBooks`/`bookCount`, `browseCounts` (`series`, `authors`, `collections`, `smartScopes`, `libraries`, `inProgress`), `libraries`, `displayName` (`/api/v1/users/me`), `generatedAt`, `readingStreak` (`/api/v1/stats/reading/days?year=&tz=`, con ceros si falla) y `achievements: false` (el widget muestra «Achievements are off»). `/dashboard/discover` devuelve `{discover: [...]}`. `/dashboard/sections/want-to-read` devuelve los libros en `want_to_read`; `up-next-in-series` devuelve, por serie ya empezada, el libro en lectura o el siguiente no terminado (máx. 12).
  ### Biblioteca del cliente

- **Filtro de bibliotecas con audiolibros:** si una biblioteca de Grimmory contiene algún libro con archivo de audio (principal o alternativo; por tipo `AUDIOBOOK` o extensión `mp3/m4a/m4b/…`), la biblioteca entera se excluye del cliente KOReader: listas y fichas, secciones, autores, estanterías y contadores del catálogo, tablero, manifiesto, descargas, miniaturas, acciones de estado/valoración, índice hash y estadísticas derivadas de sesiones por libro. Se controla con `BRIDGE_SKIP_AUDIOBOOK_LIBRARIES` (`1` por defecto; `0` lo desactiva).
- **Zona horaria**: `TZ` del entorno (el mismo del `.env` que usa Grimmory) llega al puente; los días, la racha, `finishedOn`, el mapa de calor y «hace un año» se calculan en esa zona y las llamadas de estadísticas llevan `tz=`.
  - **`highlightOfTheDay`**: de `/api/v1/notebook?types=HIGHLIGHT`; **solo subrayados con texto** (no notas), elección determinista por día local (`id` ordenado, día ordinal módulo número de subrayados); se omite si no hay subrayados o si Grimmory falla. Campos `text`, `bookTitle`, `chapterTitle?`, `bookId?`.
  - **`readingYear`**: `{startDate, minutes}` con 371 días hasta hoy (hoy incluido) en la zona `TZ`; parte de `/api/v1/user-stats/reading/dates` para saber qué semanas tienen actividad y pide `/api/v1/stats/reading/week?week=YYYY-Www&tz=` solo esas semanas (si `dates` falla, recorre las 54 semanas); los tramos que cruzan medianoche local se reparten por día; caché de 300 s invalidada cuando el puente sube sesiones. Si no se puede leer nada de Grimmory, se omite el campo.
  - **`yearAgo`**: mismo día del año anterior en `TZ`; elige el libro con más tiempo leído ese día y pide su historial (`/api/v1/reading-sessions/book/{id}` paginado de 100 en 100, el máximo que admite Grimmory) hasta esa fecha para `book`, `minutes`, `days`, `firstDay` y `endProgress` (si el historial falla, usa solo las sesiones de ese día); se omite si no hubo lectura.
- **Notas**: la pestaña **Notes** del detalle sigue sin tocarse (reservada a reseñas personales); los subrayados y marcadores van a `/api/v1/annotations` y `/api/v1/bookmarks` (Notebook).

### Progreso

El progreso sigue delegado en el endpoint kosync nativo de Grimmory, que convierte xpointer → CFI al guardar y CFI → xpointer al espejar el progreso web. El conversor propio se usa para subrayados y marcadores.

### Endurecimiento (F6, v0.9.0)

- **Reintentos y límites en `GrimmoryClient`:** los métodos idempotentes (`GET`, `HEAD`, `PUT`, `DELETE`) reintentan hasta `BRIDGE_UPSTREAM_RETRIES` veces (2 por defecto) ante 429, 500, 502, 503, 504, 408, timeout o error de transporte, con retroceso exponencial (`BRIDGE_UPSTREAM_BACKOFF` 0.25 s, tope `BRIDGE_UPSTREAM_BACKOFF_MAX` 2 s) y respetando `Retry-After` acotado. Los `POST` que crean recursos (sesiones, anotaciones, marcadores, estanterías) **no** se reintentan; `login` y `refresh` tampoco (el refresh rota el token y tiene límite de tasa). Un fallo transitorio del refresh devuelve 502/503 en vez de «vuelve a enlazar». Tiempo por intento JSON `BRIDGE_UPSTREAM_TIMEOUT` (8 s) y para descargas `BRIDGE_DOWNLOAD_TIMEOUT` (120 s); concurrencia máxima hacia Grimmory `BRIDGE_UPSTREAM_CONCURRENCY` (4).
- **Cola durable de sesiones:** `stats_session` guarda `posted` (0 pendiente, 1 enviada, 2 descartada), `attempts`, `next_attempt_at`, `last_error` y `last_attempt_at` (migración automática del esquema anterior). `page_stats` confirma localmente y devuelve el `watermark` aunque Grimmory esté caído. Un hilo único (`MaintenanceWorker`) despierta con `page_stats`, drena las sesiones vencidas y aplica retroceso `BRIDGE_STATS_RETRY_BASE`/`BRIDGE_STATS_RETRY_MAX`; si un envío falló tras poder haber llegado, reconcilia contra `reading-sessions/book/{id}` antes de reenviar. Los cambios de cuenta (`link`/`unlink`) incrementan una época para no publicar sesiones de la cuenta anterior.
- **Índice hash:** `ensure_index` usa exclusión mutua (single-flight) y, si falla el refresco, sirve la `libraryVersion` anterior (stale-if-error) en lugar de devolver 502; si no hay índice previo, falla.
- **Caché de catálogo:** TTL corto en memoria (`BRIDGE_CATALOG_CACHE_TTL`, 30 s; `0` la desactiva; en pruebas el valor por defecto es 0) para libros, autores, estanterías, bibliotecas, magic shelves y membresías, con lock y carga single-flight por clave. Se invalida al enlazar/desenlazar, tras `read-status`, `rating`, `book-states`, `put_progress`/`bulk_progress`, al subir sesiones (`page_stats` limpia libros y snapshot del tablero) y cuando `rebuild_index` cambia `library_version`. `library_version` siempre se lee del registro.
- **Copias de seguridad:** el trabajador crea una copia al arrancar (si no hay reciente) y cada `BRIDGE_BACKUP_INTERVAL` segundos (86400 por defecto; `0` la desactiva) en `<data_dir>/backups/bridge-AAAAMMDD-HHMMSS.sqlite3`, con la API de backup de SQLite, `integrity_check` y reemplazo atómico, conservando las últimas `BRIDGE_BACKUP_KEEP` (7). En Docker el directorio es `/data/backups` (volumen `bridge-data`). `Store` usa `busy_timeout=5000`, permisos `0600` y `wal_checkpoint(TRUNCATE)` al cerrar.
- **CLI de copias:**
  ```bash
  python -m bridge.backup backup [--data-dir DIR] [--out ARCHIVO]
  python -m bridge.backup verify ARCHIVO
  python -m bridge.backup restore ARCHIVO --yes   # con el puente parado
  python -m bridge.backup list
  ```
  La restauración valida `integrity_check`, guarda una copia `.pre-restore-<fecha>` del registro actual y borra `-wal`/`-shm`. Un cambio de `BRIDGE_SECRET` invalida el refresh token cifrado (habría que reenlazar la cuenta).
- **Servidor HTTP:** `request_queue_size=32`, timeout de socket 30 s, cuerpo máximo `BRIDGE_MAX_BODY_BYTES` (2 MiB por defecto, nunca menos de 1 MiB; el plugin envía hasta 900 KiB), rechazo de `Transfer-Encoding`, respuestas JSON de error, cabeceras `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` y `Referrer-Policy: no-referrer` en HTML, y cabecera `Server: bookbridgeGR/0.9.0` sin versión de Python. Los fallos de escritura de respuesta no intentan reenviar un 500. `SIGTERM`/`SIGINT` paran el servidor, el trabajador y cierran SQLite con checkpoint.
- **Rutas de EPUB:** solo se leen archivos reales bajo `BRIDGE_BOOKS_DIR` (`/books`); `file_name` se reduce a su nombre base y las rutas fuera de la raíz se rechazan (se descarga por API).
- **Imagen Docker:** variables de compose para todo lo anterior, `stop_grace_period: 15s`, `STOPSIGNAL SIGTERM`, `VOLUME /data`, etiquetas OCI y `HEALTHCHECK` que respeta `BRIDGE_PORT` con timeout explícito.
- **Qué sigue síncrono a propósito:** progreso, estado/valoración, intercambio de subrayados y marcadores se responden contra Grimmory (sus respuestas son la verdad del servidor: IDs, `toApply`, regla de conflicto) con reintentos idempotentes; si Grimmory está caído devuelven 502/503 y el plugin los reintenta con su bandeja persistente. No se crea una cola genérica que duplicaría esa fuente de verdad ni se reintentan creates no idempotentes.

## Pruebas

```bash
python -m unittest discover -s bridge/tests -v
```

62 pruebas: cifrado y registro; enlace/auth (rotación del refresh y recarga de credenciales); versión/paquete; índice hash por rangos con paginación; progreso; conflictos de estado/valoración; sesiones de lectura (deduplicación, agrupación, descarte y reintento); conversor xpointer ↔ CFI (puntos, rangos, índices por hermanos, forma heredada, errores); intercambio de subrayados y marcadores contra una Grimmory falsa (subida, edición, borrado en ambos lados, acuses verificados y sin verificar, identidad adoptada, túmulos, `positionIncompatible` para PDF, CFI duplicado); catálogo F4 y F5 (raíz, listas, orden, filtros, búsqueda, `excludeIds`, secciones de autores/series/estanterías, `books/device`, ficha, archivos, descarga con hash, miniaturas/fotos, `read-status` con `want_to_read`, `rating`, manifiesto con cursor ligado a consulta/instantánea y reinicio, solo archivo primario en `files`, tablero, Discover y secciones de tablero, y rutas HTTP); tablero completo v0.8.x (`clock`: fechas locales y reparto por medianoche; highlight determinista solo con texto; `readingYear` de 371 días con caché; `yearAgo` con historial y avance; `finishedThisYear` en fecha local; `achievements: false`; página `/settings/koreader` y `tz=` en las estadísticas); endurecimiento F6 (`test_hardening.py`: reintentos 5xx/429/`Retry-After`/transporte, POST no reintentado y PUT sí, refresh transitorio sin «vuelve a enlazar», cola durable con fallo/recuperación/vencida/reconciliación/descarte y trabajador, backups con verificación/restauración/rotación/migración de esquema, caché de catálogo con TTL/bypass/invalidaciones/single-flight concurrente, healthz con cola y backup, límites del servidor, cabeceras y contención de rutas EPUB, índice stale-if-error); y servidor HTTP completo.

Además se validó contra la instancia real de Grimmory 3.7.0 del compose: sesiones creadas y deduplicadas, anotaciones y marcadores subidos y recuperados con el CFI/xpointer esperado, edición web entregada como `edit`, anotación y marcador web entregados como `add` y acusados; el catálogo completo (raíz, listas con buckets y filtros, secciones, ficha, descarga real de 717810 bytes con hash, miniatura y foto de autor, `books/device`, cambios de valoración/estado y `want_to_read` con estantería creada y eliminada al terminar); F5: manifiesto real paginado en 3 páginas con tamaños/hash exactos, reinicio ante cursor inválido, tablero real (3 lecturas en curso, 6 libros, contadores, bibliotecas y racha), Discover y secciones `want-to-read`/`up-next-in-series`; y v0.8.0: `dashboard` real con `highlightOfTheDay` (subrayado real de Grimmory), `readingYear` de 371 días con los minutos de hoy, `achievements: false`, `yearAgo` omitido (sin sesiones de hace un año), `readingStreak`, página `/settings/koreader` (200 HTML con el enlace a Grimmory) y magic shelves listadas por `/api/magic-shelves` (sonda creada y borrada: sección, dashboard y `browseCounts` correctos). En v0.8.1 se sembraron 63 sesiones de lectura vía API (repartidas por el año, racha de 8 días y libro 3 el 2025-12-23): el dashboard devuelve `readingYear` con 64 días activos, `yearAgo` con `El brujo del cuervo`, 95 min, 3 días, `firstDay=2025-12-20` y `endProgress=41.0` (antes daba 40 min/1 día por el `size=200` rechazado), y en KOReader se ven la racha de 8 días, el destacado, el año de lectura y «Hace un año» en Estadísticas. En v0.9.0 se reconstruyó el puente sobre el volumen existente: la migración automática de `stats_session` se aplicó sin perder datos, `/healthz` respondió con `pendingSessions=0`, `deadSessions=0` y `lastBackupAt=2026-12-23T22:53:14Z`, el trabajador creó `bridge-20261223-225314.sqlite3` en `/data/backups` y `python -m bridge.backup verify` devolvió `OK: ok`; `/plugin/version` y el dashboard respondieron `0.9.0` con los mismos datos (racha 8, `yearAgo` 95 min).
