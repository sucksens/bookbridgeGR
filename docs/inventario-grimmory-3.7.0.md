# Inventario de Grimmory 3.7.0 (para el puente KOReader)

Fuente: repositorio `grimmory-tools/grimmory`, tag **`v3.7.0`** (publicado 2026-12-20). Las rutas son relativas a la raíz del repo y todo lo aquí listado se leyó del código fuente de ese tag, salvo donde se indica «por confirmar».

Grimmory es el continuador del proyecto BookLore: por eso el paquete Java se llama `org.booklore`, la base de datos se llama `booklore` y el emisor del JWT es `booklore`.

## 1. Stack y despliegue

| Aspecto | Valor | Evidencia |
|---|---|---|
| Backend | Java 25, Spring Boot 4, Spring Data JPA, Flyway | `booklore-api/README.md` |
| Frontend | Angular (SPA) | `frontend/` |
| Base de datos | **MariaDB** en producción (H2 solo en tests) | `README.md`; `application.yaml` |
| JDBC por defecto | `jdbc:mariadb://<host>:3306/booklore?…&connectionTimeZone=UTC&forceConnectionTimeZoneToSession=true` | `backend/src/main/resources/application.yaml:96` |
| Zona horaria JDBC | `hibernate.jdbc.time_zone: UTC` | `application.yaml:121-122` |
| Migraciones | Flyway, V1…V150 en `backend/src/main/resources/db/migration/` | 150 archivos `V*__*.sql` |
| Puerto | 6060 | `application.yaml:64` |
| Licencia | AGPL-3.0 | `LICENSE` |

## 2. Autenticación: tres superficies distintas

| Superficie | Credencial | Quién valida | Alcance |
|---|---|---|---|
| Cuenta principal | usuario + contraseña → **JWT** (`Authorization: Bearer`; también `?token=` en medios y descargas) | `JwtAuthenticationFilter` | `/api/v1/**` |
| KOReader (kosync) | `x-auth-user` + `x-auth-key` (MD5 hex de la contraseña), tabla `koreader_user` | `KoreaderAuthFilter` | **solo** `/api/koreader/**` |
| OPDS / Kobo / Komga | credenciales propias (`opds_user_v2`, tablas kobo) | filtros propios | `/api/v1/opds/**`, `/api/kobo/**`, `/komga/**` |

No existe un token de API de larga duración para la API general.

### 2.1 JWT de cuenta

- `POST /api/v1/auth/login` `{username, password}` → `{accessToken, refreshToken, expires, isDefaultPassword}` — `AuthenticationController.java`, `AccessTokenDto.java`.
- `POST /api/v1/auth/refresh` `{refreshToken}` → nuevo par.
- HS256, emisor `booklore`, scope `api` — `JwtUtils.java`.
- **Access token: 2 horas** (`accessTokenExpirationMs = 1000L*60*60*2`, `JwtUtils.java:48`).
- **Refresh token: 30 días, rota en cada uso** (el anterior queda revocado) y no es válido durante los 2 primeros minutos — `RefreshTokenService.java` (`DEFAULT_EXPIRATION_MS`, `DEFAULT_NOT_BEFORE_MS`, `refresh()`).
- Login y refresh tienen **límite de tasa por IP y por usuario** — `AuthenticationService.java:142-143, 212-213` (`AuthRateLimitService`). Umbrales: por confirmar.
- En instancias con «OIDC force-only» el login por contraseña se rechaza para quien no es administrador — `AuthenticationService.java:133-138`.

### 2.2 Credenciales KOReader

- Tabla `koreader_user`: `id, username (UNIQUE), password, password_md5, sync_enabled, booklore_user_id, created_at, updated_at` (+ `sync_with_booklore_reader` añadida en V94) — `V42__Add_koreader_user_table_and_sync_columns.sql`, `KoreaderUserEntity.java`.
- Ojo: `password` guarda la **contraseña en claro** además del MD5 — `KoreaderUserService.java:45-46`.
- Gestión (JWT + permiso `permission_sync_koreader`): `GET/PUT /api/v1/koreader-users/me`, `PATCH /api/v1/koreader-users/me/sync?enabled=true|false` — `KoreaderUserController.java`. El DTO `KoreaderUser` devuelve `id, username, password, passwordMD5, syncEnabled` — `model/dto/KoreaderUser.java`.
- Comparación de clave en tiempo constante contra `password_md5` — `KoreaderAuthFilter.java:50-58`.

## 3. Sync KOReader nativo

Cadena de seguridad propia en `/api/koreader/**` — `SecurityConfig.java:125-136`. Controlador: `controller/KoreaderController.java` (base `@RequestMapping("/api/koreader")`, **sin** `/v1`).

| Método y ruta | Petición | Respuesta |
|---|---|---|
| `GET /api/koreader/users/auth` | — | 200 `{"username": "…"}`; 401 si la clave no coincide |
| `GET /api/koreader/syncs/progress/{bookHash}` | — | `KoreaderProgress`: `timestamp` (epoch s), `document`, `progress` (xpointer), `percentage` (**0..1**), `device`, `device_id`; **404** si no hay libro con ese hash o el usuario no tiene progreso |
| `PUT /api/koreader/syncs/progress` | `KoreaderProgress` | 200 `{"status":"progress updated"}` |
| `POST /api/koreader/users/create` | — | 403 (registro deshabilitado) |

Qué hace `PUT` (`service/koreader/KoreaderService.java:88-113, 194-236`):

1. Busca el libro por **`book_file.current_hash`** (`BookRepository.findByCurrentHash`: join con `book_files` donde `currentHash = :hash AND isBookFormat = true` y no borrado).
2. Escribe el *slot* KOReader en `user_book_progress`: `koreader_progress`, `koreader_progress_percent`, `koreader_device`, `koreader_device_id`, `koreader_last_sync_time`, `last_read_time`.
3. Convierte el xpointer a CFI **leyendo el EPUB del disco** (`EpubCfiService.convertXPointerToCfi(book.getFullFilePath(), …)`) y actualiza el *slot* del lector web: `epub_progress`, `epub_progress_percent` (0..100, 1 decimal).
4. Deriva el estado de lectura de forma simple: ≥ 99.5 % → `READ` (+ `date_finished`), ≥ 0.25 % → `READING`, si no `UNREAD` (pisa estados manuales).
5. Escritura dual en `user_book_file_progress` (archivo primario).

El camino inverso existe dentro del backend: cuando el lector web guarda progreso (`POST /api/v1/books/progress`), `ReadingProgressService.updateReadProgress` llama a `KoreaderService.syncProgressToKoreader` (línea 275), que refresca el *slot* KOReader convirtiendo el CFI web a xpointer — solo si el usuario tiene KOReader sync habilitado.

Límites: solo progreso; **un solo slot por usuario+libro** (no hay dimensión por dispositivo); nada de subrayados, estadísticas, estado ni valoración.

### 3.1 El hash de archivo

`service/file/FileFingerprint.java:16-46`: MD5 sobre bloques de 1024 bytes leídos en los offsets `1024 << (2*i)` para `i = -1…10`. El primer desplazamiento es especial: en Java `1024L << -2` se enmascara a 62 y da **0**; en KOReader `bit.lshift(1024, -2)` (LuaJIT, 32 bits) se enmascara a 30 y también da **0**. Después vienen 1024, 4096, 16384, …, 1073741824 (i = 0…10), deteniéndose al llegar al final del archivo.

Es **el mismo algoritmo que `util.partialMD5` de KOReader** (`frontend/util.lua`, función `util.partialMD5`: `step, size = 1024, 1024`, `lshift(step, 2*i)` para `i = -1, 10`). Verificado el 2026-12-23 sobre los 6 EPUB de `libros_pruebas`: el MD5 parcial calculado con esos offsets coincide con `book_file.current_hash` de cada uno (ids 1–6). Por eso el emparejamiento de un archivo del dispositivo con uno de la biblioteca es exacto, sin heurísticas.

## 4. API REST (JWT) relevante para el puente

| Área | Endpoints | Sirve para |
|---|---|---|
| Libros | `GET /api/v1/books` (todos; `withDescription`, `stripForListView`); `GET /api/v1/books/page` (cursor + `sort`, `facet`, `facet_logic`, `query`, `collapse_series`); `GET /books/facets`, `/books/facets/{facetName}` (descubre facetas y opciones de orden); `GET /books/ids`; `GET /books/batch?ids=` (≤ 500); `GET /books/{bookId}` | catálogo, listas, búsqueda, fichas |
| Contenido y descarga | `GET /books/{bookId}/content?bookType=` (admite `Range`); `GET /books/{bookId}/download`; `GET /books/{bookId}/download-all`; `/books/{bookId}/files/{fileId}/download` (declarado en `SecurityConfig:224`; controlador: por confirmar) | descargas |
| Progreso | `POST /api/v1/books/progress` — `ReadProgressRequest { bookId, fileProgress?{ bookFileId, positionData, positionHref, progressPercent, ttsPositionCfi, contentSourceProgressPercent }, epubProgress?{cfi, href, percentage}, pdfProgress?, cbxProgress?, audiobookProgress?, dateFinished? }` | escribir la posición del lector web |
| Reset | `POST /books/reset-progress?type=BOOKLORE\|KOREADER\|KOBO` (body: lista de ids) | reinicios de progreso |
| Estado y valoración | `POST /books/status { bookIds, status }`; `PUT /books/personal-rating { ids, rating }`; `POST /books/reset-personal-rating` | estado de lectura, rating personal (entero) |
| Estanterías | `POST /books/shelves { bookIds, shelvesToAssign, shelvesToUnassign }`; `GET /api/v1/shelves`; `GET /shelves/{id}`; `GET /shelves/{id}/books` (obsoleto desde 3.6.0) | colecciones |
| Subrayados | `/api/v1/annotations`: `GET /book/{bookId}`, `GET /{id}`, `POST`, `PUT /{id}`, `DELETE /{id}` | resaltos del lector web |
| Marcadores | `/api/v1/bookmarks`: mismo CRUD | puntos de interés |
| Sesiones de lectura | `POST /api/v1/reading-sessions` → 202; `GET /reading-sessions/book/{bookId}?page&size` | tiempo de lectura |
| Bibliotecas | `GET /api/v1/libraries`, `/libraries/{id}`, `/libraries/{id}/book`, `/libraries/{id}/format-counts` | secciones del catálogo |
| Autores | `GET /api/v1/authors`, `/page`, `/facets`, `/{id}`, `/book/{bookId}`, `/by-name` | secciones del catálogo |
| Imágenes | `GET /api/v1/media/book/{bookId}/thumbnail`, `/cover`; `GET /media/author/{authorId}/photo`, `/thumbnail` | miniaturas |
| Estadísticas | `GET /api/v1/user-stats/reading/{streak, heatmap, heatmap/monthly, timeline, speed, peak-hours, favorite-days, genres, completion-timeline, book-completion-heatmap, …}` — requiere permiso `canAccessUserStats` | tablero |
| Reseñas | `/api/v1/reviews…` | **no sirve**: son reseñas de proveedores de metadatos, no la reseña personal del usuario |
| Versión | `GET /api/v1/version` | detección de versión |

Detalles de forma:

- `Book` (`model/dto/Book.java`): `id, libraryId, libraryName, primaryFile, title, lastReadTime, addedOn, metadata, pdfProgress, epubProgress{cfi, href, percentage}, cbxProgress, audiobookProgress, koreaderProgress{percentage}, koboProgress, personalRating, shelves, readStatus (String), dateFinished, libraryPath, alternativeFormats, supplementaryFiles, isPhysical, seriesBookIds`.
- `BookFile` (`model/dto/BookFile.java`): `id, bookId, fileName, filePath, fileSubPath, isBook, folderBased, bookType, archiveType, fileSizeKb, extension, description, addedOn`. **No incluye `currentHash` ni `initialHash`.**
- `CreateAnnotationRequest`: `bookId`, `cfi` (≤ 1000, obligatorio), `text` (≤ 5000, obligatorio), `color` (`^#[0-9A-Fa-f]{6}$`), `style` (`highlight|underline|strikethrough|squiggly`), `note` (≤ 5000), `chapterTitle` (≤ 500). Crear un duplicado de CFI devuelve **409**. `UpdateAnnotationRequest` solo cambia `color`, `style`, `note`.
- `CreateBookMarkRequest`: `bookId`, `cfi` (EPUB) o `positionMs`+`trackIndex` (audiolibro) o `pageNumber` (PDF), `title`.
- `ReadingSessionRequest`: `bookId`, `bookType`, `startTime`, `endTime` (ISO instant), `durationSeconds`, `durationFormatted`, `startProgress`, `endProgress`, `progressDelta` (porcentajes 0..100), `startLocation`, `endLocation`. Es un `INSERT` directo: **sin clave de idempotencia**, y no existe `PUT`/`DELETE` de sesiones.
- Reglas con las que el lector web construye sus sesiones (`frontend/src/app/shared/service/reading-session.service.ts`): corte por inactividad a los **5 minutos**, duración mínima **30 segundos** (se descartan las más cortas), progreso redondeado a 2 decimales.
- `ReadStatus` (`model/enums/ReadStatus.java`): `UNREAD, READING, RE_READING, READ, PARTIALLY_READ, PAUSED, WONT_READ, ABANDONED, UNSET`.
- Permiso: `UserPermission` incluye `CAN_SYNC_KOREADER`, `CAN_DOWNLOAD`, `CAN_ACCESS_USER_STATS`, `IS_ADMIN`, etc.

## 5. Esquema de base de datos relevante

| Tabla | Columnas de interés | Migraciones |
|---|---|---|
| `users` | `id, username, password_hash, …` | V1 |
| `user_permissions` | `user_id` + `permission_admin`, `permission_download`, `permission_sync_koreader`, … | V1, V42, … |
| `user_library_mapping` | `user_id, library_id` (acceso por biblioteca) | V1 |
| `library`, `library_path` | `id, name, …`; `id, path, library_id` | V1 |
| `book` | `id, library_id, library_path_id, added_on, scanned_on, deleted, deleted_at, book_cover_hash, is_physical, metadata_match_score, …` (desde V91 ya no lleva archivo ni hash) | V1, V35, V91, … |
| `book_file` | `id, book_id, file_name, file_sub_path, is_book, is_folder_based, book_type, archive_type, file_size_kb, initial_hash, current_hash, added_on, …` | V91 y siguientes |
| `book_metadata` | `book_id (PK), title, subtitle, isbn_13, isbn_10, page_count, thumbnail, series_name, series_number, publisher, published_date, description, …` | V1 y siguientes |
| `author`, `book_metadata_author_mapping` | autores por libro | V1 |
| `shelf`, `book_shelf_mapping` | `id, user_id, name, …` (+ `is_public`); `book_id, shelf_id` | V1, V62/V93 |
| `user_book_progress` | `user_id, book_id, last_read_time, pdf_progress, pdf_progress_percent, epub_progress, epub_progress_href, epub_progress_percent, cbx_progress, cbx_progress_percent, koreader_progress, koreader_progress_percent, koreader_device, koreader_device_id, koreader_last_sync_time, kobo_progress_percent, kobo_location, …, read_status, date_finished, read_status_modified_time, personal_rating` | V1, V18, V32, V36, V40, V42, V63, V65, … |
| `user_book_file_progress` | `user_id, book_file_id, position_data, position_href, progress_percent, last_read_time, content_source_progress_percent, tts_position_cfi`; UNIQUE (`user_id`, `book_file_id`) | V100, V131, V139 |
| `reading_sessions` | `user_id, book_id, book_type, start_time, end_time, duration_seconds, duration_formatted, start_progress, end_progress, progress_delta, start_location, end_location, created_at` | V78, V105, V138 |
| `annotations` | `user_id, book_id, cfi, text, color, style, note, chapter_title, version, created_at, updated_at`; UNIQUE (`user_id`, `book_id`, `cfi`) | V95 |
| `book_marks` | `user_id, book_id, cfi, title, created_at` (+ color, notes, priority, page_number y columnas de audiolibro) | V72, V77, V104, V136 |
| `pdf_annotations` | anotaciones de PDF, separadas | V118 |
| `koreader_user` | ver §2.2 | V42, V94 |

Convención horaria (importante para escrituras directas): por la configuración de Hibernate (`hibernate.jdbc.time_zone: UTC`), las columnas mapeadas a `Instant` deberían guardarse en **UTC**, mientras que las mapeadas a `LocalDateTime` (`annotations.created_at/updated_at`, `reading_sessions.created_at`) se generan con `LocalDateTime.now()` y por tanto deberían quedar en la hora local de la JVM de Grimmory — `AnnotationEntity.java:59-65`, `ReadingSessionEntity.java:62-68`. Es una inferencia a partir de la configuración: **confirmar con una escritura de prueba** antes de confiar en ella.

Ruta física de un archivo: `library_path.path` + `book_file.file_sub_path` + `book_file.file_name` — `BookFileEntity.getFullFilePath()`.

## 6. Lo que Grimmory 3.7.0 no tiene

1. Resolución **hash → libro** por API (`BookFile` no expone `currentHash`). Solo funciona dentro de `/api/koreader/syncs/progress/{hash}`.
2. Conversión **xpointer ↔ CFI** expuesta por API para rangos (subrayados). Solo ocurre dentro del `PUT` kosync de progreso y necesita el EPUB en el disco del servidor.
3. Endpoints **masivos** y **idempotencia** (sesiones, anotaciones, estadísticas por página).
4. Ingesta de **estadísticas por página** tipo KOReader: solo sesiones ya construidas.
5. Progreso **por dispositivo**.
6. **Túmulos** de anotaciones (el borrado es físico) e identidad por fecha de creación del cliente.
7. **Reseña personal** (las «reviews» son de proveedores).
8. **Token de API**: solo JWT de 2 h + refresh rotativo, o contraseña.
9. Marca de tiempo de modificación del **rating** en el DTO `Book`.
10. Variantes de entrega de EPUB («audioless») ni ajustes por dispositivo.

## 7. Puntos a confirmar en la Fase 0

**Resueltos el 2026-12-23 en la instancia de pruebas** (`docker compose up`, biblioteca «Pruebas» con los 6 EPUB de `libros_pruebas`):

- **Facetas** (`GET /api/v1/books/facets`): `author`, `genre`, `tag`, `mood`, `series`, `publisher`, `language`, `narrator`, `file_type`, `library`, `shelf`, `shelf_status`, `read_status`, `personal_rating`, `page_count`, `published_year`… y `sort` (`addedOn`, `-addedOn`, `title`, …). Los valores se piden por `/books/facets/{nombre}` (enlaces tipo `/books/page?facet=author%3AMartha+Wells`, `facet=read_status%3AREADING`, `facet=library%3A1`) y `/books/page` los aplica con `facet=` repetible.
- **`/api/v1/books/{bookId}/files/{fileId}/download`**: solo sirve para archivos adicionales/alternativos; con el archivo primario devuelve 400 («Primary book file cannot be processed as an additional file»). El primario se descarga con `/books/{id}/download` (binario directo si el libro tiene un solo archivo) o `/books/{id}/content?bookType=` (admite `Range`: 206, `Content-Range`). `/books/{id}/download-all` responde 200.
- **Miniatura**: `GET /api/v1/media/book/{id}/thumbnail` → `image/jpeg`, unos 24 KB en el libro 1.
- **Página**: `/api/v1/books/page` → `content`, `page{number,size,totalElements,totalPages,cursor}` y `links` con `cursor` para la página siguiente.
- **Ficha de libro**: `GET /api/v1/books/{id}` no trae `title` en la raíz (está en `metadata.title`); sí trae `primaryFile{id, fileName, fileSubPath, fileType, fileSizeKb, …}`, `metadata.authors`, `seriesName/seriesNumber`, `readStatus`, progreso y `shelves`.
- **`POST /api/v1/books/progress`**: para que el progreso por archivo y el slot KOReader queden sincronizados hay que enviar **`fileProgress`** con `bookFileId`, `positionData` (CFI), `positionHref` y `progressPercent` (0–100). Con el campo legado `epubProgress` (sin `fileProgress`), `ReadingProgressService.updateReadProgress` guarda el progreso por archivo antes de calcular el porcentaje nuevo y el DTO del libro muestra un valor atrasado.
- **Estado**: `POST /api/v1/books/status` acepta `{bookIds:[…], status}` y devuelve la lista con `readStatusModifiedTime`; un estado inválido responde 200 y deja `readStatus` en `UNSET` (el puente debe validar el vocabulario).
- **Valoración**: `PUT /api/v1/books/personal-rating {ids, rating}` funciona; el valor se guarda como entero.
- **Sesiones**: `POST /api/v1/reading-sessions` responde 202 y no aplica idempotencia (dos envíos iguales = dos filas).
- **Anotaciones**: `POST /api/v1/annotations` 200; duplicado por (usuario, libro, cfi) → 409; `PUT`/`DELETE` funcionan; `createdAt`/`updatedAt` en el JSON no llevan zona (son `LocalDateTime`).
- **Marcadores**: `POST /api/v1/bookmarks` 200 con `priority=3` por defecto; CRUD completo.

Siguen sin comprobar (fuera del alcance de la manera B o requieren otro usuario):

- Regla exacta de `@CheckLibraryAccess` / `@CheckBookAccess` con un usuario no administrador (sin bibliotecas asignadas o con bibliotecas limitadas).
- Umbrales de `AuthRateLimitService` (no se provocó a propósito).
- Rango admitido de `personal_rating` fuera de 1–5.
- Si la instancia soporta PostgreSQL además de MariaDB (no afecta a la manera B).
