# Referencia: plugin KOReader de BookOrbit (contrato wire y arquitectura)

Fuente: `bookorbit/bookorbit`, carpeta `koreader-plugin/`, rama `main` (analizado el 2026-12-23; `PLUGIN_VERSION = "2.7.0"`).

Este documento reúne dos análisis del código fuente, hechos con lectura directa archivo por archivo. Es la base de evidencia del plan (`../PLAN.md`).

> **Nota sobre la bifurcación bookbridgeGR.** Este documento describe el plugin y el contrato **originales** de BookOrbit (upstream). En la bifurcación se renombraron los nombres propios de red: las cabeceras `x-bookorbit-*` son ahora `x-bookbridgegr-*` y el centinela `bookorbit-web` es `bookbridgegr-web`. El resto de rutas, cabeceras `x-auth-*`, cuerpos y campos es igual. Ver `../koreader-plugin/UPSTREAM.md` y `../PLAN.md`.

Leyenda de las citas:
- `P/<archivo>:<línea>` → `koreader-plugin/bookorbit.koplugin/<archivo>`, línea indicada.
- `S/<archivo>:<línea>` → `koreader-plugin/spec/<archivo>`, línea indicada.

Contenido:
1. Contrato HTTP (parte 1)
2. Arquitectura (parte 2)

---

# Parte 1 — Contrato HTTP (wire contract)

## 0. Hechos de la capa de transporte que aplican a todas las llamadas (`P/bookorbit_api.lua`)

| Hecho | Evidencia |
|---|---|
| La URL base termina siempre en `/api/v1` (`normalizeServerUrl`) | `P/bookorbit_api.lua:186-198` |
| Cabeceras JSON: `accept: application/json`, `x-auth-user: <usuario>`, `x-auth-key: <userkey>`; con cuerpo se añaden `Content-Type: application/json` y `Content-Length` | `P/bookorbit_api.lua:267-289` |
| Cuerpos codificados con `empty_table_as_array = true`: toda tabla Lua vacía sale como `[]`, nunca `{}` (la validación del servidor falla con `{}`) | `P/bookorbit_api.lua:30-32`, uso en `:279` |
| Tamaño máximo de cuerpo JSON = **900 KiB** (por debajo del límite de 1 MiB del servidor); si excede → `nil, "body_too_large"` | `P/bookorbit_api.lua:22`, `283-285` |
| `redirect = false`; solo los **GET/HEAD sin cuerpo** siguen 301/302/303/307/308 a mano, ≤ 5 saltos, **mismo host**, mismo esquema/puerto o http→https; si no, `"unsafe_redirect"`/`"too_many_redirects"`. Un 3xx en POST/PUT se devuelve como código de error | `P/bookorbit_api.lua:156-166`, `292-322` |
| Éxito = cualquier 2xx con JSON válido (cuerpo vacío → `{}`); los `null` de JSON se convierten a nil | `P/bookorbit_api.lua:68-91`, `317-320` |
| Fallo = `nil, <código HTTP>, <cuerpo de error decodificado>` para no-2xx; `nil, "invalid_json"`; `nil, "<texto de transporte>"` | `P/bookorbit_api.lua:302-305`, `317-319` |
| Timeouts: `socketutil.LARGE_BLOCK_TIMEOUT`/`LARGE_TOTAL_TIMEOUT` para JSON; `FILE_*` para descargas | `P/bookorbit_api.lua:298`, `484-486` |

Envelope de dispositivo que `withDevice` añade a la mayoría de los cuerpos POST:

```lua
-- P/bookorbit_api.lua:575-583
function BookOrbitApi:withDevice(body)
    body.deviceId = self.device_id
    body.deviceModel = self.device_model
    body.pluginVersion = self.plugin_version
    body.deviceTime = os.date("%Y-%m-%d %H:%M:%S")   -- hora local del dispositivo, sin zona
    return body
end
```

`deviceId` = `G_reader_settings device_id` (`P/main.lua:135`); `deviceModel` = `Device.model`; `pluginVersion` = `"2.7.0"` (`P/main.lua:55, 248-259`).

Query strings: `wireParams` convierte todo valor a cadena, descarta `nil`/`""` y nunca envía las claves locales `on_device_filter`, `not_on_device_filter`; claves ordenadas y URL-encodeadas (`P/bookorbit_api.lua:389-416`; `S/bookorbit_api_test.lua:172-195`).

## 1. Inventario de endpoints

**D** = cuerpo con el envelope de dispositivo (`deviceId, deviceModel, pluginVersion, deviceTime`). «Respuesta» lista solo los campos que el plugin realmente lee.

### 1.1 Compatibles con kosync (snake_case)

| # | Método y ruta | Cuerpo | Campos de respuesta leídos | Consumidores |
|---|---|---|---|---|
| 1 | `GET /koreader/users/auth` (`api.lua:587-589`) | — | **ninguno**: solo se comprueba que hay respuesta | `P/bookorbit_main_menu.lua:236-239` (Probar conexión); `P/bookorbit_signin_page.lua:284-291` (sondeo: cuerpo **o** 401/403 ⇒ «es un servidor BookOrbit»; 404 ⇒ «no lo es»), `309-316` (login) |
| 2 | `GET /koreader/syncs/progress/{digest}` (`api.lua:591-593`; digest = MD5 parcial de 32 hex) | — | `progress` (string), `percentage` (número **0..1**), `device`, `device_id`, `device_name?`, `timestamp` (epoch s). Sin `percentage` = «sin posición» | `P/bookorbit_progress_sync.lua:45-50, 56, 148-173, 217-218, 248, 254, 261, 455, 529-537`; `P/bookorbit_book_sheet.lua:141-146` |
| 3 | `PUT /koreader/syncs/progress` (`api.lua:595-604`) | `{ document, percentage (0..1, 4 dec.), progress, device, device_id, timestamp }` — **sin** envelope | ninguno | `P/bookorbit_progress_sync.lua:315, 354`; `P/bookorbit_book_sync.lua:904` |

### 1.2 Autoactualización del plugin

| # | Método y ruta | Petición | Respuesta leída | Notas |
|---|---|---|---|---|
| 4 | `GET /koreader/plugin/version` (`api.lua:811-824`) | sin cuerpo; cabeceras `x-bookorbit-device-id` y `x-bookorbit-plugin-version`, **solo si ambas** son válidas | `serverVersion` (se le quita la `v` inicial), `pluginVersion` (cadena; `"unknown"` ⇒ `unsupported_server`), `capabilities` (lista de cadenas) | No hay campos de URL de actualización: el zip se pide siempre a la ruta fija de abajo |
| 5 | `GET /koreader/plugin/package` (`api.lua:826-830`) | `accept: application/zip`, `Accept-Encoding: identity` | binario; debe ser **200 exacto**, no vacío (`api.lua:506-507`); máx. 512 MiB | el zip debe contener `main.lua` en la raíz o bajo un único directorio (`P/bookorbit_updater.lua:84-98, 194-200`); 503 ⇒ «el servidor no tiene el paquete» |

### 1.3 Endpoints de sincronización (camelCase)

| # | Método y ruta | Cuerpo | Respuesta leída |
|---|---|---|---|
| 6 | `POST /koreader/plugin/match-check` (`api.lua:608-643`) | **D** `{ hashes: [32 hex], books?: [{ hash, title? ≤500 B, authors? ≤1000 B, lastOpen?, source?: "current_file"\|"file"\|"statistics", bookFileId?, metadataAmbiguous? }] }` | `matches: [{ hash, bookFileId, bookId, positionCompatible? }]`, `libraryVersion?` |
| 7 | `POST /koreader/plugin/page-stats` (`api.lua:645-647`) | **D** `{ books: [{ hash, events: [{ page, startTime (epoch s), durationSeconds (≤86400), totalPages }], bookFileId? }] }` | `results: [{ hash, watermark? }]`, `unmatched: [hash]` |
| 8 | `POST /koreader/plugin/annotations` (legado, solo subida) | **D** `{ books: [{ hash, annotations: [...] }] }` | `unmatched: [hash]` |
| 9 | `POST /koreader/plugin/annotations/exchange` (`api.lua:663-672`) | **D** `{ books: [{ hash, keys: [{ k, dt }], keysComplete: bool, sidecarState?: "known"\|"new", changes: [anotación] }] }` | `results: [{ hash?, toApply: { add[], edit[], delete[] }, more: bool }]`, `unmatched`, `positionIncompatible` — solo se lee `results[1]` |
| 10 | `POST /koreader/plugin/annotations/pending` (`api.lua:674-676`) | **D** `{ hashes: [md5] }` (lotes de 500) | `pending: [hash]` |
| 11 | `POST /koreader/plugin/annotations/exchange-ack` (`api.lua:678-680`) | **D** `{ books: [{ hash, applied: [ackItem], deleted: [{ serverId, status }] }] }` | ninguno |
| 12 | `POST /koreader/plugin/bookmarks/exchange` (`api.lua:682-684`) | **D** `{ books: [{ hash, keys: [{k, dt}], keysComplete, sidecarState?, changes: [marcador] }] }` | `results: [{ hash, toApply: { add: [{ serverId, pos, title, pageno? }], delete: [{ serverId, key?, datetime? }] }, more }], unmatched, positionIncompatible` |
| 13 | `POST /koreader/plugin/bookmarks/exchange-ack` (`api.lua:686-688`) | **D** `{ books: [{ hash, applied: [{ serverId, status, key, datetime, pos }], deleted: [{ serverId, status }] }] }` | ninguno |
| 14 | `POST /koreader/plugin/book-states` (`api.lua:692-699`) | **D** `{ books: [statePayload] }` (forma en §4.2) | `unmatched: [hash]`, `results: [{ hash, status?, statusSet, statusUpdatedAt?, rating?, ratingSet, ratingUpdatedAt?, reviewNote?, reviewNoteSet, reviewUpdatedAt? }]` |
| 15 | `POST /koreader/plugin/progress` (masivo) (`api.lua:701-703`) | **D** `{ items: [{ hash, percentage (0..1), progress, timestamp? }] }` (lotes de 100) | `unmatched: [hash]` |
| 16 | `POST /koreader/plugin/sweeps` (`api.lua:705-711`) | **D** `{ booksMatched, pageStatsUploaded, annotationsUpserted }` | `libraryVersion?` |

Lectores de respuesta: emparejamiento `P/bookorbit_book_sync.lua:377-381`, `P/bookorbit_sweep.lua:681-697`, `P/main.lua:1098-1102`, `P/bookorbit_catalog_download.lua:336-342`, `P/bookorbit_catalog_bulk_download.lua:1203-1217`, `P/bookorbit_state.lua:146-162` (de `positionCompatible` sale `positionIncompatible`); page-stats `P/bookorbit_state.lua:337-360`; book-states `P/bookorbit_sidecar.lua:266-284`, `P/bookorbit_sweep.lua:1181-1188`, `P/bookorbit_book_sync.lua:846`; sweeps `P/bookorbit_sweep.lua:1306-1310`; pending `P/bookorbit_sweep.lua:805`.

### 1.4 Endpoints de catálogo

| # | Método y ruta | Petición | Respuesta leída |
|---|---|---|---|
| 17 | `GET /koreader/plugin/catalog/root` | — | `sections: [{ section, title }]`; valores reconocidos: `search`, `recent`, `continue-reading`, `all-books`; cualquier otro se abre como `/catalog/sections/{section}` (`P/bookorbit_catalog.lua:818-846`) |
| 18 | `GET /koreader/plugin/catalog/dashboard` | — | ver 1.4.1 |
| 19 | `GET /koreader/plugin/catalog/dashboard/discover` | — | `discover: [libro]` |
| 20 | `GET /koreader/plugin/catalog/dashboard/sections/{type}` | tipos `want-to-read`, `up-next-in-series` | `section: { type?, books: [libro] }` |
| 21 | `GET /koreader/plugin/catalog/sections/{section}` | query: `page` (solo si > 1), `offset`, `q`, `size`, `sort`, `filter` (`"reading"\|"finished"`) | `items: [entrada]`, `page`, `size`, `offset`, `total`, `hasNext`, `hasPrevious`, `buckets: [{key,index}]`, `sort`, `filter`, `query` |
| 22 | `GET /koreader/plugin/catalog/books` **o** `POST /koreader/plugin/catalog/books/query` | POST solo cuando hay `excludeIds` | ver 1.4.2 |
| 23 | `POST /koreader/plugin/catalog/books/device` | `{ ids: [número] }` — **sin** envelope; ≤ 200 ids | `items: [entrada]`, `shelves?: { libraries: [{id,name}], collections: [...], smartScopes: [...] }` |
| 24 | `GET /koreader/plugin/catalog/books/{id}` | query `deviceId` (siempre), `variant?` | ficha del libro, ver 1.4.3 |
| 25 | `PUT /koreader/plugin/catalog/books/{id}/read-status` | `{ status }` — valores `unread, want_to_read, reading, on_hold, read, abandoned` | `readStatus?` |
| 26 | `PUT /koreader/plugin/catalog/books/{id}/rating` | `{ rating: 1..5 \| null }` | `rating` |
| 27 | `GET /koreader/plugin/catalog/manifest` | query: `deviceId`, `size`, `cursor?`, `variant?`, `ids?`, filtros `q, readStatus, format, libraryId, collectionId, smartScopeId, author, series, seriesId` | `items: [libro+files]`, `hasNext`, `nextCursor?`, `manifestVersion?`, `restartRequired?` |
| 28 | `GET /koreader/plugin/catalog/files/{file_id}/download` | query `variant?`, `selection?` | binario; **200 exacto**, no vacío, bytes == `Content-Length`; cabeceras leídas: `x-bookorbit-file-hash`, `x-bookorbit-artifact` |
| 29 | `GET /koreader/plugin/catalog/books/{id}/thumbnail` | `accept: image/jpeg,image/*` | binario; el tipo debe empezar por `image/`; ≤ 4 MiB |
| 30 | `GET /koreader/plugin/catalog/authors/{id}/photo` | igual que la miniatura | igual que la miniatura |
| 31 | `GET`/`PUT /koreader/plugin/delivery-settings/{deviceId}` | PUT `{ readAloudDelivery: "original"\|"audioless_epub"\|null, migrateOnly }` | `readAloudDelivery`, `deviceConfigured?`, `credentialDefault?`, `deviceOverride?` |

Contrato de descarga (`P/bookorbit_api.lua:506-526`): código 200 obligatorio; si hay `Content-Length` debe coincidir con los bytes recibidos; `x-bookorbit-file-hash` es el hash esperado cuando la ficha o el manifiesto no dieron `fileHash`, y se compara con el `util.partialMD5` del archivo recibido (discrepancia ⇒ `hash_mismatch`). Un `selection` caduco respondido con **409** hace que el plugin recargue la ficha y reintente.

#### 1.4.1 Cuerpo del tablero (`GET /catalog/dashboard`)

`displayName?`|`username?`, `generatedAt`, `continueReading: [libro]`, `finishedThisYear: [libro]`, `discover: [libro]`, `libraries: [{id,title}]`, `totalBooks`|`bookCount`, `browseCounts: {series, authors, collections, smartScopes, libraries, inProgress}`, `readingGoal: {goalBooks, completedBooks, year}`, `readingStreak: {currentStreak, longestStreak, lastSevenDays: [bool]}`, `highlightOfTheDay?: {text, bookTitle, bookId, chapterTitle}`, `readingYear?: {startDate, minutes: [n]}`, `yearAgo?`, `achievements?`. El plugin guarda el cuerpo entero en caché y lo vuelve a servir sin conexión.

Desde v0.8.0 el puente rellena `highlightOfTheDay` (solo subrayados con texto, uno determinista por día local), `readingYear` (371 días de minutos por día local; el plugin los combina con los suyos tomando el máximo) y `yearAgo` (mismo día del año anterior; `minutes`, `days`, `firstDay` y `endProgress`), omitiendo estos dos últimos si no hay datos; envía `achievements: false` y calcula días y fechas con `TZ`. `readingGoal` no se envía porque Grimmory no tiene meta de lectura.

#### 1.4.2 Lista de libros (`GET /catalog/books`, `POST /catalog/books/query`)

Claves que el plugin emite: `page, size, sort (title|author|series|published|recently_added|recently_updated|recently_read), order, readStatus (unread|reading|finished), format, libraryId, collectionId, smartScopeId, author, series | seriesId, q, ids, offset, buckets, excludeIds (solo POST)`.

`smart-scopes`, `smartScopeId`, `smartScopes` y `smartScopeIds` son identificadores heredados del protocolo de BookOrbit y no cambian. Desde v0.7.2 la interfaz del plugin los llama «Magic shelves», el nombre que Grimmory da a sus filtros guardados, y el puente los sirve con las magic shelves de Grimmory.

Respuesta: `items: [libro]`, `page`, `size`, `total`, `offset`, `hasNext`, `buckets`, `authorSummary?: {id, name, hasPhoto, description, birthYear}`, `seriesSummary?: {total, finished, reading, bookCount}`.

Campos de resumen de libro leídos en cualquier sitio: `id, title, authors:[string], seriesId?, seriesName?, seriesIndex?, progressPercentage (0..100), lastReadAt, readStatus, rating?, formats:[string], hasCover, coverVersion?, updatedAt, addedAt, libraryId?, publishedDate?, publishedYear?, isbn13?, isbn10?, collections?, seriesMembers?, finishedOn?`. Una serie se trae **página a página hasta alcanzar `total`**.

#### 1.4.3 Ficha (`GET /catalog/books/{id}`) e ítems del manifiesto

Resumen más: `subtitle?, description, partial: bool, genres, tags, pageCount, language, publisher, libraryName, relatedSections:[{id:"series"|"author"|"similar", books}], seriesMembers?, collections?, files:[file]`. `file = { id, format, role ("primary"|…), sizeBytes?, fileHash?, downloadVariant?, … }`.

#### 1.4.4 Entradas de sección (`/catalog/sections/{section}`)

`id, title, count, seriesId?, authorId?, hasPhoto?, letter?, readingCount?, finishedCount?, expectedCount?, memberStates?, authorNames?, previewBooks?, seriesName?`.

## 2. Autenticación y cabeceras

**`userkey` = MD5 hex de la contraseña** (kosync-compatible):

```lua
-- P/bookorbit_signin_page.lua:307
opts.server_url, opts.username, opts.userkey = normalized, s.username, md5(s.password)
```

Un zip preconfigurado trae `bookorbit_provision.lua` que devuelve `{ server_url, username, userkey, generated_at }` (`P/main.lua:205-246`).

| Cabecera | Dirección | Dónde |
|---|---|---|
| `x-auth-user`, `x-auth-key` | se envían en toda petición JSON y toda descarga | `P/bookorbit_api.lua:269-270, 477-478` |
| `x-bookorbit-device-id`, `x-bookorbit-plugin-version` | se envían solo en `GET /plugin/version` | `api.lua:811-823` |
| `x-bookorbit-file-hash`, `x-bookorbit-artifact` | se leen en la descarga de archivos | `api.lua:526` |

Normalización de URL del servidor (`api.lua:186-198`): recorta; rechaza si contiene espacios, control, `?` o `#`; debe ser `http(s)://host[:puerto]` **sin credenciales embebidas**; quita `/` final; `/api/v1/koreader` → `/api/v1`; añade `/api/v1` si falta. Admite subrutas (`https://host/sub/api/v1`).

Clasificación de errores:

- **401/403 ⇒ «auth»**: se registra el error y se muestra un aviso, pero el plugin **no cierra la sesión** (el borrado de la clave solo ocurre al salir explícitamente).
- **404** en rutas de intercambio ⇒ «servidor no lo soporta» (degradación a la vía legada).
- **5xx y errores de transporte** se tratan como transitorios (reintento); el sondeo de capacidades solo da por definitivo un 4xx.
- El sondeo sin credenciales espera **401 o 403** (o un 2xx) de `GET /users/auth` para reconocer un servidor compatible.

## 3. Capacidades

Fuente: `GET /plugin/version` → `capabilities: [string]`, en caché por `servidor|usuario` durante la sesión. El conjunto completo de nombres que el plugin comprueba es:

| Capacidad | Qué habilita | Comportamiento si falta |
|---|---|---|
| `bookStateEditTimes` | enviar el instante exacto de una edición de estado/rating | se recorta a la fecha por día |
| `annotationExchangeLongText` | textos de 10000 B | se recorta a 10000/5000 B por la vía legada |
| `bookmarkSync` | intercambio de marcadores | toda la fase se omite |
| `sidecarState` | avisar de un sidecar nuevo (`"new"`) | no hay detección de borrados |
| `annotationPendingBooks` | consultar libros con cambios pendientes | se omite la consulta |
| `catalogListsV2` | `offset`/`size`/`sort`/`filter`/`buckets` en secciones | paginación antigua de 60 |
| `catalogPublishedSort` | orden por fecha de publicación | opción oculta |
| `catalogBooksQuery` | `excludeIds` («no está en este dispositivo») | opción oculta |
| `catalogDashboardSections` | estantes «quiero leer» y «siguiente de la serie» | se muestran vacíos |
| `catalogDeviceBooks` | `POST /catalog/books/device` | retrocede a `GET /catalog/books?ids=` |
| `catalogBulkManifest` | `GET /catalog/manifest` | enumeración legada |
| `readAloudDeliveryVariants` | parámetro `variant` | no se envía |
| `readAloudDeliverySettings` | `GET/PUT /delivery-settings` | preferencia local |

Este mecanismo es el que permite construir el puente **por fases**: el plugin degrada con elegancia lo que el servidor no anuncia.

## 4. Semánticas de sincronización

### 4.1 Progreso

- **`progress` es una cadena opaca, no JSON**: xpointer de crengine en documentos reflowables (`GotoXPointer`), o el número de página como texto en documentos paginados (`GotoPage`). Vacío ⇒ salto por porcentaje.
- **`percentage` es una fracción 0..1** con 4 decimales. (El `progressPercentage` del catálogo es 0..100: campo distinto.)
- `timestamp` = epoch segundos; `device` = modelo; `device_id` = id de dispositivo de KOReader.
- **Regla de conflicto** (en el cliente): el remoto es más nuevo si `body.timestamp > hora_del_último_paso_de_página`, **o** si el remoto va más adelante en % y no se ha comparado desde que se abrió el libro. Tolerancia de «mismo sitio» = 1 página. Luego aplica la estrategia por dirección `prompt|silent|disable`. Ante el mismo `device_id`, un paso de página propio hace que se ignore la posición remota.
- Digest = `util.partialMD5(file)`. El emparejamiento se salta mientras sea «fresco» (≤ 24 h y el mismo `libraryVersion`).
- Un **reset** del servidor se sirve como posición fechada al inicio del libro: `device=="web" and device_id=="bookorbit-web" and percentage==0 and progress ∈ {"1", "/body/DocFragment[1]/body"}` (`P/bookorbit_progress_sync.lua:161-164`).

### 4.2 Estado y valoración

Valores en el cable (son los de KOReader): `status ∈ reading | complete | abandoned`, `statusModified` = `"YYYY-MM-DD"`, `statusEditedAt`/`ratingEditedAt` = epoch s (requieren `bookStateEditTimes`), `rating` entero 1..5, borrados vía `ratingCleared`/`reviewCleared`, `reviewNote` ≤ 10000 B:

```lua
-- P/bookorbit_sidecar.lua:375-397
local payload = { hash = hash }
if status_changed then
    payload.status = summary.status; payload.statusModified = summary.status_modified; payload.statusEditedAt = status_edited_at end
if rating_changed then
    if summary.rating ~= nil then payload.rating = summary.rating else payload.ratingCleared = true end
    payload.ratingEditedAt = rating_edited_at end
if review_changed then
    if summary.review_note ~= nil then payload.reviewNote = summary.review_note else payload.reviewCleared = true end
end
```

La regla de conflicto es **del servidor** (el plugin envía su cambio y aplica lo que el servidor devuelva): gana el cambio más reciente por fecha natural; empate el mismo día conserva el valor del servidor, salvo «terminado» o «en pausa» desde el dispositivo, que vencen a «leyendo». El vocabulario del catálogo (servidor) es `unread, want_to_read, reading, on_hold, read, skimmed, rereading, abandoned`.

### 4.3 Anotaciones (bidireccional)

- **Clave de identidad** = `md5(datetime .. "|" .. pos0)`; `datetime` es `"YYYY-MM-DD HH:MM:SS"` local; en PDF `pos0` se serializa como `{"page":N,"x":%.2f,"y":%.2f}`.
- **Subida** = upsert por identidad: `{ datetime, datetimeUpdated?, drawer (lighten|underscore|strikeout|invert), color?, text?, note?, chapter? ≤500, pageno?, posFormat ("xpointer"|"pdf"), pos0 ≤4000, pos1 ≤4000 }`. Delta = entradas con hora efectiva > `annWatermark`; lotes de 50; **los borrados los infiere el servidor** comparando con la lista completa de `keys` (primera petición, `keysComplete=true`).
- **Servidor → dispositivo**: `toApply.add[]`, `.edit[]`, `.delete[]`. `add`: `{ serverId, version?, datetime, datetimeUpdated?, drawer, color?, text?, note?, chapter?, posFormat, pos0, pos1, pageno? }`; `edit`: `{ serverId, version?, datetime?, pos0?, pos1?, text?, note?, color?, drawer?, datetimeUpdated? }`; `delete`: `{ serverId, datetime?, text?, pos0?, pos1? }`.
- **Ack**: `POST /annotations/exchange-ack` con `applied[] = { serverId, version, status:"applied"|"failed", verified, corrected, pos0, pos1, pageno, datetimeUpdated }` y `deleted[] = { serverId, status }`. Si `more` ⇒ otra ronda (≤ 10). `sidecarState: "new"` indica que la lista de claves vacía es de un sidecar recién creado y no un «borrar todo».

### 4.4 Marcadores (orejas)

Conjunto completo en cada intercambio; clave = `md5(datetime .. "|" .. pos)`; entrada `{ datetime, datetimeUpdated?, pos, pageno?, chapter? ≤500, note? ≤500 }`. Un `add` del servidor trae un único `title`; un `delete` se dirige por `key`.

### 4.5 Estadísticas por página

- Lotes de **500 eventos por petición, un libro por petición**.
- Evento: `{ page, startTime (epoch s), durationSeconds (≤86400), totalPages }` (`P/bookorbit_stats_reader.lua:234-239`).
- Marca de agua = máximo `startTime` ya subido; consulta `start_time > marca`. **Sin ids de evento**: la idempotencia es deduplicación del servidor.

## 5. Qué compone el servidor y qué el cliente

**Debe implementarlo el puente (composición en servidor):** cuerpo del tablero (seguir leyendo, terminados este año, descubrir, conteos, racha, minutos por día, logros), secciones (agrupación por autor/serie con conteos, `buckets`, filtros, orden, paginación), listas de libros (todos los filtros/órdenes, `ids`/`excludeIds`, `authorSummary`, `seriesSummary`), libros del dispositivo, ficha con `relatedSections`/`seriesMembers`/`files`, manifiesto con cursor, la inteligencia de sincronización (hash→libro, `libraryVersion`, construcción de sesiones, deltas y detección de borrados de anotaciones, conversión de posiciones, intercambio de marcadores, resolución de conflictos de estado) y `/plugin/version` + `/plugin/package`.

**Lo calcula el cliente (sin trabajo en servidor):** mezcla del mapa de calor (máximo entre estadísticas locales y servidor por día), ritmo y predicción, ensamblado del tablero a partir de varias peticiones, paginación de series (peticiones repetidas), biblioteca sin conexión, claves de caché de miniaturas, sellos de frescura de emparejamiento.

---

# Parte 2 — Arquitectura

Inventario verificado: 89 archivos Lua en la raíz del plugin (+ `l10n/languages.lua`), 14 sprites de compañía en `bookorbit_pets/` (generados por `tools/build_buddy_sprites.py`), 3 SVG en `assets/`, `PLUGIN_VERSION = "2.7.0"` (`plugin\main.lua:55`), 127 especificaciones + 11 helpers en `spec\`.

## 1. Punto de entrada y ciclo de vida (`main.lua`, 1536 líneas)

### 1.1 Clase y registro

- Extiende **`ui/widget/container/widgetcontainer`**: `name = "bookorbit"` (`main.lua:24, 69-81`). `name` debe coincidir con el nombre de la carpeta sin `.koplugin`.
- Tres mixins se aplanan sobre la clase: `BookOrbitMainMenu.install`, `BookOrbitProgressSync.install`, `BookOrbitUpdater.install` (`main.lua:88-90`).
- `PLUGIN_VERSION` vive en `main.lua` porque **el servidor lo extrae del texto fuente** al construir el paquete (`main.lua:83-85`): es un contrato con el lado servidor.
- `_meta.lua` aporta `fullname` y `description`.

### 1.2 Menú, icono y gestos

- Menú Herramientas: `menu_items.bookorbit` con `open_dashboard`, `this_book` (solo en lector) y `settings`; icono en la barra: `menu_items.bookorbit_tab` (`bookorbit_main_menu.lua:338-383`).
- Anclaje del menú (`bookorbit_menu_pin.lua`): inserta sus ids justo después de `calibre` y antes de `main` en los módulos de orden de menú de KOReader.
- Acciones del dispatcher (ids persistentes): `bookorbit_sync_now`, `bookorbit_sync_book`, `bookorbit_push_progress`, `bookorbit_pull_progress`, `bookorbit_this_book`, `bookorbit_open_dashboard` (`main.lua:991-1005`).
- Atajo de gesto (`bookorbit_shortcut.lua`): escribe en los datos del propio plugin de Gestos de KOReader.

### 1.3 Eventos de KOReader a los que se suscribe

| Hook | Cuándo se registra | Qué dispara |
|---|---|---|
| `onReaderReady` | siempre (en lector) | drena la bandeja de salida, intercambia anotaciones del libro abierto, empareja el libro y **descarga el progreso** |
| `onPageUpdate` | siempre en lector | cuenta pasos de página; cada `pages_before_update` programa el envío periódico (antirebote 10 s) |
| `onCloseDocument` | con auto-sync | captura el estado y lo encola en la bandeja; drena |
| `onSuspend` | con auto-sync | igual que el cierre |
| `onResume` | — | descarga de progreso |
| `onNetworkConnected` | con auto-sync | drenaje, descarga de progreso, comprobación de actualización |
| `onNetworkDisconnecting` | — | último envío de progreso |
| `onShow`, `onCloseWidget`, `onPowerOff`, `onReboot` | métodos de clase | «inicio», limpieza, cancelación del barrido |

Las dos superficies: el **catálogo** (subclase de `ui/widget/menu`) y la hoja **«Este libro»** (con el aviso Saltar/Quedarse ante un conflicto de progreso).

### 1.4 APIs de KOReader sensibles a la versión (con su propia evidencia)

`Device:unpackArchive` → `ffi/archiver` (sondeados en tiempo de ejecución); `ui.highlight.mergeHighlights` (ausente en KOReader 2026.07 y anteriores); `ui.annotation:updateAnnotations`; `ui.reloading`; `LuaSettings:atomicFlush()`; `Trapper:dismissableRunInSubprocess` con tercer argumento; campos internos de `NetworkMgr`; `util.partialMD5`; `util.writeToFile` con 5 argumentos; `rapidjson.encode(v, {empty_table_as_array = true})`; `setfenv` (solo Lua 5.1/LuaJIT).

## 2. Grafo de dependencias por capas

| Capa | Módulos | Papel |
|---|---|---|
| A — API / transporte | `api`, `proxy`, `transfer_policy`, `transfer_progress`, `wifi_session`, `capabilities`, `delivery` | cliente HTTP, proxy, sesiones de Wi-Fi, capacidades |
| B — Motor de sincronización | `sync_coordinator`, `sync_job_runner`, `queue`, `progress_sync`, `book_sync`, `sweep`, `lifecycle_outbox`, `open_annotation_scheduler` | orquestación, máquina de estados por libro, barrido, bandeja duradera |
| C — Estado local | `state`, `state_manager`, `offline_store`, `bulk_checkpoint`, `activity`, `board_store`, `download_root` | archivos de estado y cachés |
| D — Lectores de datos de KOReader | `sidecar`, `stats_reader`, `annotations`, `bookmarks`, `note_stamp`, `chapter_map` | `.sdr`, `statistics.sqlite3`, aplicación en vivo |
| E — Datos de catálogo | `catalog_util`, `catalog_dashboard`, `catalog_offline`, `offline_library`, `detail_data`, `list_data`, `dashboard_sections` | modelos de vista y sin conexión |
| F — Descarga | `download_transfer`, `catalog_download`, `catalog_bulk_download` | transferencias y reanudación |
| G — UI de catálogo | `catalog`, `catalog_widgets`, `catalog_lists`, `catalog_detail`, `catalog_focus`, `catalog_thumbnails`, `catalog_board`, `detail_view`, `list_pages`, `list_view`, `book_peek` | navegación y dibujo |
| H — Tablero / decoración | `board_*` (metrics, layout, colour, icons, art, ui, data, widgets, decor, edit) | tablero de widgets y compañeros |
| I — Kit de UI compartido | `toast`, `menu_page`, `menu_ui`, `dialog_ui`, `text_entry`, `text_pages`, `dates`, `device_names`, `highlight_summary`, `highlight_diagnostics` | usado también por la UI de sincronización |
| J — Páginas y menús | `main_menu`, `menu_pin`, `shortcut`, `book_sheet`, `sync_sheet`, `settings_page`, `signin_page`, `status_page`, `diagnostics_page`, `menu_sheet`, `download_sheet`, `bulk_sheet`, `waiting_sheet`, `highlight_sheet`, `update_sheet`, `updater` | mixins y hojas |

**Núcleo de sincronización (24 módulos):** `main, api, proxy, transfer_policy, transfer_progress, wifi_session, capabilities, sync_coordinator, sync_job_runner, queue, progress_sync, book_sync, sweep, lifecycle_outbox, open_annotation_scheduler, state, state_manager, sidecar, stats_reader, annotations, bookmarks, note_stamp, gettext, po`.

Aviso importante para recortar alcance: la UI del núcleo arrastra el kit compartido (`progress_sync` → `book_sheet`/`toast`; `book_sync`/`sweep` → `toast`, `dialog_ui`, `sync_sheet`; `main_menu` → todas las páginas), que a su vez requiere `board_metrics`, `board_ui`, `menu_page`, `menu_ui`, `dialog_ui` → `list_view` → `list_data` → `board_data` → `chapter_map`, `catalog_util`, `board_art`. Un plugin «solo sincronización» tiene que conservar ese kit (~15 módulos) o reescribir sus diálogos con widgets nativos de KOReader.

## 3. Estado local persistente

- **`settings/bookorbit_sync_state.lua`** (o `…_<md5(cuenta)>.lua`): `account_identity`, `books[md5] = { fileId, bookId, file, statsWatermark, annWatermark, matchVerifiedAt, matchVerifiedVersion, positionIncompatible, sidecarMtime, progressPushedPct, statusSynced*, ratingSynced*, statusEdit{value,at}, ratingEdit{value,at}, … }`, `unmatched`, `files`, `statsRows`, `global{ libraryVersion, libraryVersionCheckedAt, needsFullRecheck, lastSweepAt }`. Sin versión de esquema: los campos nuevos aparecen con valores por defecto. Escritura atómica (temporal + fsync + renombrado); solo se guarda tras el acuse del servidor. Una coincidencia se da por buena 24 h y solo contra el `libraryVersion` vigente.
- **Ajustes del plugin**: tabla `bookorbit` dentro de `G_reader_settings` (incluye `server_url`, `username`, `userkey` **en claro** en `settings.reader.lua`).
- **Catálogo sin conexión**: `bookorbit_offline_<md5>.sqlite3` con tablas `book`, `detail`, `waiting`, `meta`.
- **Bandeja de ciclo de vida**: `settings/bookorbit-lifecycle-outbox/`, entradas con generaciones, 5 intentos y retroceso exponencial (60 s → 3600 s).
- **Punto de control de descarga masiva**: `settings/bookorbit-bulk-download/checkpoint.lua`.
- **Cachés**: `cache/bookorbit/` (miniaturas), `cache/bookorbit/chapters/`, `cache/bookorbit/icons`.
- **Sidecar (`.sdr`)**: el plugin escribe `bookorbit_exchanged_at`, `bookorbit_pending_verification`, reescribe `annotations` y el `summary` de estado/valoración.

## 4. Lectores de datos de KOReader

- **Emparejamiento**: `util.partialMD5(file)` es el único digest; se cachea y se reescribe al sidecar como `partial_md5_checksum`.
- **Sidecar**: cajones `lighten/underscore/strikeout/invert`; estados `reading/complete/abandoned`; valoración 1–5.
- **Estadísticas**: lee **en modo de solo lectura** `settings/statistics.sqlite3`, tablas `book(id, md5, title, authors, last_open)` y `page_stat_data(id_book, page, start_time, duration, total_pages)`. El `device_id` no sale de la BD sino de `G_reader_settings`.
- **Aplicación en vivo** de resaltos remotos: `ui.annotation:addItem`, evento `AnnotationsModified`, y verificación con crengine (`isXPointerInDocument`, `getTextFromXPointers`, `findAllText`).

## 5. Motor de sincronización

Un trabajo a la vez, prioridades `auto 100 / manual 200 / lifecycle 300`, agrupación por familia. Las fases de la sincronización por libro son: **emparejar → estadísticas → anotaciones → marcadores → estado → progreso**, y cada fase se acusa en la bandeja **después** de guardar estado. El barrido completo de la biblioteca es **solo manual**. Sin conexión, el trabajo se acumula hasta que hay red (`wifi_session.willRerunWhenConnected`).

## 6. Catálogo, descarga y actualización

- Descargas: staging en `<raíz>/.bookorbit-tmp/`, verificación del MD5 parcial contra `x-bookorbit-file-hash`, renombrado atómico.
- Autoactualización: `GET /plugin/version` (cada 24 h como máximo) → `GET /plugin/package` → se exige `main.lua` → intercambio atómico de carpetas. **No hay verificación de firma ni de checksum** del zip.

## 7. Inventario de renombrado

- **1.796 apariciones** de `bookorbit` (sin distinguir mayúsculas) en 93 archivos; **87 archivos** llamados `bookorbit_*.lua`; la carpeta `bookorbit.koplugin`; 3 SVG; todas las especificaciones y helpers.
- Debe cambiar (cosmético / estado local): nombre de carpeta y `name`, `require("bookorbit_*")` (~300 sitios), `_meta.lua`, textos de menú, ids del dispatcher, `PluginShare.bookorbit_*`, la clave `bookorbit` de `G_reader_settings`, nombres de archivos de estado, SQLite, carpetas de bandeja/caché, archivo de aprovisionamiento, artefactos de actualización, ids y marcadores del anclaje de menú, nombres de recursos, el id del atajo, los campos de sidecar y ~190 cadenas visibles o de log.
- **Es contrato wire (no es cosmético)**: base `/api/v1`, las rutas `/koreader/...`, las cabeceras `x-auth-user`/`x-auth-key`/`x-bookorbit-*`, el envelope de dispositivo, los cuerpos, los nombres de campos de servidor (`serverVersion`, `pluginVersion`, `capabilities`, `libraryVersion`, …), el **sentinela de reset** `device_id == "bookorbit-web"`, los nombres de capacidades, los campos del archivo de aprovisionamiento y el sondeo de login.

## 8. Infraestructura de pruebas

No usa busted: cada especificación es un script LuaJIT independiente con `assert`, que apunta con `package.path` a una carpeta llamada `koreader-plugin/` y sustituye los módulos de KOReader con stubs. Helpers: `fake_scheduler`, `fake_sqlite`, `real_sqlite`, `sweep_harness` (cliente API que graba las llamadas), `temp_filesystem`, `offline_catalog`, `online_catalog`, `other_time_zones` (repite la prueba en PST e IST). Unas 31 especificaciones codifican formas de respuesta del servidor (candidatas a pruebas de contrato contra un puente simulado); las otras ~90 son reglas puras y deberían sobrevivir al renombrado.
