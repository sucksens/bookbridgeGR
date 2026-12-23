# Puente bookbridgeGR (F2–F5)

Servicio externo que implementa el contrato HTTP del plugin `bookbridgeGR` y lo traduce a la API REST de **Grimmory 3.7.0** (manera B: no escribe en la base de datos). Python 3.13, solo biblioteca estándar.

## Arranque con Docker Compose

```bash
docker compose --profile bridge up -d --build
```

- Página de enlace: <http://localhost:8080/> (enlaza la cuenta de Grimmory y las credenciales KOReader). En `/settings/koreader` hay una página breve (destino del QR de la pantalla de login del plugin) que enlaza a Settings › KOReader de Grimmory.
- Salud: `/healthz`.
- Datos persistentes: volumen `bridge-data` (`/data/bridge.sqlite3`).
- La biblioteca de pruebas se monta en `/books:ro` para el conversor de posiciones; si un EPUB no está ahí, se descarga por API y se cachea en memoria.
- Variables: `GRIMMORY_BASE_URL` (por defecto `http://grimmory:6060`), `GRIMMORY_PUBLIC_URL` (dirección de Grimmory que abre el QR; si falta, la del enlace), `TZ` (zona horaria de las estadísticas y del tablero; por defecto `Etc/UTC`), `BRIDGE_DATA_DIR`, `BRIDGE_SECRET`, `BRIDGE_PORT`, `BRIDGE_PLUGIN_DIR`, `BRIDGE_INDEX_TTL`, `BRIDGE_INDEX_REFETCH_MIN`, `BRIDGE_WANT_TO_READ_SHELF` (nombre de la estantería para «Quiero leer», por defecto `Quiero leer`).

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
| `GET /plugin/version` | `serverVersion` (`0.8.1`), `pluginVersion` (leído de `main.lua`) y `capabilities` (`bookStateEditTimes`, `sidecarState`, `annotationPendingBooks`, `bookmarkSync`, `catalogListsV2`, `catalogPublishedSort`, `catalogBooksQuery`, `catalogDeviceBooks`, `catalogBulkManifest`, `catalogDashboardSections`) |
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
- Las sesiones se envían a `POST /api/v1/reading-sessions`; si Grimmory falla, quedan `posted=0` y se reintentan en el siguiente lote del mismo libro. El `watermark` solo avanza tras registrar los eventos (aunque la sesión quede pendiente de envío).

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
  - **Zona horaria**: `TZ` del entorno (el mismo del `.env` que usa Grimmory) llega al puente; los días, la racha, `finishedOn`, el mapa de calor y «hace un año» se calculan en esa zona y las llamadas de estadísticas llevan `tz=`.
  - **`highlightOfTheDay`**: de `/api/v1/notebook?types=HIGHLIGHT`; **solo subrayados con texto** (no notas), elección determinista por día local (`id` ordenado, día ordinal módulo número de subrayados); se omite si no hay subrayados o si Grimmory falla. Campos `text`, `bookTitle`, `chapterTitle?`, `bookId?`.
  - **`readingYear`**: `{startDate, minutes}` con 371 días hasta hoy (hoy incluido) en la zona `TZ`; parte de `/api/v1/user-stats/reading/dates` para saber qué semanas tienen actividad y pide `/api/v1/stats/reading/week?week=YYYY-Www&tz=` solo esas semanas (si `dates` falla, recorre las 54 semanas); los tramos que cruzan medianoche local se reparten por día; caché de 300 s invalidada cuando el puente sube sesiones. Si no se puede leer nada de Grimmory, se omite el campo.
  - **`yearAgo`**: mismo día del año anterior en `TZ`; elige el libro con más tiempo leído ese día y pide su historial (`/api/v1/reading-sessions/book/{id}` paginado de 100 en 100, el máximo que admite Grimmory) hasta esa fecha para `book`, `minutes`, `days`, `firstDay` y `endProgress` (si el historial falla, usa solo las sesiones de ese día); se omite si no hubo lectura.
- **Notas**: la pestaña **Notes** del detalle sigue sin tocarse (reservada a reseñas personales); los subrayados y marcadores van a `/api/v1/annotations` y `/api/v1/bookmarks` (Notebook).

### Progreso

El progreso sigue delegado en el endpoint kosync nativo de Grimmory, que convierte xpointer → CFI al guardar y CFI → xpointer al espejar el progreso web. El conversor propio se usa para subrayados y marcadores.

## Pruebas

```bash
python -m unittest discover -s bridge/tests -v
```

42 pruebas: cifrado y registro; enlace/auth (rotación del refresh y recarga de credenciales); versión/paquete; índice hash por rangos con paginación; progreso; conflictos de estado/valoración; sesiones de lectura (deduplicación, agrupación, descarte y reintento); conversor xpointer ↔ CFI (puntos, rangos, índices por hermanos, forma heredada, errores); intercambio de subrayados y marcadores contra una Grimmory falsa (subida, edición, borrado en ambos lados, acuses verificados y sin verificar, identidad adoptada, túmulos, `positionIncompatible` para PDF, CFI duplicado); catálogo F4 y F5 (raíz, listas, orden, filtros, búsqueda, `excludeIds`, secciones de autores/series/estanterías, `books/device`, ficha, archivos, descarga con hash, miniaturas/fotos, `read-status` con `want_to_read`, `rating`, manifiesto con cursor ligado a consulta/instantánea y reinicio, solo archivo primario en `files`, tablero, Discover y secciones de tablero, y rutas HTTP); tablero completo v0.8.0 (`clock`: fechas locales y reparto por medianoche; highlight determinista solo con texto; `readingYear` de 371 días con caché; `yearAgo` con historial y avance; `finishedThisYear` en fecha local; `achievements: false`; página `/settings/koreader` y `tz=` en las estadísticas); y servidor HTTP completo.

Además se validó contra la instancia real de Grimmory 3.7.0 del compose: sesiones creadas y deduplicadas, anotaciones y marcadores subidos y recuperados con el CFI/xpointer esperado, edición web entregada como `edit`, anotación y marcador web entregados como `add` y acusados; el catálogo completo (raíz, listas con buckets y filtros, secciones, ficha, descarga real de 717810 bytes con hash, miniatura y foto de autor, `books/device`, cambios de valoración/estado y `want_to_read` con estantería creada y eliminada al terminar); F5: manifiesto real paginado en 3 páginas con tamaños/hash exactos, reinicio ante cursor inválido, tablero real (3 lecturas en curso, 6 libros, contadores, bibliotecas y racha), Discover y secciones `want-to-read`/`up-next-in-series`; y v0.8.0: `dashboard` real con `highlightOfTheDay` (subrayado real de Grimmory), `readingYear` de 371 días con los minutos de hoy, `achievements: false`, `yearAgo` omitido (sin sesiones de hace un año), `readingStreak`, página `/settings/koreader` (200 HTML con el enlace a Grimmory) y magic shelves listadas por `/api/magic-shelves` (sonda creada y borrada: sección, dashboard y `browseCounts` correctos). En v0.8.1 se sembraron 63 sesiones de lectura vía API (repartidas por el año, racha de 8 días y libro 3 el 2025-12-23): el dashboard devuelve `readingYear` con 64 días activos, `yearAgo` con `El brujo del cuervo`, 95 min, 3 días, `firstDay=2025-12-20` y `endProgress=41.0` (antes daba 40 min/1 día por el `size=200` rechazado), y en KOReader se ven la racha de 8 días, el destacado, el año de lectura y «Hace un año» en Estadísticas.
