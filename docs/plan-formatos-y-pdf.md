# Plan pendiente: formatos alternativos y PDF

Documentado el 2026-12-23 a partir de la API viva de Grimmory 3.7.0 y del frontend
de la instancia local. **No entra en la v0.8.0**: queda como trabajo futuro para
retomar cuando se pida.

## 1. Formatos alternativos

Hoy el puente solo sirve el archivo primario de cada libro.

- La ficha y el manifiesto (`/catalog/books/{id}`, `/catalog/manifest`) listan
  únicamente el archivo primario descargable desde la v0.7.1. Los
  `alternativeFormats` de Grimmory siguen apareciendo en `formats` (metadato de
  filtros), pero no como archivos.
- `/catalog/files/{id}/download` solo resuelve el primario.
- El índice hash/index de `match-check` solo indexa el primario.

### Lo que ofrece Grimmory 3.7.0 (comprobado en la API/OpenAPI)

| Uso | Ruta |
|---|---|
| Formatos alternativos del libro | campo `alternativeFormats[]` en `GET /api/v1/books/{id}` (`id`, `bookId`, `fileName`, `extension`, `bookType`, `fileSizeKb`...) |
| Listar archivos adjuntos | `GET /api/v1/books/{bookId}/files?isBook=true` (incluye el primario) o `?isBook=false` (suplementarios) |
| Subir un archivo adicional | `POST /api/v1/books/{bookId}/files?isBook=true` (multipart `file`, `bookType`, `description` opcionales) |
| Descargar un archivo adicional | `GET /api/v1/books/{bookId}/files/{fileId}/download` (el primario responde 400: «Primary book file cannot be processed as an additional file») |
| Borrar un archivo adicional | `DELETE /api/v1/books/{bookId}/files/{fileId}` |
| Contenido por formato alternativo | `GET /api/v1/books/{bookId}/content?bookType=PDF` (OpenAPI: `bookType` opcional para formato alternativo); `PUT` reemplaza |
| Adjuntar archivos de otro libro | `POST /api/v1/books/{targetBookId}/attach-file` |

### Plan propuesto

1. **Spike con un fixture** (no toca datos del usuario): subir un PDF mínimo como
   archivo adicional a un libro de pruebas y medir:
   - si `/books/{bookId}/files/{fileId}/download` acepta `HEAD` y `Range` (para
     tamaño exacto y hash B3 sin bajar todo el archivo);
   - si `/books/{bookId}/content?bookType=...` sirve el alternativo y admite
     `Range`;
   - borrar el archivo después.
2. **Cliente Grimmory**: métodos para archivos alternativos por libro, descarga
   por `(bookId, fileId)` y tamaño exacto con caché (300 s como el primario).
3. **Descriptor de archivo**: `role: "content"`, `format` del alternativo,
   `sizeBytes` exacto, `fileHash` y `devicePath`; añadirlo a la ficha y al
   manifiesto.
4. **Índice hash y enlace**: indexar cada archivo alternativo con su `fileId`
   real y su `bookId` en `match-check`; `GET /catalog/files/{id}/download` debe
   resolver primarios y alternativos; la descarga masiva debe poder elegir el
   formato preferido.
5. **Pruebas**: Grimmory falsa con un libro de dos formatos (descarga, hash,
   manifiesto, ficha, `match-check` y enlace), y validación en vivo con el
   fixture ya borrado.
6. **Compatibilidad**: si un alternativo no admite `Range`, calcular su hash
   bajándolo una vez y guardarlo en caché; si el endpoint falla, degradar al
   primario sin romper la ficha.

### Riesgos

- El endpoint de descarga de adicionales podría no admitir `HEAD`/`Range`.
- `alternativeFormats` y `/files?isBook=true` podrían no coincidir siempre;
  conviene contrastar ambos en el spike.
- El nombre del archivo alternativo puede colisionar en el dispositivo; ya lo
  resuelve el plugin por `devicePath`.

## 2. PDF: subrayados y marcadores

Hoy el puente responde `positionIncompatible` para libros no EPUB en
`/annotations/exchange` y `/bookmarks/exchange`; el plugin no intenta sincronizar
subrayados en PDF y deja los PDF fuera sin fallar.

### Lo que ofrece Grimmory 3.7.0

- **Anotaciones PDF del visor web**: `GET`, `PUT` y `DELETE
  /api/v1/pdf-annotations/book/{bookId}`.
  - `GET` responde `204` cuando no hay anotaciones.
  - El frontend guarda en `PUT` un cuerpo `{ "data": <texto JSON> }` donde el
    JSON es `{ "format": "embedpdf", "version": 1, "annotations": [...] }`.
  - Las anotaciones son objetos del lector EmbedPDF: `annotationType` (9 =
    highlight, 15 = free text, 3 = text...), `pageIndex` (0-based), `rect`
    (`origin{x,y}`, `size{width,height}`) y `segmentRects`, color, opacidad,
    `ctx` con datos serializados en base64.
  - El `PUT` **reemplaza todas** las anotaciones del libro.
- **Marcadores**: `POST /api/v1/bookmarks`, `GET /api/v1/bookmarks/book/{bookId}`
  y `GET/PUT/DELETE /api/v1/bookmarks/{bookmarkId}` ya se usan para EPUB; el
  esquema de creación incluye campos de página (`pageNumber`, `positionMs`, ...)
  además de `cfi`.
- **Sesiones y progreso PDF**: ya funcionan por kosync nativo y no dependen de
  estas rutas.

### Plan propuesto

1. **Spike de formato (1–2 h)**: con un PDF mínimo subido a un libro de pruebas,
   abrir el visor web, crear un subrayado y un marcador, leer el JSON exacto que
   guarda Grimmory y borrarlo. Confirmar:
   - sistema de coordenadas de `rect`/`segmentRects` respecto a la página;
   - qué tipos de anotación usa el visor para subrayar;
   - si los marcadores de PDF de Grimmory guardan número de página y cómo se
     relaciona con la página de KOReader (`{"page":N,"x":..,"y":..}` en el
     sidecar del plugin).
2. **Decisión go/no-go**:
   - **Marcadores PDF** (riesgo medio): implementar primero si el mapeo de página
     es directo. Reutiliza el intercambio de marcadores y el ack existentes;
     solo cambia la posición y hay que dejar de marcar todo PDF como
     `positionIncompatible`.
   - **Subrayados PDF** (riesgo alto): solo si el spike demuestra que el esquema
     es estable y permite ida y vuelta sin perder texto ni posiciones. Como el
     `PUT` reemplaza el conjunto completo, habría que leer, fusionar por
     identidad y reescribir con cuidado para no pisar anotaciones hechas en la
     web; conviene mantenerlas separadas de las de KOReader o usar una marca
     propia.
3. **Si el spike no da garantías**, mantener `positionIncompatible` para PDF y
   documentarlo como límite conocido.

### Fuera de alcance

- Editar o crear anotaciones PDF desde el plugin más allá del intercambio.
- Las notas de `/api/v1/book-notes` siguen reservadas a reseñas personales
  (decisión del usuario; el puente no las toca).
- Variantes de entrega read-aloud, meta de lectura y logros: sin datos en
  Grimmory o sin equivalente.
