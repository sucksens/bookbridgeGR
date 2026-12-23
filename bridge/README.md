# Puente bookbridgeGR (F2–F3)

Servicio externo que implementa el contrato HTTP del plugin `bookbridgeGR` y lo traduce a la API REST de **Grimmory 3.7.0** (manera B: no escribe en la base de datos). Python 3.13, solo biblioteca estándar.

## Arranque con Docker Compose

```bash
docker compose --profile bridge up -d --build
```

- Página de enlace: <http://localhost:8080/> (enlaza la cuenta de Grimmory y las credenciales KOReader).
- Salud: `/healthz`.
- Datos persistentes: volumen `bridge-data` (`/data/bridge.sqlite3`).
- La biblioteca de pruebas se monta en `/books:ro` para el conversor de posiciones; si un EPUB no está ahí, se descarga por API y se cachea en memoria.
- Variables: `GRIMMORY_BASE_URL` (por defecto `http://grimmory:6060`), `BRIDGE_DATA_DIR`, `BRIDGE_SECRET`, `BRIDGE_PORT`, `BRIDGE_PLUGIN_DIR`, `BRIDGE_INDEX_TTL`, `BRIDGE_INDEX_REFETCH_MIN`.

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
| `GET /plugin/version` | `serverVersion` (`0.5.1`), `pluginVersion` (leído de `main.lua`) y `capabilities` (`bookStateEditTimes`, `sidecarState`, `annotationPendingBooks`, `bookmarkSync`) |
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
| `GET /plugin/catalog/root` | `{"sections": []}` (el catálogo llega en F4) |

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
- **Pendientes** (`annotations/pending`): para cada hash EPUB consulta anotaciones, notas y marcadores de Grimmory; devuelve el hash si hay enlaces sin confirmar, borrados pendientes o cualquier diferencia entre Grimmory y lo último confirmado por el dispositivo.
- **Espejo en la pestaña Notes (`book_notes` de Grimmory)**: un subrayado con nota también se guarda en `/api/v1/book-notes` (título = texto subrayado normalizado, recortado a 255; contenido = la nota), que es lo que muestra la pestaña **Notes** del detalle del libro en Grimmory. La relación se guarda en el enlace (`book_note_id`, `mirror_content`). Editar o borrar esa nota en la web se adopta en la nota del subrayado (y llega a KOReader como `edit`; borrarla deja el subrayado sin nota); cambiar o borrar la nota en KOReader actualiza/borra la nota espejo. Las notas libres creadas directamente en la pestaña Notes sin subrayado no tienen posición y no se envían a KOReader. Los subrayados sin nota no se espejan aquí (sí aparecen en **Notebook**).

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

### Progreso

El progreso sigue delegado en el endpoint kosync nativo de Grimmory, que convierte xpointer → CFI al guardar y CFI → xpointer al espejar el progreso web. El conversor propio se usa para subrayados y marcadores.

## Pruebas

```bash
python -m unittest discover -s bridge/tests -v
```

27 pruebas: cifrado y registro; enlace/auth (rotación del refresh y recarga de credenciales); versión/paquete; índice hash por rangos con paginación; progreso; conflictos de estado/valoración; sesiones de lectura (deduplicación, agrupación, descarte y reintento); conversor xpointer ↔ CFI (puntos, rangos, índices por hermanos, forma heredada, errores); intercambio de subrayados y marcadores contra una Grimmory falsa (subida, edición, borrado en ambos lados, acuses verificados y sin verificar, identidad adoptada, túmulos, `positionIncompatible` para PDF, CFI duplicado, espejo de notas en `book-notes` en ambos sentidos); y servidor HTTP completo.

Además se validó contra la instancia real de Grimmory 3.7.0 del compose: sesiones creadas y deduplicadas, anotaciones y marcadores subidos y recuperados con el CFI/xpointer esperado, edición web entregada como `edit`, anotación y marcador web entregados como `add` y acusados, y limpieza de los datos de prueba.
