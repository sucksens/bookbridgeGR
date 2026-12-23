# Puente bookbridgeGR (F2)

Servicio externo que implementa el contrato HTTP del plugin `bookbridgeGR` y lo traduce a la API REST de **Grimmory 3.7.0** (manera B: no escribe en la base de datos). Python 3.13, solo biblioteca estándar.

## Arranque con Docker Compose

```bash
docker compose --profile bridge up -d --build
```

- Página de enlace: <http://localhost:8080/> (enlaza la cuenta de Grimmory y las credenciales KOReader).
- Salud: `/healthz`.
- Datos persistentes: volumen `bridge-data` (`/data/bridge.sqlite3`).
- Variables: `GRIMMORY_BASE_URL` (por defecto `http://grimmory:6060`), `BRIDGE_DATA_DIR`, `BRIDGE_SECRET`, `BRIDGE_PORT`, `BRIDGE_PLUGIN_DIR`, `BRIDGE_INDEX_TTL`, `BRIDGE_INDEX_REFETCH_MIN`.

En local sin Docker (desde la raíz del repo):

```bash
python -m bridge
```

## Qué implementa (F2)

Bajo `/api/v1/koreader`, con `x-auth-user` / `x-auth-key` (usuario KOReader y MD5 de su contraseña):

| Endpoint | Comportamiento |
|---|---|
| `GET /users/auth` | Valida las credenciales KOReader guardadas en el enlace |
| `GET /syncs/progress/{hash}` | Progreso nativo de Grimmory (`GET /api/koreader/syncs/progress/{hash}`) |
| `PUT /syncs/progress` | Reenvía a `PUT /api/koreader/syncs/progress`: Grimmory guarda el xpointer, convierte a CFI y actualiza estado |
| `POST /plugin/match-check` | Índice `current_hash` → libro/archivo construido por API con peticiones `Range` (opción B3); devuelve `libraryVersion` |
| `GET /plugin/version` | `serverVersion`, `pluginVersion` (leído de `main.lua`) y `capabilities` (`bookStateEditTimes`) |
| `GET /plugin/package` | Zip de `bookbridgegr.koplugin` (`main.lua` bajo `bookbridgegr.koplugin/`) |
| `POST /plugin/book-states` | Estado y valoración en ambos sentidos, regla de conflicto por fecha (ver abajo); `reviewNoteSet: false` (Grimmory no tiene reseña personal) |
| `POST /plugin/progress` | Progreso masivo (lotes de 100 del barrido) |
| `POST /plugin/sweeps` | Registra el resumen y devuelve `libraryVersion` |
| `GET /plugin/catalog/root` | `{"sections": []}` (el catálogo llega en F4) |

Cualquier otra ruta responde 404 (el plugin degrada lo que no anuncia).

### Enlace de cuenta

`POST /link` (formulario de la página web) hace login en Grimmory, crea/actualiza las credenciales KOReader de la cuenta (`PUT /api/v1/koreader-users/me`, `PATCH .../sync?enabled=true`), guarda el refresh token cifrado (XOR con flujo HMAC-SHA256 + etiqueta, clave `BRIDGE_SECRET`) y descarta la contraseña. El access token vive en memoria y se renueva con el refresh token rotado en exclusión mutua.

### Estado y valoración

- `reading` ↔ `READING`/`RE_READING`/`PARTIALLY_READ`; `complete` ↔ `READ`; `abandoned` ↔ `PAUSED`/`ABANDONED`.
- Gana el cambio más reciente por fecha (`YYYY-MM-DD` UTC; los `*EditedAt` en epoch se convierten a fecha). Empate del mismo día: se queda el servidor, salvo `complete` o `abandoned` del dispositivo frente a `reading` del servidor. Borrar valoración (`ratingCleared`) sigue la misma regla.
- Los cambios hechos en la web se detectan releyendo el libro (`GET /api/v1/books/{id}`); la fecha de modificación del lado web no la expone la API, así que se registra el día en que el puente lo detecta.
- Limitación conocida: las reseñas personales no tienen equivalente en Grimmory (`reviewNoteSet: false`).

### Progreso y conversión de posiciones

En F2 el puente no convierte posiciones: delega en el endpoint kosync nativo de Grimmory, que ya convierte xpointer → CFI al guardar y CFI → xpointer al espejar el progreso web. El conversor propio (xpointer ↔ CFI) hará falta en F3 para los subrayados, donde Grimmory no lo expone por API.

## Pruebas

```bash
python -m unittest discover -s bridge/tests -v
```

9 pruebas: cifrado, registro, enlace/auth (incluida rotación del refresh y recarga de credenciales), versión/paquete, índice hash por rangos con paginación, progreso, conflictos de estado/valoración y servidor HTTP completo contra una Grimmory falsa.
