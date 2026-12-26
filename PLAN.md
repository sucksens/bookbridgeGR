# Plan de implementación — bookbridgeGR

> Plugin de KOReader para Grimmory 3.7.0 mediante un puente externo · **manera B (API)**
> Versión 2 · 2026-12-23 · Uso personal
>
> **Estado:** entorno Docker levantado y **fases 0–6** completadas el 2026-12-23: **F0** entorno, **F1** bifurcación y renombrado del plugin (`v0.3.1`, 128/128), **F2** puente `bookbridgeGR` (enlace, índice hash, progreso y estado/valoración), **F3** (`v0.5.2`): estadísticas de lectura como sesiones, conversor xpointer ↔ CFI, intercambio bidireccional de subrayados y marcadores con acuses y capacidades; **F4** (`v0.6.0`): catálogo completo (raíz, listas con orden/filtros/búsqueda, secciones de autores/series/estanterías, `books/device`, ficha, descargas, miniaturas/fotos y cambios de estado/valoración); **F5** (`v0.8.1`): manifiesto paginado por cursor y tablero completo (`dashboard`, `discover`, `sections`, highlight del día, mapa de calor, «hace un año», zona horaria de `TZ`); y **F6** (`v0.9.0`): endurecimiento (reintentos con retroceso, cola durable de sesiones, caché de catálogo, backups automáticos y CLI, healthcheck y servidor más robusto, imagen Docker final). Lotes A+B de rendimiento del cliente (persistencia runtime, flush sin cambios, índice del outbox, peticiones agrupadas y caché de delivery-settings) implementados el 2026-12-23 y publicados en v0.9.1 con 132/132 especificaciones del plugin; **v0.9.3** añade el botón Wi‑Fi de tres estados en Inicio y arregla el arranque del contenedor para usar de verdad el perfil Emulator (133/133); pendientes los Lotes C–E y la validación en el teléfono antes de v0.10.0. Resultados en `docs/entorno-local.md` §9, `koreader-plugin/README.md` y `bridge/README.md`. Pendiente: prueba en Kindle real, repaso visual en noVNC y, cuando se retomen, formatos alternativos y PDF (`docs/plan-formatos-y-pdf.md`).

## 0. Decisiones tomadas y resumen

| Decisión | Valor |
|---|---|
| Acercamiento a Grimmory | **Manera B**: el puente usa la API REST de Grimmory (JWT) y sus endpoints kosync nativos. Sin escrituras en la base de datos |
| Nombre | **`bookbridgeGR`** — sin la marca de Grimmory ni de BookOrbit |
| Identificadores donde no valen mayúsculas | Carpeta `bookbridgegr.koplugin`, `name = "bookbridgegr"`, módulos `bookbridgegr_*.lua`, clave de ajustes `bookbridgegr`, imagen Docker `bookbridgegr/bridge` |
| Uso | Personal |
| Entorno de desarrollo y pruebas | Docker Compose en este repositorio: Grimmory 3.7.0 + MariaDB + puente + KOReader en el navegador |

**Qué se construye.** Tres piezas:

1. **Plugin para KOReader** (`bookbridgegr.koplugin`): bifurcación del plugin de BookOrbit, renombrada y con la atribución que exige su licencia. Habla el mismo protocolo que habla hoy; no se rediseña.
2. **Puente** (`bookbridgegr`): servicio externo que implementa ese protocolo y lo traduce a la API de Grimmory. Es lo único que toca Grimmory.
3. **Entorno local**: `docker-compose.yml` con una instancia de Grimmory 3.7.0 para pruebas, el puente y KOReader con el plugin montado desde el repo. Ver `docs/entorno-local.md`.

**Lo que el plugin sincroniza** (sale de leer el código de `bookorbit/bookorbit/koreader-plugin`, v2.7.0): progreso bidireccional con aviso de conflicto, estado y valoración, tiempo de lectura a partir de las estadísticas por página de KOReader, subrayados y marcadores bidireccionales, catálogo con descargas y miniaturas, y el tablero de inicio.

**Hallazgos que condicionan el diseño**

| # | Hallazgo | Consecuencia |
|---|---|---|
| 1 | El hash de archivo de Grimmory (`FileFingerprint.generateHash`) es el mismo algoritmo que `util.partialMD5` de KOReader: MD5 de bloques de 1024 B en el offset 0 y luego en `1024·4^i`, i = 0…10 (el desplazamiento −2 de i = −1 se enmascara a 0) | Un libro del Kindle se empareja con el de la biblioteca de forma exacta |
| 2 | Grimmory ya trae sync KOReader nativo, pero **solo de progreso**, con un solo slot por usuario y libro y credenciales propias (`koreader_user`) | Cubre poco; el puente tiene que poner el resto |
| 3 | La API REST ya cubre estado, valoración, subrayados, marcadores, sesiones, catálogo, descargas y estadísticas | La manera B tiene mucho trabajo ya hecho |
| 4 | La API no permite resolver hash → libro (el DTO `BookFile` no expone `currentHash`), ni da tokens de API (JWT de 2 h y refresh que rota), ni garantiza idempotencia | Son los huecos que cubre el puente (§8.3, §8.4) |
| 5 | Convertir posiciones de subrayados entre KOReader y el lector web exige **el archivo EPUB** | El puente monta la biblioteca en solo lectura |
| 6 | El plugin de BookOrbit es **AGPL-3.0 con términos adicionales** | Obliga a «Powered by BookOrbit» visible, aviso de versión modificada, código fuente y no usar la marca BookOrbit como nombre. El renombrado a `bookbridgeGR` lo cumple |
| 7 | **KOReader no publica build para Windows**; el AppImage de Linux, lanzado con `reader.lua` directamente sin `KO_MULTIUSER` ni `APPIMAGE` (el `AppRun`/`koreader.sh` exporta `KO_MULTIUSER=1` y elige Desktop, sin Wi‑Fi), arranca con el perfil Emulator (tela electrónica, Wi‑Fi y suspensión simulados) | Las pruebas locales corren KOReader en Docker y se ven en el navegador |

**Tamaño.** Solo progreso y estado: unas 5–6 semanas. Sincronización completa (estadísticas, subrayados y marcadores): 8–9 semanas. Producto completo con catálogo y tablero: 12–14 semanas, para una persona a tiempo completo. Detalle en §10.

## 1. Objetivo y alcance

**Objetivo.** Que un Kindle con KOReader sincronice con una instancia de Grimmory 3.7.0 lo que el plugin de BookOrbit sincroniza con su servidor: sin modificar Grimmory y con el plugin hablando el mismo protocolo.

**Dentro del alcance**

- Progreso de lectura en ambas direcciones, con aviso de conflicto.
- Estado de lectura y valoración personal en ambas direcciones.
- Tiempo de lectura: las estadísticas por página de KOReader convertidas en sesiones de Grimmory.
- Subrayados y marcadores bidireccionales.
- Catálogo, fichas, descargas y miniaturas; tablero de inicio.
- Autoactualización del plugin desde el puente.

**Fuera del alcance (por ahora)**

- Reseñas personales: Grimmory no las tiene (sus «reviews» son de proveedores de metadatos). El puente acepta el campo y lo ignora.
- Subrayados en PDF: Grimmory los guarda en una tabla aparte (`pdf_annotations`); se deja para más adelante.
- Variantes de entrega de EPUB («audioless») y ajustes por dispositivo: no aplican a Grimmory.
- Audiolibros y cómics.
- Modificar Grimmory.

**Por qué no se escribe en la base de datos.** Se valoró. Grimmory lleva 150 migraciones Flyway en menos de un año; escribir en `user_book_progress`, `reading_sessions`, `annotations` y `book_marks` obligaría a replicar a mano sus reglas (escritura dual de progreso, derivación de estado, permisos por biblioteca, convención horaria) y a revisar el esquema en cada actualización. Por API todo eso lo hace la propia aplicación.

## 2. Arquitectura

```
Kindle · KOReader + bookbridgegr.koplugin      (o KOReader en Docker, en pruebas)
   │  HTTPS · x-auth-user / x-auth-key
   │  /api/v1/koreader/…   — mismo contrato que el plugin de BookOrbit
   ▼
Puente bookbridgegr
   • Transporte: los endpoints del plugin
   • Reglas de sincronización (conflictos, marcas de agua, deltas, borrados, sesiones)
   • Registro propio (SQLite): índice hash, correspondencias, deduplicación, túmulos
   • Conversor de posiciones xpointer ↔ CFI (lee el EPUB)
   ▼  HTTP + JWT (refresh cifrado en el registro)      ── solo perfiles: bridge
Grimmory 3.7.0 ──▶ MariaDB «grimmory»
   ▲  /api/v1/**  (JWT)  ·  /api/koreader/**  (credenciales KOReader)
   └─ volumen /books en solo lectura (para el conversor)
```

| Componente | Papel |
|---|---|
| Plugin `bookbridgegr.koplugin` | Interfaz en KOReader y cliente del contrato. Bifurcación mínima del original |
| Puente `bookbridgegr` | Implementa el contrato hacia el plugin y habla con Grimmory por API |
| API de Grimmory | Hace el trabajo real: permisos, validaciones, efectos colaterales, posición del lector web, sesiones, subrayados, catálogo |
| `docker-compose.yml` | Grimmory + MariaDB + puente + KOReader, todo local |

Detalle del entorno en `docs/entorno-local.md`.

## 3. Puntos de partida

### 3.1 Contrato del plugin original (v2.7.0)

- Unos 100 archivos Lua; el núcleo de sincronización son 24 módulos. El resto es catálogo, descargas, tablero y kit de interfaz.
- Ciclo de vida: al abrir un libro descarga el progreso; cada 3 pasos de página envía (antirrebote 10 s); al cerrar o suspender captura el estado del libro en una bandeja duradera y la drena; el barrido de toda la biblioteca es solo manual.
- Fases por libro: emparejar → estadísticas → anotaciones → marcadores → estado → progreso. Cada fase se confirma solo cuando el servidor responde.
- Autenticación: `x-auth-user` y `x-auth-key`, donde la clave es el **MD5 de la contraseña** (convención kosync). Sin bearer token.
- El plugin se degrada según las **capacidades** que el servidor anuncia en `GET /plugin/version` (13 nombres). Así el puente se puede construir por fases sin romper el plugin.
- La autoactualización **no verifica firma ni checksum** del zip.
- Evidencia línea a línea en `docs/referencia-plugin-bookorbit.md`.

### 3.2 Grimmory 3.7.0

- Java 25 / Spring Boot 4, Angular, MariaDB (base `grimmory`), Flyway, AGPL-3.0. En las versiones antiguas el paquete se llama `org.booklore` y la base `booklore`.
- Tres autenticaciones separadas: cuenta principal (JWT de 2 h; refresh de 30 días que rota en cada uso y no vale en los 2 primeros minutos), credenciales KOReader (tabla `koreader_user`, solo válidas en `/api/koreader/**`), y credenciales de OPDS/Kobo/Komga.
- Dos «slots» de progreso por fila de `user_book_progress`: el del lector web (`epub_progress`, en CFI) y el de KOReader (`koreader_progress`, en xpointer). Al guardar uno, el backend espeja el otro leyendo el EPUB del disco.
- El login y el refresh tienen límite de tasa por IP y por usuario.
- Detalle y rutas de fuente en `docs/inventario-grimmory-3.7.0.md`.

### 3.3 Licencia

El plugin de BookOrbit es **AGPL-3.0 con términos adicionales no permisivos** (`ADDITIONAL_TERMS.md`). Con lo decidido:

- **`bookbridgeGR` no usa la marca BookOrbit** como nombre ni identidad: cláusula de marca cumplida.
- Uso personal: el puente y el plugin pueden quedar bajo AGPL-3.0 y la oferta de código fuente se cumple teniéndolo. Si algún día se comparte o se pone detrás de una red pública, añadir a la página «Acerca de» el aviso de versión modificada con su fecha y la oferta de fuente de la versión instalada.
- Lo que **no** se puede quitar: la página «Acerca de» del plugin muestra «Powered by BookOrbit», el copyright, el enlace a `https://github.com/bookorbit/bookorbit` y la mención de la licencia. La licencia hace del cumplimiento la condición para modificar el material, lleve o no otro nombre.
- Si el puente reutiliza código Java de Grimmory (el conversor de posiciones, §5.2), queda bajo AGPL-3.0 de Grimmory también.
- No es asesoría legal.

## 4. Qué debe servir el puente

### 4.1 Transporte y login

- Base `/api/v1/koreader/…`; el plugin añade `/api/v1` a la dirección configurada. Admite subrutas.
- `x-auth-user` y `x-auth-key` en todas las peticiones, incluidas las descargas.
- Sondeo de login: `GET /api/v1/koreader/users/auth` → 200 con credenciales válidas; **401 o 403** sin ellas (un 404 le dice al plugin «no es un servidor compatible»).
- El plugin nunca envía más de 900 KiB por petición. JSON con arrays vacíos como `[]`.
- Descargas: código 200 exacto, `Content-Length` exacto, cabecera `x-bookbridgegr-file-hash` con el MD5 parcial del archivo.
- Con un 401 el plugin **no** cierra sesión: solo avisa. El puente no debe esperar que el usuario vuelva a iniciar sesión solo.

### 4.2 Endpoints por prioridad

Bajo `/api/v1/koreader`:

| Prioridad | Endpoints | Fase |
|---|---|---|
| Imprescindible | `GET users/auth` · `GET syncs/progress/{hash}` · `PUT syncs/progress` · `POST plugin/match-check` · `GET plugin/version` | F2 |
| Imprescindible | `POST plugin/book-states` · `POST plugin/progress` · `POST plugin/sweeps` | F2 |
| Importante | `POST plugin/page-stats` · `plugin/annotations/exchange` · `annotations/pending` · `annotations/exchange-ack` | F3 |
| Importante | `plugin/bookmarks/exchange` · `bookmarks/exchange-ack` | F3 |
| Importante | Catálogo mínimo: `GET plugin/catalog/root` · `catalog/books` · `catalog/books/query` · `catalog/books/{id}` · `catalog/files/{id}/download` · `catalog/books/{id}/thumbnail` · `PUT catalog/books/{id}/read-status` · `…/rating` · `GET plugin/package` | F4 |
| Deseable | `catalog/sections/{sección}` · `catalog/dashboard` · `catalog/dashboard/discover` · `catalog/authors/{id}/photo` | F4–F5 |
| Deseable | `catalog/manifest` · `catalog/books/device` · `catalog/dashboard/sections/{tipo}` | F5 |
| No implementar | `plugin/annotations` (ruta antigua de subida) · `delivery-settings` | — |

Mientras no exista el catálogo, el puente responde a sus rutas con listas vacías, no con errores. **Por confirmar** en F1 cómo se comporta el plugin frente a un puente mínimo así.

### 4.3 Capacidades que anuncia el puente en cada fase

| Capacidad | Se anuncia en | Por qué |
|---|---|---|
| `bookStateEditTimes` | F2 | El registro guarda el instante exacto de cada edición |
| `sidecarState`, `annotationPendingBooks` | F3 | Van con el intercambio de anotaciones |
| `bookmarkSync` | F3 | Va con los marcadores |
| `catalogBooksQuery`, `catalogDeviceBooks`, `catalogListsV2` | F4 | Listas con «no está en este dispositivo», libros del dispositivo, paginación por offset |
| `catalogPublishedSort` | F4 | Solo si se puede ordenar por fecha de publicación |
| `catalogBulkManifest`, `catalogDashboardSections` | F5 | Manifiesto y secciones del tablero |
| `readAloudDeliveryVariants`, `readAloudDeliverySettings`, `annotationExchangeLongText` | Nunca | Grimmory no tiene variantes de entrega y limita el texto a 5000 caracteres |

### 4.4 Reglas que el puente debe implementar

**Emparejamiento (`match-check`).** Recibe hasta 500 hashes y devuelve por cada uno `bookId`, `bookFileId` y `positionCompatible: true`. Emparejar por hash exacto implica mismo archivo, así que las posiciones son compatibles. Devuelve también `libraryVersion`: un token que cambia cuando cambia la biblioteca, para que el plugin no repita la consulta durante 24 h.

**Progreso.** `percentage` viaja de 0 a 1. `progress` es una cadena opaca: un xpointer en documentos reflowables, o el número de página en paginados. Vacío = «salta por porcentaje», y el plugin lo admite: es la salida cuando el puente no pueda convertir una posición. El conflicto lo decide el plugin con marcas de tiempo. Para comunicar un reinicio hecho en la web, el puente sirve el centinela `device = "web"`, `device_id = "bookbridgegr-web"`, `percentage = 0`, `progress` = `"1"` o `"/body/DocFragment[1]/body"`.

**Estado y valoración (`book-states`).** El plugin envía su cambio y aplica lo que el servidor devuelva, así que la regla de conflicto es del puente: gana el cambio más reciente por fecha natural; en empate del mismo día conserva el valor del servidor, salvo «terminado» o «en pausa» desde el dispositivo, que vencen a «leyendo».

| Lado dispositivo (plugin) | Grimmory `read_status` |
|---|---|
| `reading` | `READING` |
| `complete` | `READ` (+ `date_finished`) |
| `abandoned` | `PAUSED` (decisión tomada en F2) |
| catálogo: `unread`, `reading`, `on_hold`, `read`, `skimmed`, `rereading`, `abandoned` | `UNREAD`, `READING`, `PAUSED`, `READ`, `PARTIALLY_READ`, `RE_READING`, `ABANDONED` |
| catálogo: `want_to_read` | Sin equivalente; Grimmory lo expresa con una estantería (**decisión pendiente**) |

**Tiempo de lectura (`page-stats`).** Lotes de 500 eventos de un mismo libro: página, instante de inicio, duración y total de páginas. El plugin **no envía identificadores de evento**; la deduplicación es del puente.

**Subrayados.** Identidad = `md5(fecha_hora | posición_inicial)`. Subida = upsert por identidad; los borrados los infiere el puente comparando con la lista completa de claves. Hacia el dispositivo, operaciones `add`, `edit` y `delete`, con acuses.

## 5. Piezas del puente

### 5.1 Registro propio (SQLite)

Grimmory no guarda el estado que el protocolo necesita; el puente lo mantiene:

| Tabla | Contenido |
|---|---|
| `account` | URL base, usuario de Grimmory, credenciales KOReader |
| `token` | Access token y refresh token cifrados (clave en `BRIDGE_SECRET`) |
| `match` | hash → libro, archivo, formato, fecha de verificación |
| `library_version` | Token actual y cuándo se calculó |
| `book_state` | Estado del servidor conocido, cuándo cambió, porcentaje enviado, reinicio pendiente |
| `stats_event` | Eventos ya ingeridos, con clave natural (usuario, libro, dispositivo, instante, página) |
| `session` | Sesiones derivadas y si están abiertas, cerradas o enviadas |
| `annotation`, `bookmark` | Clave del dispositivo ↔ id en Grimmory, versión, túmulos de borrado |

### 5.2 Conversor de posiciones

Los subrayados de Grimmory se identifican por un **CFI** (lector web); el plugin envía **xpointers** de crengine. Convertir exige leer el EPUB.

- **Implementación (F2):** el puente está escrito en **Python 3.13, solo biblioteca estándar**; no reutiliza las clases Java de Grimmory.
- **Progreso:** no necesita conversor propio. El puente reenvía el xpointer al endpoint kosync nativo de Grimmory, que convierte xpointer → CFI al guardar y CFI → xpointer al espejar el progreso del lector web (validado en F2).
- **Subrayados (F3, decidido e implementado):** conversor propio portado a Python (`bridge/epubcfi.py`) desde las clases Java de Grimmory (`CfiConverter`/`CfiParser`/`EpubCfiService`), con `xml.etree` en lugar de jsoup. Se lee el EPUB del volumen `/books` o, si no está, se descarga por API. Hallazgo al validar contra crengine real: los `[N]` de un xpointer cuentan hermanos del mismo tag bajo su padre (no es el N-ésimo tag del documento, como asumía el último segmento indexado de Grimmory); el port implementa la semántica de crengine. Los rangos se escriben como CFI estándar de tres tramos (`P,S,E`) y se lee también la forma heredada de dos tramos.
- Acceso al EPUB: el volumen `./libros_pruebas:/books:ro` que ya monta el compose, o descarga por API con caché en memoria.

Si la conversión falla para un libro, se responde `positionIncompatible` y ese libro sigue solo con progreso por porcentaje.

### 5.3 Constructor de sesiones

Grimmory no guarda eventos por página: guarda **sesiones**. El puente convierte unas en otras con las reglas del lector web:

1. Descartar eventos ya ingeridos (con la clave natural).
2. Ordenar por instante; cortar sesión nueva cuando el hueco supera **5 minutos** de inactividad.
3. Duración = suma de las duraciones de los eventos; fin = inicio del último evento + su duración.
4. Progreso inicial y final = página / total · 100, con dos decimales.
5. Descartar sesiones de menos de **30 segundos** (configurable).
6. `book_type` = el del archivo emparejado; `duration_formatted` con el mismo formato que la web (`1h 2m 3s`).

### 5.4 Identidad y borrados de anotaciones y marcadores

- Grimmory borra de forma física y su identidad es (usuario, libro, CFI). El registro guarda la correspondencia clave ↔ id y **túmulos** de lo borrado, para no resucitar anotaciones y para poder comunicar borrados a otros dispositivos.
- Ampliar un subrayado cambia su CFI: el puente lo trata como mover (borrar el antiguo, crear el nuevo).
- Estilos: `lighten → highlight`, `underscore → underline`, `strikeout → strikethrough`; `invert` es pérdida (propuesta: `highlight` con color oscuro). Color `#RRGGBB`, texto y nota recortados a 5000 caracteres.

## 6. Matriz función → Grimmory (manera B)

| Función del plugin | Cómo la cubre el puente por API |
|---|---|
| Login | Comprueba contra la copia local de `GET /api/v1/koreader-users/me` (usuario, `passwordMD5`, `syncEnabled`) |
| Emparejar | Sin API directa: ver §8.3 (índice hash) |
| Leer progreso | `GET /api/v1/books/{id}` (progreso del lector web) o `GET /api/koreader/syncs/progress/{hash}` (progreso nativo KOReader) |
| Escribir progreso | `POST /api/v1/books/progress` con **`fileProgress`** + `bookFileId` (CFI del conversor; el campo legado `epubProgress` deja el progreso por archivo atrasado) o `PUT /api/koreader/syncs/progress` |
| Estado y valoración | `POST /api/v1/books/status` · `PUT /books/personal-rating` · `POST /books/reset-personal-rating` |
| Tiempo de lectura | `POST /api/v1/reading-sessions` |
| Subrayados | CRUD `/api/v1/annotations` |
| Marcadores | CRUD `/api/v1/bookmarks` |
| Barrido | Contabilidad en el registro |
| Catálogo y listas | `GET /api/v1/books/page` (cursor, facetas, orden, búsqueda) · `/books/facets` · `/shelves` · `/libraries` · `/authors` |
| Ficha de libro | `GET /api/v1/books/{id}` · `/books/batch?ids=` |
| Miniaturas | `GET /api/v1/media/book/{id}/thumbnail` |
| Descargas | `GET /books/{id}/download` o `/books/{id}/content?bookType=` |
| Tablero | `GET /api/v1/user-stats/reading/*` (requiere permiso `canAccessUserStats`) |
| Manifiesto, libros en dispositivo | Composición del puente sobre lo anterior |
| Versión y paquete | El puente sirve su propio zip |

## 7. Puente: diseño de la manera B

### 7.1 Enlace de la cuenta (una vez)

Página web del puente:

1. Se introducen URL de Grimmory, usuario y contraseña. El puente hace `POST /api/v1/auth/login`, guarda el **refresh token cifrado** y descarta la contraseña.
2. Llama a `GET /api/v1/koreader-users/me`. Si la cuenta no tiene credenciales KOReader, las crea con `PUT /api/v1/koreader-users/me` y habilita la sincronización (la cuenta necesita el permiso de sync KOReader).
3. **El plugin inicia sesión con esas mismas credenciales KOReader** (las que se crean en la página KOReader de los ajustes de dispositivo de Grimmory). El puente las comprueba contra su copia; si fallan, las vuelve a leer de Grimmory antes de rechazar.

### 7.2 Cuidados con los tokens

- El access token dura 2 horas; el refresh **rota en cada uso** y no vale durante los 2 minutos siguientes. Refrescar en exclusión mutua y guardar el token nuevo antes de seguir.
- Login y refresh tienen límite de tasa: nunca reintentar el login en bucle; ante un 429, retroceder.
- En instancias con login forzado por OIDC, el login por contraseña se rechaza para quien no es administrador: la manera B no puede enlazar la cuenta en ese caso. Si aparece, se documenta como limitación (alternativa: iniciar sesión el administrador y transferir el refresh token).

### 7.3 Índice hash (decisión tomada: opción B3)

**Implementado B3 en F2** y validado: el MD5 parcial calculado con peticiones `Range` (0, 1024, 4096, …) coincide con `book_file.current_hash` en los 6 libros de pruebas, sin acceso a la base de datos. El resultado se guarda en el registro del puente con un `libraryVersion` derivado del propio índice. Coste real: unas 6 peticiones por libro (menos en libros pequeños). El índice se refresca cada `BRIDGE_INDEX_TTL` segundos (60 por defecto) y al instante si llega un hash desconocido y el índice tiene más de `BRIDGE_INDEX_REFETCH_MIN` (10 s).

| Opción | Cómo | Estado |
|---|---|---|
| B1 Lectura mínima de la base de datos | Un único `SELECT` de solo lectura a `book_file` | Descartada |
| B2 Mejora en Grimmory | Exponer `currentHash` en el DTO `BookFile` | Petición al proyecto; sigue siendo la solución limpia a futuro |
| **B3** Sin tocar la base de datos | MD5 parcial por 12 peticiones `Range` de 1 KB a `/books/{id}/content` | **Elegida y en uso** |

No se empareja por título y autor sin verificar el hash: un emparejamiento equivocado adjuntaría el progreso y los subrayados al libro que no es.

### 7.4 De masivo a individual, idempotencia y cola

- La API solo tiene endpoints individuales. El puente reparte cada lote en llamadas con concurrencia baja (2–4), tiempo de espera y reintentos con retroceso ante 5xx y 429.
- En F2/F3 las peticiones del plugin (progreso, estado, `page-stats`, intercambio de subrayados y marcadores) se resuelven de forma síncrona contra Grimmory, con deduplicación y túmulos en el registro para que los reintentos sean idempotentes. **F6 (v0.9.0)** añade la cola durable de sesiones (drenaje en segundo plano con retroceso y reconciliación) y reintentos acotados en `GrimmoryClient` para métodos idempotentes; progreso, estado/valoración y subrayados/marcadores siguen síncronos porque su respuesta es la verdad del servidor y el plugin ya tiene bandeja persistente.
- La idempotencia la pone el registro del puente: Grimmory no la ofrece.

### 7.5 Límites conocidos

- **Sesiones de solo añadir**: como no hay `PUT` ni `DELETE`, solo se envía una sesión cuando está cerrada. Si llegan eventos tardíos de una ventana ya enviada, se crea una sesión adicional solapada.
- **Fechas del servidor**: Grimmory pone la hora actual al cambiar un estado, no la del dispositivo. El puente detecta los cambios de la web comparando con lo último que vio y resuelve conflictos con su registro.
- **Fechas de creación de anotaciones**: las pone Grimmory; el registro conserva la fecha original del dispositivo.
- **Tablero**: sin el permiso `canAccessUserStats`, se devuelven vacíos.
- **Claves de facetas y orden**: se descubren en tiempo de ejecución con `GET /api/v1/books/facets` (por confirmar en F0).

## 8. Trabajo sobre el plugin (común)

### 8.1 Bifurcación mínima

- Bifurcar **con el historial** de Git, para conservar los avisos de copyright y poder fusionar cambios del proyecto original.
- Cambiar solo la identidad del producto y los nombres propios de red del plugin. El resto del contrato (rutas, `x-auth-*`, nombres de campo y capacidades) se mantiene igual que en el original; así las correcciones del proyecto original entran con poco conflicto. Las cabeceras `x-bookorbit-*` pasan a `x-bookbridgegr-*` y el centinela `bookorbit-web` a `bookbridgegr-web`; el puente replica los nombres nuevos y el plugin deja de ser compatible con un servidor BookOrbit original.
- Automatizar el renombrado con un script idempotente (`tools/rebrand.py`): tras fusionar cambios del original se vuelve a ejecutar y se repiten las pruebas.

### 8.2 Qué cambia y qué no

| Cambia (identidad, estado local y nombres propios de red) | No cambia (resto del contrato) |
|---|---|
| Carpeta `bookbridgegr.koplugin`, campo `name` | Base `/api/v1` y rutas `/koreader/…` |
| Prefijo de módulos: 87 archivos `bookorbit_*.lua` → ~300 `require` | Cabeceras `x-auth-user`, `x-auth-key` |
| Clave de ajustes `G_reader_settings.bookbridgegr`, archivos de estado, bandeja, cachés | Envelope de dispositivo y cuerpos |
| Ids de menú, dispatcher y atajo de gesto (para convivir con el plugin original) | `serverVersion`, `pluginVersion`, `capabilities`, `libraryVersion`, `manifestVersion` |
| Textos visibles y de log (~190 cadenas) | Nombres de capacidades |
| SVG de recursos | Campos del archivo de aprovisionamiento |
| Cabeceras `x-bookorbit-*` → `x-bookbridgegr-*` y centinela `bookorbit-web` → `bookbridgegr-web` | — |

Total: 1.796 apariciones de «bookorbit» en 93 archivos.

### 8.3 Atribución y licencia

- Mantener `LICENSE`, `NOTICE` y `ADDITIONAL_TERMS.md` dentro del plugin y del repo.
- La página «Acerca de» muestra, de forma prominente: «Powered by BookOrbit», copyright, enlace al proyecto original, mención de la licencia y aviso de versión modificada con su fecha.
- El nombre del plugin es `bookbridgeGR` / `bookbridgegr`: no usa «BookOrbit» ni «Grimmory». Donde se mencione a qué sincroniza, decir «sincronización con Grimmory», sin logos ni nombres de producto como identidad.

### 8.4 Adaptaciones funcionales

- Textos de inicio de sesión: indicar que se usan las credenciales KOReader de Grimmory.
- Zip preconfigurado: el puente lo genera con `bookbridgegr_provision.lua` (misma forma que el original).
- **Verificación de integridad en la autoactualización**: el original no comprueba nada del zip. La bifurcación añade un campo opcional `pluginSha256` en `/plugin/version` y lo verifica antes de instalar.
- Sin adaptaciones para variantes de entrega: el plugin ya las oculta si el servidor no anuncia las capacidades.

### 8.5 Pruebas

- Migrar las ~127 especificaciones (scripts LuaJIT independientes; solo cambia la ruta del `package.path`).
- Las ~90 de reglas puras deben pasar sin cambios. Las ~31 que codifican formas de respuesta del servidor se convierten en **pruebas de contrato del puente**: el puente debe responder exactamente lo que esas pruebas esperan.
- Prueba de integración: el cliente HTTP real del plugin (Lua) contra el puente en un contenedor.
- En entorno: KOReader en Docker (perfil Emulator) contra el puente; al final, un Kindle real.

## 9. Entorno local de desarrollo y pruebas

Resumen; detalle en `docs/entorno-local.md`.

- **`docker-compose.yml`** en la raíz: `mariadb` (`lscr.io/linuxserver/mariadb:11.4.8`) y `grimmory` (`grimmory/grimmory:v3.7.0`), con el compose oficial como base; `bridge` (perfil `bridge`); `koreader` (perfil `koreader`, depende de `bridge`).
- Puertos: 6060 Grimmory (y `/api/docs`), 8080 puente, 6080 KOReader por noVNC.
- Red interna: el plugin usa `http://bridge:8080` desde el contenedor.
- **KOReader no tiene build para Windows.** Propuesta: el AppImage oficial extraído en un contenedor con Xvfb + x11vnc + noVNC. `tools/koreader/start.sh` lanza `reader.lua` directamente sin `KO_MULTIUSER` (el `AppRun`/`koreader.sh` exporta `KO_MULTIUSER=1` y elegiría el perfil Desktop, sin interruptor de Wi‑Fi), así que corre con el perfil **Emulator**: tela electrónica, Wi-Fi simulado (apagar/encender el Wi-Fi emite `NetworkDisconnected`/`NetworkConnected` con 2 s de retraso) y suspensión simulada. Sirve para probar el ciclo de vida sin red y el encolado.
- El plugin se monta desde el repo en `/koreader-data/plugins/bookbridgegr.koplugin`; reiniciar KOReader para recargarlo.
- `./libros_pruebas` la ven los tres contenedores con los mismos bytes: `grimmory` en `/books`, `bridge` en solo lectura, `koreader` en lectura/escritura (crea los `.sdr`).
- Verificado: las imágenes existen para amd64; `docker compose config` es válido sin perfiles y con `bridge` + `koreader`. **Sin validar:** levantar el compose, la imagen de KOReader (borrador en `tools/koreader/`) y que Grimmory lea bien `/books` desde una carpeta de Windows. Primeras tareas de F0.

## 10. Fases y estimaciones

Días-persona para una persona con experiencia, sin contingencia (en la práctica, +30 %). Solo la manera B.

| Fase | Contenido | Días |
|---|---|---|
| **F0** Entorno y validaciones | Levantar el compose; crear la instancia (cuenta admin, biblioteca, credenciales KOReader); validar la imagen de KOReader y el perfil Emulator; probar luajit + una especificación dentro del contenedor; confirmar hash idéntico entre un libro de `./libros_pruebas` y `book_file.current_hash`; claves de facetas y orden; soporte de rangos HTTP; comportamiento del plugin contra un puente mínimo; elegir plataforma del puente y opción de índice hash | 3 |
| **F1** Base del plugin | Bifurcación con historial, script de renombrado, página de atribución, CI, empaquetado del zip | 6 |
| **F2** Sincronización esencial | Esqueleto del puente, registro, enlace de cuenta, login, `/version`, `/package`; conversor de posiciones; índice hash; progreso en ambas direcciones; estado y valoración | 14 |
| **F3** Estadísticas, subrayados, marcadores | Constructor de sesiones, intercambio de anotaciones con acuses y túmulos, marcadores | 16 |
| **F4** Catálogo | Mínimo (raíz, listas, búsqueda, ficha, descargas, miniaturas) y extendido (secciones de autores, series y estanterías; filtros y orden) | 6–10 |
| **F5** Tablero | Cuerpo del tablero, descubrir, secciones, manifiesto, libros en dispositivo | 5 |
| **F6** Endurecimiento | Reintentos, límites, cola persistente, copia de seguridad del registro, documentación, imagen Docker del puente | 5 |
| Pruebas en dispositivo | Kindle real: abrir, cerrar, suspender, sync manual | 5 |

Acumulados aproximados:

| Hasta | Días |
|---|---|
| Solo progreso y estado (F0–F2) | 28 |
| Sincronización completa (F0–F3) | 44 |
| Producto completo (F0–F6) | 60–64 |

Puertas de decisión:

- **Tras F0:** plataforma del puente; opción del índice hash (B1, B3 o esperar B2); confirmar que el flujo real de libros (Kindle → biblioteca) mantiene el archivo idéntico.
- **Tras F2:** valorar en KOReader de verdad; decidir si se recorta el alcance del catálogo.

Palancas para recortar: omitir el tablero (F5), omitir el manifiesto de descarga masiva, retrasar los marcadores.

## 11. Riesgos

| Riesgo | Impacto | Mitigación |
|---|---|---|
| El archivo del Kindle no es idéntico al de Grimmory (p. ej. transcodificado al enviarlo por «Send to Kindle») | Sin emparejamiento | Descargar los libros desde el propio plugin; si no, estudiar una vinculación manual explícita. **Por confirmar** en F0 con el flujo real |
| El contrato del plugin cambia en el proyecto original | El puente deja de responder bien | Fijar la versión del plugin y mantener pruebas de contrato |
| La imagen de KOReader en Docker no consume el AppImage como se espera | Sin banco de pruebas cómodo | Alternativa en F0: instalar el `.deb` con apt; o WSLg; o emulador Android |
| Conversión de posiciones imprecisa | Subrayados descolocados | Reutilizar el código de Grimmory; el plugin reverifica el texto |
| Primera sincronización con años de estadísticas | Miles de sesiones | Deduplicación, lotes y cola persistente; se puede interrumpir |
| El puente guarda credenciales y tokens | Robo de acceso | HTTPS en uso real, `BRIDGE_SECRET` propia, cifrado en reposo, límite de tasa en el login, no exponer 8080 fuera de la red local |
| Token refresh rotado dos veces (dos procesos) | Sesión perdida | Exclusión mutua al refrescar y guardar antes de seguir; ante fallo, volver a enlazar la cuenta |
| Reloj o zona horaria del dispositivo | Reglas de fecha erróneas | Instantes epoch; probar TZ y cambios de hora |
| Incumplimiento de la licencia | Problema legal | «Powered by BookOrbit» siempre visible; licencias y avisos en el repo. Repaso si deja de ser uso personal |

## 12. Peticiones al proyecto Grimmory

Mejoras diminutas que eliminarían partes del puente. El contrato del puente sirve de especificación.

1. Exponer `currentHash` en el DTO `BookFile`, o un `GET /api/v1/books/by-hash/{hash}`. → elimina la opción B1/B3.
2. Un endpoint de conversión xpointer ↔ CFI que reutilice `EpubCfiService`. → el puente no necesita el volumen de libros.
3. `PUT` y `DELETE` de sesiones de lectura, o una clave de idempotencia. → sesiones corregibles.
4. Un token de API de larga duración, o permitir que las credenciales KOReader accedan a un subconjunto de `/api/v1`. → enlace más simple.
5. La fecha de modificación de la valoración en el DTO `Book`.
6. A largo plazo: endpoints `/api/v1/koreader/plugin/*` dentro de Grimmory; el puente dejaría de ser necesario.

## 13. Decisiones tomadas y pendientes

Tomadas al cerrar F2:

- **Plataforma del puente:** Python 3.13, solo biblioteca estándar (imagen `python:3.13-alpine`).
- **Índice hash:** B3 (peticiones `Range` por API).
- **`abandoned` del dispositivo:** `PAUSED` en Grimmory.
- **Progreso:** vía endpoint kosync nativo de Grimmory, sin conversor propio en F2.
- **Entorno de KOReader:** imagen Docker validada (AppImage extraído + noVNC).

Tomadas al cerrar F3:

- **Conversor xpointer ↔ CFI para subrayados:** portado a Python en `bridge/epubcfi.py` (sin ayudante JVM); semántica de índices por hermanos validada contra crengine.
- **Sesiones de lectura:** agrupación por hueco de 300 s, descarte de sesiones de menos de 30 s, deduplicación por clave natural y reintento de sesiones no enviadas.
- **Subrayados y marcadores:** enlaces persistentes con túmulos; los borrados del dispositivo se infieren con `keysComplete`; el acuse verificado manda (los sidecar cerrados sin verificar se reenvían); los acuses de marcador adoptan la clave local del dispositivo; PDF y libros no compatibles responden `positionIncompatible`.
- **Capacidades anunciadas:** `bookStateEditTimes`, `sidecarState`, `annotationPendingBooks`, `bookmarkSync`. No se anuncia `annotationExchangeLongText` (Grimmory limita el texto a 5000 caracteres).
- **Separación de notas y anotaciones:** los subrayados, sus notas y los marcadores van a `/api/v1/annotations` y `/api/v1/bookmarks` (visibles en **Notebook**). La pestaña **Notes** del detalle del libro (`/api/v1/book-notes`) se deja intacta para notas o reseñas personales escritas en Grimmory; el puente no la lee ni la escribe. `book_notes_v2` tampoco se usa.

Tomadas al cerrar F4:

- **Catálogo:** las listas, secciones y la ficha se construyen en el puente combinando `/api/v1/books/page` (índice completo paginado), `/api/v1/authors`, `/api/v1/shelves`, `/api/v1/libraries`, `/api/v1/books/{id}?withDescription=true` y `/api/v1/app/shelves/magic`; los filtros, orden, búsqueda, `ids`/`excludeIds`, paginación y buckets A–Z se resuelven en Python para respetar la semántica del plugin. Se anuncian `catalogListsV2`, `catalogPublishedSort`, `catalogBooksQuery` y `catalogDeviceBooks`. `catalogBulkManifest` y `catalogDashboardSections` quedan para F5.
- **«Quiero leer»:** se representa con una estantería de Grimmory configurable (`BRIDGE_WANT_TO_READ_SHELF`, por defecto `Quiero leer`), creada al primer uso; se asigna el libro y se deja el estado `UNSET`. Cambiar a otro estado la retira de la estantería.
- **Descargas y media:** se proxean desde Grimmory con tamaño exacto (`HEAD /content`) y `x-bookbridgegr-file-hash` calculado sobre los bytes; miniaturas de libro y fotos de autor salen de `/api/v1/media/...`. No se anuncian variantes de entrega.
- **Acciones del catálogo:** `PUT read-status` y `rating` escriben en Grimmory (`/books/status`, `/books/personal-rating`, `/books/reset-personal-rating`); comparten el almacén de estado del libro con F2.

Tomadas al cerrar F5:

- **Manifiesto (`catalogBulkManifest`):** cursor opaco ligado a `library_version`, a la firma canónica de la consulta (filtros e `ids` ordenados) y a la huella de la lista ordenada de ids; si cambia la versión, la consulta o la instantánea, o el cursor no es válido (incluidos los de la versión anterior sin firma), se devuelve `restartRequired: true` y el plugin reinicia la enumeración (nunca sin cursor). Cada página aplica los filtros de listas en orden determinista por título e id (ignora `sort`/`order`/`page`/`offset`) y añade `files[]` con el archivo primario descargable: tamaño exacto (`HEAD /content`, caché de 300 s), `fileHash` del índice B3 y `devicePath`; los formatos alternativos no se listan como archivos mientras el puente no sepa servirlos. Se soportan `ids` (consulta de tamaños de libros en espera) y tamaños de hasta 500.
- **Tablero (`catalogDashboardSections`):** `dashboard` reúne lecturas en curso (`reading`/`rereading`/`on_hold`), terminados del año, `discover`, totales/contadores, bibliotecas, nombre de usuario (`/users/me`), racha (`/stats/reading/days?year=&tz=`) y `achievements: false`; `dashboard/sections` cubre `want-to-read` y `up-next-in-series`. No se envían `readingGoal`, variantes read-aloud ni logros reales: Grimmory no tiene esos datos.
- **Nombre en la interfaz (v0.7.2):** los SmartScopes de BookOrbit se muestran como **Magic shelves**, el nombre que Grimmory da a sus filtros guardados (es «Estantes mágicos», de «Magische Regale», it «Scaffali magici», ru «Умные полки»). Los identificadores de red (`smart-scopes`, `smartScopeId`, `smartScopes`) no cambian.
- **Ampliación del tablero (v0.8.0):**
  - **Zona horaria:** sale de `TZ` del `.env` (el mismo que usa Grimmory) y el puente la pasa como `tz=` a las estadísticas de Grimmory; los días del tablero, `finishedOn`, racha, mapa de calor y «hace un año» se calculan en esa zona.
  - **Highlight del día:** `/api/v1/notebook?types=HIGHLIGHT`, **solo subrayados con texto** (no notas); elección determinista por día local; se omite si no hay subrayados.
  - **`readingYear`:** ventana de 371 días hasta hoy; días activos de `/api/v1/user-stats/reading/dates` y minutos de `/api/v1/stats/reading/week?week=&tz=`; reparto por medianoche local; caché de 300 s invalidada al subir sesiones.
  - **`yearAgo`:** el mismo día del año anterior; libro con más tiempo ese día y su historial hasta esa fecha (`/api/v1/reading-sessions/book/{id}`) para `minutes`, `days`, `firstDay` y `endProgress`; se omite si no hubo lectura.
  - **Arreglos rápidos:** `achievements: false` (el widget dice «Achievements are off»), magic shelves listadas con `/api/magic-shelves` (vigente, con `fallback` a la ruta deprecada) y página `/settings/koreader` en el puente (destino del QR de login) que enlaza a Grimmory con `GRIMMORY_PUBLIC_URL`.
  - **Formatos alternativos y PDF:** documentados para después en `docs/plan-formatos-y-pdf.md`; no entran en v0.8.0.
  - **Corrección v0.8.1:** la lectura del historial por libro (`/api/v1/reading-sessions/book/{id}`) usa `size=100` (Grimmory rechaza más de 100) y recorre todas las páginas; antes `yearAgo` caía al cálculo de un solo día.

Tomadas al cerrar F6 (v0.9.0):

- **Reintentos acotados:** `GrimmoryClient` reintenta solo métodos idempotentes (GET/HEAD/PUT/DELETE) ante 429/5xx/408/transporte, con retroceso exponencial y `Retry-After` acotado; no reintenta POST que crean recursos (sesiones, anotaciones, marcadores, estanterías) ni `login`/`refresh`. Timeout por intento JSON 8 s, descargas 120 s, concurrencia 4. Un fallo transitorio del refresh ya no se presenta como «vuelve a enlazar».
- **Cola durable de sesiones:** columnas `attempts/next_attempt_at/last_error/last_attempt_at` en `stats_session` (migración automática); `page_stats` confirma localmente y devuelve `watermark` aunque Grimmory falle; `MaintenanceWorker` drena con retroceso (15 s → 1 h), descarta errores permanentes (400/404/409/422) y reconcilia reintentos ambiguos contra `reading-sessions/book/{id}`. `link`/`unlink` cambian la época de cuenta para no publicar sesiones de otra cuenta. Progreso, estado/valoración y exchange siguen síncronos (respuesta autoritativa + bandeja del plugin).
- **Índice y catálogo:** `ensure_index` con single-flight y stale-if-error; caché de catálogo por TTL (30 s por defecto, `0` la desactiva en pruebas) con lock y single-flight por clave para libros, listas, magic shelves y membresías; invalidación en escrituras del puente, `page_stats`, `link`/`unlink` y cambio de `library_version`.
- **Backups y operación:** copia online SQLite al arrancar y cada 24 h (retención 7) en `/data/backups`, con `integrity_check`; CLI `python -m bridge.backup backup|verify|restore|list` (restaurar exige puente parado y `--yes`); `/healthz` con cola y último backup y 503 si el registro falla; servidor con timeout de socket, cola 32, cuerpo máximo configurable, rechazo de `Transfer-Encoding`, cabeceras de seguridad, `Server` sin versión de Python, parada ordenada con SIGTERM y WAL checkpoint; rutas EPUB confinadas a `/books`; Dockerfile con etiquetas, healthcheck por `BRIDGE_PORT` y `STOPSIGNAL`.

Tomadas al publicar v0.9.1 (Lotes A y B de rendimiento, 2026-12-23):

- **Persistencia runtime:** `last_sync`, `last_error`, `last_highlight_sync`, `activity_log` y `catalog_dashboard_cache` salen de `G_reader_settings` a `bookbridgegr_runtime.lua` + `bookbridgegr_dashboard_cache.lua` con escritura atómica, migración única y la misma lectura `settings.campo` vía metatabla; los ajustes de usuario siguen en KOReader y los cambios de cuenta limpian/durablecen la caché.
- **Estado de sync:** `bookbridgegr_state` y `StateManager` comparan contra la última generación persistida (incluidas mutaciones directas de tablas); un `flush` sin cambios no escribe ni publica generación, pero los acks siguen persistiendo antes de confirmar.
- **Outbox:** índice de listado+metadatos en memoria compartido por instancia de carpeta, actualizado en publicación/acuse/poda/borrado y revalidado por firma de archivo ante cambios externos.
- **Lotes de red:** un solo subproceso/fetch para dashboard (cuerpo+estantes+nombres), búsqueda global (capacidades+autores+series+libros), estanterías, serie paginada y detalle (preferencia+catalogBook). `runBatch`/`requestBatch` en `bridge/api`; los mocks de `fetch` conservan su contrato por petición.
- **Entrega:** `bookbridgeGRApi` cachea `GET delivery-settings` por cliente/TTL (300 s) con clave cuenta+dispositivo y propaga la caché por el fork; `Delivery` mantiene sus reglas de resolución/migración.
- **Pruebas:** 132/132 especificaciones del plugin (nuevas: runtime store, state no-op, outbox index, request batch); 62/62 pruebas del puente sin cambios. Lotes C–E (MD5/SQLite/offline, tablero incremental/cachés LRU, hashing e índices de anotaciones) quedan pendientes.

Pendientes:

1. **Prueba en Kindle real:** flujo completo de apertura/suspensión, descarga desde catálogo, tablero y autoactualización.
2. **Comprobación visual en noVNC:** tablero, estantes y descargas desde la UI de KOReader (validados por HTTP contra el puente y Grimmory). El tablero con el highlight del día y «Hace un año» ya se vio en v0.8.1/v0.9.0.
3. **Pendientes documentados (fuera de v0.8.0/v0.9.0):** formatos alternativos y PDF (subrayados/marcadores) en `docs/plan-formatos-y-pdf.md`.
4. **Rendimiento (Lotes C–E):** descargas/offline/SQLite, tablero incremental con cachés LRU y anotaciones/bookmarks/sweep con hashing una vez por lote.

## Anexos

- `CHANGELOG.md` — historial de versiones publicadas.
- `docs/entorno-local.md` — entorno Docker Compose, KOReader en local, preparación de la instancia.
- `docs/referencia-plugin-bookorbit.md` — contrato HTTP campo por campo y arquitectura del plugin original, con citas de archivo y línea.
- `docs/inventario-grimmory-3.7.0.md` — autenticación, endpoints, esquema y huecos de Grimmory 3.7.0.
- `docs/plan-formatos-y-pdf.md` — plan pendiente de formatos alternativos y sincronización PDF (fuera de v0.8.0).
- `docker-compose.yml`, `.env.example`, `tools/koreader/` — entorno de pruebas.
