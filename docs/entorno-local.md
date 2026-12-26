# Entorno local de desarrollo y pruebas

Todo el entorno va en Docker Compose, en este mismo repo. Convenciones ya decididas:

- **Manera B**: el puente habla con la API REST de Grimmory.
- **Nombre**: `bookbridgeGR` para el proyecto. En minúsculas donde el sistema lo exige: carpeta `bookbridgegr.koplugin`, `name = "bookbridgegr"`, módulos `bookbridgegr_*.lua`, clave de ajustes `G_reader_settings.bookbridgegr`, imagen `bookbridgegr/…`.
- **Uso personal**. Aun así, el aviso «Powered by BookOrbit» se queda en la página «Acerca de»: la licencia lo exige también a las versiones renombradas (ver `PLAN.md`, §3.3).

## 1. Qué se levanta

```
Navegador del PC (Windows)
  ├─ http://localhost:6060          Grimmory 3.7.0 de pruebas (y /api/docs)
  ├─ http://localhost:8080          puente  (manera B)
  └─ http://localhost:6080/vnc.html KOReader oficial en pantalla remota

Red interna de Compose
  grimmory  ──▶ mariadb
  bridge   ──▶ grimmory:6060        API REST de Grimmory, con el JWT de la cuenta enlazada
  koreader ──▶ bridge:8080          contrato del plugin: http://bridge:8080/api/v1

Carpetas del proyecto
  ./libros_pruebas                         biblioteca de pruebas (ya tiene 6 EPUB)
  ./koreader-plugin/bookbridgegr.koplugin  el plugin, montado dentro de KOReader
  ./bridge                                el puente (por escribir)
```

| Servicio | Imagen | Puerto en el PC | Volúmenes | Perfil |
|---|---|---|---|---|
| `mariadb` | `lscr.io/linuxserver/mariadb:11.4.8` | — | `mariadb-config` (volumen con nombre) | siempre |
| `grimmory` | `grimmory/grimmory:v3.7.0` | 6060 | `grimmory-data:/app/data`, `./libros_pruebas:/books`, `bookdrop:/bookdrop` | siempre |
| `bridge` | `bookbridgegr/bridge:dev` (se construye de `./bridge`) | 8080 | `bridge-data:/data`, `./libros_pruebas:/books:ro` | `bridge` |
| `koreader` | `bookbridgegr/koreader:dev` (se construye de `tools/koreader`) | 6080 | `koreader-data:/koreader-data`, plugin, `./libros_pruebas:/books` | `koreader` |

`mariadb` y `grimmory` reproducen el compose oficial de Grimmory 3.7.0 (`deploy/compose/docker-compose.yml`), con tres diferencias: la versión va fijada, la documentación de la API está activada y `/config` de MariaDB va en un volumen con nombre, porque los datos de una base no funcionan bien en una carpeta de Windows montada.

## 2. Cómo se levanta

```bash
cp .env.example .env            # una vez; ajusta puertos y zona horaria

docker compose up -d            # Grimmory de pruebas + MariaDB (funciona hoy)
docker compose logs -f grimmory # tarda alrededor de un minuto en estar listo

# Cuando exista ./bridge:
docker compose --profile bridge up -d --build

# Y para KOReader (llevan siempre los dos perfiles: koreader depende de bridge):
docker compose --profile bridge --profile koreader up -d --build
```

El archivo está validado con `docker compose config` en los dos escenarios. **No se ha levantado todavía**: la primera vez que se haga, puede salir algo que corregir.

Otros comandos útiles:

```bash
docker compose ps                       # estado y salud
docker compose restart koreader         # reiniciar KOReader tras cambiar el plugin
docker compose logs -f koreader         # mensajes del plugin
docker compose exec grimmory wget -qO- http://localhost:6060/api/v1/version
docker compose down                     # parar sin perder datos
docker compose down -v                  # borrarlo todo y empezar de cero
```

## 3. Cómo correr KOReader en local

### 3.1 Lo que se comprobó

**KOReader ya no publica build para Windows.** En los cuatro lanzamientos más recientes (v2026.03, v2026.07, v2026.07.1 y el canal nocturno `ota`) no hay ningún ejecutable de Windows. Lo que hay: APK de Android, AppImage y `.deb` de Linux, paquetes para lectores (Kindle, Kobo, PocketBook, Remarkable, Cervantes) y macOS. Instalar `koreader.exe` y copiar el plugin no es una opción.

**El AppImage de Linux trae varios «dispositivos» y elige según el entorno** (`frontend/device/sdl/device.lua`, líneas 503–514):

| Condición | Perfil |
|---|---|
| variable `APPIMAGE` definida | `AppImage`: escritorio, sin interruptor de Wi-Fi |
| `KO_MULTIUSER` | `Desktop` |
| **ninguna de las anteriores** | **`Emulator`** |

La variable `APPIMAGE` solo la pone el runtime del AppImage, pero además el `AppRun`/`koreader.sh` extraído **exporta `KO_MULTIUSER=1`**, así que lanzarlo a mano cae en el perfil `Desktop` (sin interruptor de Wi‑Fi). Para obtener `Emulator` hay que invocar `reader.lua` directamente sin `KO_MULTIUSER` ni `APPIMAGE`; eso es lo que hace `tools/koreader/start.sh`. Ese perfil (líneas 152–167, 462–501):

- se comporta como pantalla de tinta electrónica;
- tiene **Wi-Fi simulado**: apagarlo o encenderlo desde el menú cambia el ajuste `emulator_fake_wifi_connected` y, dos segundos después, emite `NetworkConnected` o `NetworkDisconnected`;
- tiene **suspensión simulada**: suspender y reanudar pasan por el salvapantallas.

Es justo lo que hace falta para probar los caminos del plugin «sin conexión, encolar y drenar al reconectar» y «capturar al suspender». Con el Wi-Fi simulado apagado el contenedor sigue teniendo red: solo KOReader cree que no la tiene, que es lo que interesa.

### 3.2 Lo que se propone: KOReader en Docker, visto en el navegador

El AppImage extraído dentro de un contenedor, con Xvfb (pantalla virtual), x11vnc y noVNC. Ventajas:

- Todo el entorno en un solo `docker compose up`, en la misma red que el puente: el plugin usa `http://bridge:8080` sin depender de la red del PC.
- El plugin se monta desde el repo: cambiar un archivo Lua y reiniciar KOReader ya está.
- Reproducible: misma versión de KOReader para cualquier equipo.

Los archivos están en `tools/koreader/` (`Dockerfile` y `start.sh`). **Validada el 2026-12-23** y **corregida el 2026-12-26** para que arranque de verdad con perfil Emulator: la imagen construye (1,09 GB) y KOReader arranca dentro con perfil Emulator, SDL sobre X11, noVNC respondiendo en el puerto 6080 y `luajit` en `/opt/koreader/usr/lib/koreader/luajit`. Todos los datos que faltaban por confirmar quedaron comprobados:

- los paquetes del `Dockerfile` bastan; el AppImage extrae su propia ruta y sus librerías;
- `/opt/koreader/AppRun` → `usr/bin/koreader` → `../lib/koreader/koreader.sh` exporta `KO_MULTIUSER=1` (perfil Desktop), por lo que `start.sh` lanza `/opt/koreader/usr/lib/koreader/reader.lua` directamente con `KO_MULTIUSER` desactivado; el perfil resultante es Emulator y el Wi‑Fi simulado se puede apagar y encender;
- el arranque deja en el log un aviso `mount: /sys/kernel/debug: permission denied` que no impide nada;
- `luajit` funciona: las 127 especificaciones del plugin original pasan dentro de la imagen (`sh run-specs.sh` en la copia de referencia);
- el tamaño es de 1,09 GB.

### 3.3 Alternativas

| Opción | Qué cubre | Cuándo usarla |
|---|---|---|
| **Docker + noVNC** (propuesta) | El plugin entero, con Wi-Fi y suspensión simulados, en la red del puente | El día a día |
| WSL2 + WSLg: el mismo AppImage extraído dentro de la distro WSL | Lo mismo, con ventana nativa y más fluidez | Si la pantalla remota resulta incómoda |
| Emulador Android con el APK (`koreader-android-x86_64-…apk` de los nocturnos) | El ciclo de vida real de Android y su gestor de red | Antes de dar por buena una versión |
| Kindle real | Wi-Fi, suspensión y rendimiento reales | Aceptación final |

En Android, KOReader guarda sus datos en `<almacenamiento externo>/koreader`, así que el plugin va en `<almacenamiento externo>/koreader/plugins/` (se sube con `adb push`).

### 3.4 Qué versión de KOReader

El plugin original anota que `ui.highlight.mergeHighlights` no existe en «KOReader 2026.07 y anteriores». Con el estable `v2026.07.1` puede que alguna función secundaria (fechar la edición de notas en PDF) esté degradada. Conviene probar al final contra **la misma versión que tenga el Kindle**. El nocturno se cambia con `KOREADER_URL` en `.env`; ojo, los nocturnos se van rotando y las direcciones caducan.

## 4. Cómo se instala el plugin

KOReader busca plugins en dos sitios (`frontend/pluginloader.lua`, líneas 194–196): `plugins/` dentro de su instalación y `plugins/` dentro de su carpeta de datos. La carpeta de datos la fija la variable `KO_HOME` (`datastorage.lua`, líneas 19–20).

- **En KOReader en Docker**: ya está montado. `./koreader-plugin/bookbridgegr.koplugin` aparece en `/koreader-data/plugins/bookbridgegr.koplugin`. No hay que copiar nada; solo reiniciar KOReader.
- **En el Kindle**: copiar la carpeta `bookbridgegr.koplugin` a `koreader/plugins/` por USB, o dejar que el propio plugin se instale desde el puente (`GET /plugin/package`).
- **Zip preconfigurado**: el puente lo genera con `bookbridgegr_provision.lua` dentro (misma forma que el original).

Los plugins de usuario tienen que estar activados en KOReader (el ajuste `plugins_disable_external` debe estar apagado, que es lo que viene por defecto).

Dónde mirar cuando algo falla: `docker compose logs -f koreader` y `crash.log` dentro del volumen `koreader-data`.

## 5. Biblioteca de pruebas

`./libros_pruebas/` es la biblioteca de pruebas. La ven los tres contenedores con los mismos bytes, así que el hash de cada libro coincide y el emparejamiento funciona sin más.

Ya tiene 6 EPUB:

| Libro | Sirve para |
|---|---|
| *Condición artificial* (Matabot 02) y *Protocolo rebelde* (Matabot 03), de Martha Wells | Serie con número: agrupar por serie y ordenarla |
| *Las ovejas de Glennkill* y *¡Que viene el lobo!*, de Leonie Swann | Dos libros de un mismo autor: sección de autores |
| *El brujo del cuervo*, de Ngũgĩ wa Thiong'o | Autor único; nombre con apóstrofo y tilde |
| *Computer Networking Bible*, de Kevin Sims | No ficción, título largo |

Los nombres con paréntesis, corchetes y comas (`(z-library.sk, 1lib.sk, …)`) vienen bien para ver cómo los trata el catálogo y el renombrado al descargar.

Sugerencias para completar la biblioteca, si se quiere:

- un PDF, para el caso de posiciones por página;
- un libro de la serie Matabot que falte (01), para ver la serie incompleta;
- un mismo título en dos formatos (EPUB y PDF), para el formato alternativo.

Los libros no van al repositorio: `.gitignore` excluye `libros_pruebas/`. KOReader deja junto a cada libro una carpeta `<nombre>.sdr` con sus notas de lectura; también queda excluida.

Para que las pruebas de «traer lo que hay en el servidor» tengan algo que traer, conviene leer un rato en el lector web de Grimmory antes de sincronizar: hace avanzar el progreso, y un subrayado o un marcador creados ahí son los que el plugin debe recibir.

## 6. Preparar la instancia de pruebas

La primera vez, en `http://localhost:6060`:

1. Crear la cuenta de administrador (también se puede con `POST /api/v1/setup`; el estado va en `GET /api/v1/setup/status`).
2. Crear una biblioteca que apunte a `/books` y escanearla.
3. En los ajustes de dispositivo, sección KOReader: crear las credenciales y activar la sincronización.
4. Con el puente: enlazar la cuenta desde su página, con el usuario y la contraseña de Grimmory.

La documentación interactiva de la API está en `http://localhost:6060/api/docs` y el OpenAPI en `/api/openapi.json`.

**Ya hecho el 2026-12-23 (instancia de pruebas actual):**

| Cosa | Valor |
|---|---|
| Cuenta de administrador | usuario `admin`, contraseña `bookbridge_local_admin` (correo `admin@bookbridge.local`) |
| Biblioteca | id 1, nombre «Pruebas», ruta `/books` (→ `./libros_pruebas`), formatos EPUB y PDF |
| Libros | 6, escaneados y con metadatos (autores, series, portadas) |
| Credenciales KOReader | usuario `koreader`, contraseña `koreader_local_pass`, sincronización activada (id 1) |
| Puente (perfil `bridge`) | contenedor `bookbridgegr-bridge-1` en <http://localhost:8080>, enlazado a `http://grimmory:6060`; página de enlace en `/` |

Para repetir el alta desde cero: `docker compose down -v`, `docker compose up -d` y seguir los pasos de arriba. El estado de la biblioteca y de los libros medidos (progreso, estado, sesiones) queda en los volúmenes con nombre.

## 7. Direcciones que usa cada pieza

| Quién | Hacia dónde | Dirección |
|---|---|---|
| Navegador | Grimmory | `http://localhost:6060` |
| Navegador | puente | `http://localhost:8080` |
| Navegador | KOReader | `http://localhost:6080/vnc.html` |
| puente | Grimmory | `http://grimmory:6060` |
| plugin (en Docker) | puente | `http://bridge:8080` (el plugin añade `/api/v1`) |
| plugin (WSLg) | puente | `http://localhost:8080` |
| plugin (Kindle o Android en la red local) | puente | `http://<IP del PC>:8080`; Windows tiene que permitir el puerto 8080 en la red privada |

## 8. Ciclo de trabajo

1. Cambiar el plugin → `docker compose restart koreader`.
2. Cambiar el puente → `docker compose --profile bridge up -d --build bridge` (o ejecutarlo en el IDE contra `http://localhost:6060`, que es el mismo puerto que publica el contenedor).
3. Ver qué pasó:
   - `docker compose logs -f koreader`
   - `docker compose logs -f bridge`
   - la web de Grimmory (progreso, subrayados, sesiones);
   - `http://localhost:6060/api/docs` para consultar el estado por API.
4. Empezar de cero: `docker compose down -v` y repetir §6.

En el emulador, apagar y encender el Wi-Fi desde el menú de red de KOReader dispara los mismos eventos que en un lector real. Suspender y reanudar, igual.

## 9. Qué está verificado y qué no

Verificado el 2026-12-23:

| Hecho | Cómo se sabe |
|---|---|
| Docker Desktop 29.10.2, Compose v5.8.1 y WSL2 funcionando en este PC | `docker version`, `docker compose version` |
| `docker compose up -d` levanta MariaDB y Grimmory 3.7.0; ambas quedan `healthy` y `/api/v1/healthcheck` responde `UP` | `docker compose ps`, `GET /api/v1/healthcheck` |
| La instancia se aprovisiona por API: `POST /api/v1/setup` crea el admin, `POST /api/v1/auth/login` devuelve tokens (`expires=7200`) | llamadas reales |
| Grimmory lee `./libros_pruebas` montado desde Windows como `/books`: biblioteca id 1, 6 libros escaneados en 2 s, metadatos y portadas extraídos | `PUT /api/v1/libraries/1/refresh`, `GET /api/v1/books` |
| Flyway de la instancia está en **V150** | consulta a `flyway_schema_history` |
| **El MD5 parcial de KOReader coincide con `book_file.current_hash` en los 6 libros** (offsets 0, 1024, 4096, …; el primer bloque es el offset 0, no 256) | comparación directa archivo ↔ base de datos |
| El sync KOReader nativo funciona: `PUT /api/koreader/syncs/progress` con un xpointer válido guarda el progreso, `GET` lo devuelve, cambia `readStatus` a `READING`, **convierte el xpointer a CFI** (`/body/DocFragment[1]/body/div[1]` → `epubcfi(/6/2!/4/2)`) y escribe el slot web | llamada real; log `saveProgress` |
| El espejo inverso también: `POST /api/v1/books/progress` con **`fileProgress` + `bookFileId`** actualiza `epubProgress` y `koreaderProgress` (55 %), y `GET /api/koreader/...` devuelve el xpointer `/body/DocFragment[3]/body/div` con `device=Grimmory` | llamada real |
| **Trampa**: `POST /books/progress` con el campo legado `epubProgress` (sin `fileProgress`) deja el progreso por archivo un paso atrasado; el puente tiene que usar `fileProgress` | llamada real; `ReadingProgressService.updateReadProgress` |
| Facetas disponibles: `author`, `genre`, `tag`, `mood`, `series`, `publisher`, `language`, `file_type`, `library`, `shelf`, `shelf_status`, `read_status`, `personal_rating`, `page_count`… y orden (`sort`: `addedOn`, `-addedOn`, `title`, …) | `GET /api/v1/books/facets` y `/books/facets/{nombre}` |
| `/books/page` devuelve `content`, `page{number,size,totalElements,totalPages,cursor}` y `links` con `cursor` para la página siguiente | llamada real |
| La ficha `GET /books/{id}` **no trae `title` en la raíz** (está en `metadata.title`); `primaryFile` sí trae `id`, ruta y tamaño | llamada real |
| Miniatura: `image/jpeg`, 24 KB; `/books/{id}/content` acepta `Range` (206, `Content-Range`); `/books/{id}/download` devuelve el archivo (1461045 B); `/books/{id}/download-all` también | llamadas reales |
| `/books/{bookId}/files/{fileId}/download` es **solo para archivos adicionales**: con el archivo primario responde 400 | llamada real |
| Estado y valoración: `POST /books/status` y `PUT /books/personal-rating` funcionan; un estado inválido (`NO_EXISTE`) responde **200 y deja `readStatus` en `UNSET`** | llamada real |
| `POST /api/v1/reading-sessions` responde 202 y **no deduplica**: dos envíos iguales crean dos sesiones | llamada real; `totalElements=2` |
| Anotaciones: `POST` 200, duplicado por CFI → **409**, `PUT` y `DELETE` funcionan; marcadores con CRUD | llamadas reales |
| La imagen de KOReader en Docker construye (1,09 GB), arranca en perfil **Emulator** (SDL3/X11, `KO_HOME=/koreader-data`), noVNC responde 200 y `luajit` está en `/opt/koreader/usr/lib/koreader/luajit` | build y ejecución reales |
| **Las 127 especificaciones del plugin original pasan** dentro de la imagen de KOReader | ejecución en contenedor; `pass=127 fail=0` |
| Con la bifurcación F1, **128/128 pasan** (`pwsh tools/koreader/run-specs.ps1`) y KOReader carga `bookbridgegr.koplugin` sin `crash.log` | ejecución en contenedor |
| KOReader busca plugins en `plugins/` y en `<KO_HOME>/plugins/`; no hay build de Windows | fuente de KOReader |
| **F2**: el puente (`python:3.13-alpine`) se construye y corre por `docker compose --profile bridge up -d --build`; `/healthz` responde y la página `/` enlaza la cuenta | build, arranque y POST `/link` reales |
| El puente enlazado sirve por HTTP real: `users/auth` (401 con clave mala, 200 con buena), `plugin/version`, `plugin/package` (zip del plugin), `match-check` (6/6 libros, `lv-82e27586b551599d`), `syncs/progress` ida y vuelta, `book-states` (estado y valoración; borrado con `ratingCleared`), `plugin/progress` masivo y `plugin/sweeps` | llamadas reales contra el contenedor y Grimmory |
| El índice hash por rangos (B3) reproduce `current_hash` en los 6 libros y sigue la paginación por cursor de `/books/page` | prueba unitaria y verificación directa |
| El código del plugin no contiene `bookorbit` fuera de los textos legales (tras `v0.3.1`) | búsqueda en el árbol versionado |
| **F0–F6 — puente**: **62/62 pruebas** unitarias en verde; el plugin sigue en **128/128**; `plugin/version` anuncia `bookStateEditTimes`, `sidecarState`, `annotationPendingBooks`, `bookmarkSync`, `catalogListsV2`, `catalogPublishedSort`, `catalogBooksQuery`, `catalogDeviceBooks`, `catalogBulkManifest`, `catalogDashboardSections` y versión de plugin 0.9.0 | `python -m unittest discover -s bridge/tests -v`, `tools\koreader\run-specs.ps1` |
| **F3 — sesiones**: `POST /plugin/page-stats` responde `watermark`, deduplica reenvíos y crea sesiones en Grimmory (`202`) con duración, progreso y `page N of T`; una sesión real de KOReader de 120 s (libro 5) quedó registrada; la sesión sintética de prueba se borró después | llamadas reales contra Grimmory y consulta a `reading_sessions` |
| **F3 — conversor**: coincide con el CFI real de Grimmory en progreso (`/body/DocFragment[17]/body/p[147]/text().254` ↔ `epubcfi(/6/34!/4/296:254)`) y traduce puntos, rangos y libros anidados con la misma semántica que crengine en KOReader (índices por hermanos, verificado ejecutando crengine en el contenedor de KOReader) | pruebas unitarias y sonda con `CreDocument` real |
| **F3 — subrayados y marcadores**: contra Grimmory real, el puente sube un subrayado y un marcador (CFI y xpointer esperados), no rebota lo propio, detecta ediciones web como `edit`/`add`, acusa y confirma, adopta posiciones corregidas y claves locales de marcador, devuelve `pending: []` tras acusar y responde `positionIncompatible` a PDF; los datos de prueba se borraron (0 anotaciones, 0 marcadores) | llamadas HTTP reales al puente y a Grimmory; limpieza con `DELETE` |
| **F4 — catálogo**: contra Grimmory real funcionan `catalog/root` (6 secciones), `catalog/books` con orden por título/autor/serie/fecha, filtros, búsqueda, `buckets`, `ids`/`excludeIds`, secciones `authors`/`series`/`libraries`/`collections`/`smart-scopes`, `books/device` y la ficha (`/catalog/books/5`: descripción, géneros, tags, serie, relacionados, colecciones y archivo) | llamadas HTTP reales al puente y a Grimmory |
| **F4 — descargas y media**: la ficha del libro 5 devuelve `sizeBytes=717810` y `fileHash=a808c378…`; `/catalog/files/5/download` devuelve 200 con 717810 bytes, `Content-Length` exacto y `x-bookbridgegr-file-hash`; miniatura (JPEG 16973 B) y foto de autor (JPEG 58166 B) responden 200 `image/jpeg` | llamadas reales; hash parcial comparado en Python |
| **F4 — acciones**: `PUT read-status` (`on_hold`→PAUSED, `unread`→UNSET) y `PUT rating` (5 y `null`) escriben en Grimmory; `want_to_read` crea la estantería `Quiero leer`, asigna el libro y al pasar a `reading` lo saca; la estantería y los cambios de prueba se restauraron (libro 1 en `UNSET`, `personalRating` nulo, solo `Favorites` en estanterías) | llamadas HTTP reales y limpieza con `DELETE /shelves/{id}` |
| **F5 — manifiesto**: `GET /catalog/manifest?size=2` devuelve páginas con `nextCursor`, `manifestVersion=lv-82e27586b551599d` y `hasNext` (en v0.7.1: página 1 `[1, 4]`, página 2 `[3, 2]`, 3 páginas para los 6 libros); cada item lleva `files[]` solo con el archivo primario descargable y `sizeBytes`/`fileHash` exactos (p. ej. libro 1: 1461045 B, `6dc1ee…`; libro 5: 717810 B, `a808c3…`); `ids=5,6` (igual que `ids=6,5`) devuelve ambos con tamaños y `hasNext=false`; un cursor basura, uno de la versión anterior (`{v,o}`) o uno reutilizado con otro `format` o `q` responden `restartRequired: true` | llamadas HTTP reales contra Grimmory (v0.7.1) |
| **F5 — tablero**: `GET /catalog/dashboard` devuelve `displayName`, `continueReading` (3 lecturas en curso), `finishedThisYear`, `discover`, `totalBooks=6`, `browseCounts`, `libraries` y `readingStreak`; `discover` devuelve 6 libros; `sections/want-to-read` devuelve `[]` y `up-next-in-series` devuelve el siguiente libro de la serie en curso (Protocolo rebelde); un tipo desconocido responde 404 | llamadas HTTP reales; contraste con `/api/v1/users/me` y `/api/v1/stats/reading/days` |
| **v0.8.0 — tablero completo**: `GET /catalog/dashboard` (0,08 s) devuelve `achievements: false`, `highlightOfTheDay` con un subrayado real (libro 6, «La cabeza giró…»), `readingYear` de 371 días desde `2025-12-18` con los minutos de hoy (15) y `readingStreak`; `yearAgo` se omite porque no hay sesiones de hace un año; `finishedThisYear` filtra en fecha local; la segunda llamada usa la caché (0,07 s). `GET /settings/koreader` sin credenciales responde 200 HTML con el enlace `http://localhost:6060/settings/koreader`. Las magic shelves se listan con `/api/magic-shelves` (sonda creada y borrada: sección, dashboard `smartScopes=1` y `books/device` correctos) | llamadas HTTP reales contra Grimmory; prueba unitaria de zona horaria con `America/Mexico_City` en `bridge/tests/test_dashboard.py` |
| **v0.8.1 — historial y `yearAgo`**: se sembraron 63 sesiones de lectura en Grimmory vía API (historial repartido por 2026, racha de 8 días hasta hoy y libro 3 los días 2025-12-20, 21 y 23); el dashboard devuelve `readingYear` con 64 días activos (hoy 15 min), `yearAgo` con `El brujo del cuervo` (95 min, 3 días, `firstDay=2025-12-20`, `endProgress=41.0`) y racha 8/8 con los 7 días en verde; en KOReader (Inicio y Estadísticas) se ven el destacado, el año de lectura, «Hace un año» y la racha. La corrección usa `size=100` y paginación en `/api/v1/reading-sessions/book/{id}` (Grimmory rechaza `size>100`) | llamadas reales y capturas por noVNC |
| **v0.9.0 — F6 endurecimiento**: el puente arrancó sobre el volumen existente aplicando la migración automática de `stats_session` (columnas `attempts`/`next_attempt_at`/`last_error`/`last_attempt_at`) sin perder datos; `/healthz` devuelve `ok`, `linked`, `pendingSessions=0`, `deadSessions=0` y `lastBackupAt`; el trabajador creó la copia `bridge-20261223-225314.sqlite3` en `/data/backups` y `python -m bridge.backup verify` dio `OK: ok`; `/plugin/version` y el dashboard respondieron `0.9.0` con los datos previos (racha 8, `yearAgo` 95 min). Reintentos/cola/caché/backups/pruebas de servidor cubiertos por `bridge/tests/test_hardening.py` (20 pruebas) contra la Grimmory falsa con fallos inyectados | `docker compose up -d --build bridge`, `docker compose exec bridge python -m bridge.backup list`, `python -m unittest bridge.tests.test_hardening -v` |
| **v0.9.1 — Lotes A+B de rendimiento**: almacén runtime atómico + migración, flush de estado sin cambios, índice del outbox, peticiones agrupadas (dashboard/búsqueda/estanterías/serie/detalle) y caché de delivery-settings con TTL; plugin 0.9.1 (puente 0.9.0), **132/132** especificaciones del plugin y **62/62** pruebas del puente. Al reiniciar KOReader en Docker migró en vivo: `settings.reader.lua` pasó de 66 867 a 19 908 B, se crearon `bookbridgegr_runtime.lua` (5 757 B) y `bookbridgegr_dashboard_cache.lua` (35 622 B) y no hubo `crash.log` | `pwsh tools/koreader/run-specs.ps1`, `python -m unittest discover -s bridge/tests`, `docker compose --profile bridge --profile koreader restart koreader` (pendiente validación en teléfono antes de v0.10.0) |
| **v0.9.3 — Wi‑Fi de tres estados y perfil Emulator en Docker**: botón Wi‑Fi de Inicio con estados conectado (relleno), radio encendido sin red (gris) y apagado (`wifi-off`); `BoardData` separa `wifi_on` de `connected` y la acción alterna `toggleWifiOff`/`toggleWifiOn`. `tools/koreader/start.sh` lanza `reader.lua` sin `KO_MULTIUSER` (que `AppRun`/`koreader.sh` exportaba y hacía caer en Desktop, sin Wi‑Fi), por lo que el contenedor arranca en perfil Emulator. En noVNC se validó apagar el Wi‑Fi (pasa a `wifi-off` y «Sin conexión») y volver a encenderlo; **133/133** especificaciones del plugin y **66/66** pruebas del puente | `tools/koreader/run-specs.ps1`, `python -m unittest discover -s bridge/tests`, clic en el botón Wi‑Fi desde noVNC |

Sin comprobar todavía:

- La navegación del catálogo desde la interfaz gráfica de KOReader en noVNC (raíz, listas, ficha, miniaturas y descarga se validaron por HTTP contra el puente y Grimmory; falta verlo en la UI).
- Que Grimmory ignore las carpetas `*.sdr` que crea KOReader junto a los libros.
- Reglas de acceso con usuarios no administradores, umbrales del límite de tasa, rango admitido de `personal_rating`.
- La suspensión simulada del perfil Emulator desde la UI (el Wi‑Fi simulado ya se validó en Inicio en v0.9.3).

## 10. Cómo probar la sincronización a mano (F2–F5)

Con el stack levantado:

```bash
docker compose --profile bridge --profile koreader up -d --build
```

Si acabas de actualizar el puente o el plugin, reconstruye el puente y reinicia KOReader (`docker compose --profile bridge --profile koreader restart koreader`) para que cargue el plugin 0.9.3 (el puente sigue en 0.9.0). Para que el tablero use tu zona horaria, pon `TZ=America/Mexico_City` (o la tuya) en `.env`; para que el QR del login abra Grimmory desde el teléfono, ajusta `GRIMMORY_PUBLIC_URL` en `.env`.

| Quién | Dónde | Credenciales |
|---|---|---|
| KOReader (navegador) | <http://localhost:6080/vnc.html> → **Connect** | — |
| Plugin en KOReader | Icono de `bookbridgeGR` en la barra de menú, o **Tools › bookbridgeGR › Open bookbridgeGR** | servidor `http://bridge:8080`, usuario `koreader`, contraseña `koreader_local_pass` |
| Grimmory web | <http://localhost:6060> | usuario `admin`, contraseña `bookbridge_local_admin` |
| Página del puente | <http://localhost:8080> | debe decir «Cuenta enlazada» |

Pasos:

1. Abre <http://localhost:6080/vnc.html> y pulsa **Connect**. KOReader abre en el gestor de archivos, ya dentro de `/books` (los 6 EPUB de `libros_pruebas`). La guía rápida ya no sale.
2. Pulsa el icono de `bookbridgeGR` en la barra superior (o **Menú › Tools › bookbridgeGR › Open bookbridgeGR**). Como no hay sesión, aparece **Sign in to bookbridgeGR**.
3. Rellena **Server**: `http://bridge:8080`; **Username**: `koreader`; **Password**: `koreader_local_pass`. **Test** debe decir que el servidor responde; pulsa **Sign in**. (El plugin añade `/api/v1` y manda `x-auth-user` / `x-auth-key`.)
4. Vuelve al gestor de archivos y abre uno de los libros.
5. Con el libro abierto, pulsa el icono de `bookbridgeGR` (abre la hoja **This book**) y pulsa **Sync now**. El progreso actual se envía al puente y de ahí a Grimmory; las páginas siguientes aparecen en la hoja como «Sync now» o activa **Auto-sync** para que empuje al cerrar y tire al abrir.
6. Comprueba en Grimmory:
   - Web: <http://localhost:6060> → biblioteca **Pruebas** → abre el libro; el progreso de lectura aparece actualizado (y el estado pasa a «Leyendo»/READING).
   - Logs: `docker compose --profile bridge logs -f bridge` muestra `PUT /api/v1/koreader/syncs/progress` y `POST /api/v1/koreader/plugin/book-states`.
7. Sentido inverso: en el lector web de Grimmory, avanza la lectura de ese mismo libro. En KOReader, cierra y vuelve a abrir el libro (con **Auto-sync** activado) o pulsa **Sync now** / **Check now** en la hoja «This book». Si el remoto va por delante aparece el aviso **Jump to …% / Stay here**; pulsa **Jump** para ir a la posición que guardó Grimmory.
8. **Tiempo de lectura (F3):** tras leer unas páginas y cerrar o sincronizar, el plugin envía sus estadísticas por página (`POST /api/v1/koreader/plugin/page-stats`). El puente las convierte en sesiones y las publica en Grimmory (`POST /api/v1/reading-sessions`). Se ven en la web de Grimmory (estadísticas del libro) y por API/BD (`reading_sessions`).
9. **Subrayados y marcadores (F3):** con el libro abierto, selecciona texto para crear un subrayado (con o sin nota) y crea un marcador (dogear). Pulsa **Sync now** o cierra el libro para que el plugin los intercambie. En Grimmory se consultan por API:
   - `GET /api/v1/annotations/book/{id}` (con `Authorization: Bearer <token>`, el `cfi` generado y su texto/color/estilo/nota);
   - `GET /api/v1/bookmarks/book/{id}` (el marcador con su `cfi` y título).
   La pestaña **Notes** del detalle del libro (`/api/v1/book-notes`) queda reservada para las notas o reseñas personales que escribas en Grimmory: el puente no la lee ni la escribe.
   Editar el color, el estilo o la nota de una anotación o el título de un marcador desde Grimmory y volver a sincronizar en KOReader hace el camino inverso (`toApply.edit`/`toApply.add` en los logs del puente). Borrar en KOReader y sincronizar borra en Grimmory, y al revés llega como `toApply.delete`.

10. **Catálogo (F4):** pulsa el icono de `bookbridgeGR` (o **Tools › bookbridgeGR › Open bookbridgeGR**). Al entrar verás el **tablero (Home)** en F5 (o el menú raíz si el tablero no está disponible): tarjetas de estadísticas/racha, **Continue reading**, **Discover**, **Finished this year**, accesos a **Browse**, bibliotecas y estantes configurables; el botón de menú abre las secciones **All books**, **Authors**, **Series** y **Shelves**. Entra en **All books**: verás los libros con miniatura, autor, formato, estado y progreso; la lupa busca por título/autor/serie/ISBN y la barra superior permite ordenar, filtrar (estado, formato, biblioteca, dispositivo) y cambiar entre mosaico y lista. Abre una ficha (**Open book** / toca el libro) para ver géneros, etiquetas, descripción, serie, relacionados, colecciones y **Download**; al descargar, el archivo se valida por tamaño y MD5 parcial y queda enlazado para KOReader. En la ficha, los botones de estado/valoración escriben en Grimmory; «To read» usa la estantería `Quiero leer` de Grimmory (se crea al usarla). **Authors**, **Series** y **Shelves** abren sus listas, con filtros y orden. En el tablero, **Download** masivo (selección o un estante) usa el manifiesto paginado `/catalog/manifest` y descarga sin pedir ficha por libro.
11. **Tablero y manifiesto (F5 + v0.8.0):** los libros marcados como «To read» aparecen en el estante **Want to read** del tablero; las series con un libro leído/en lectura aportan su siguiente libro a **Up next in series**. Para comprobar el manifiesto por API: `GET /api/v1/koreader/plugin/catalog/manifest?size=2` (con cabeceras KOReader) devuelve `items`, `nextCursor`, `manifestVersion` y `hasNext`; repetir con `cursor=...` hasta recorrer la biblioteca. El tablero se consulta en `GET /api/v1/koreader/plugin/catalog/dashboard`: incluye `highlightOfTheDay` (un subrayado con texto, distinto cada día), `readingYear` de 371 días para el mapa de calor, `yearAgo` si hubo lectura tal día del año pasado, `achievements: false` y la racha; todo en la zona `TZ` del `.env`, que también se manda como `tz=` a Grimmory. **Magic shelves** (las magic shelves de Grimmory: filtros guardados que se crean en su web con *Save Filter*) aparece dentro de **Shelves** y como acceso del tablero; si no has creado ninguna, la lista sale vacía. En el protocolo siguen llamándose `smart-scopes`. El QR de la pantalla de login abre `GET /settings/koreader` del puente, que enlaza a Grimmory (`GRIMMORY_PUBLIC_URL`).

Notas de F2–F5:

- Se sincronizan **progreso**, **estado/valoración**, **sesiones de lectura**, **subrayados**, **marcadores** y **catálogo**. Los subrayados y marcadores solo aplican a EPUB: en PDF u otros formatos el puente responde `positionIncompatible` y el plugin los deja fuera sin fallar (plan para PDF y formatos alternativos en `docs/plan-formatos-y-pdf.md`).
- El catálogo lee las listas de Grimmory en cada petición (biblioteca personal); las miniaturas y descargas se proxean desde Grimmory. El tablero omite `readingGoal` (Grimmory no tiene meta de lectura) y de `achievements` envía `false`; el highlight del día usa solo subrayados con texto (no notas) y el mapa de calor combina servidor y dispositivo tomando el mayor por día.
- La pestaña **Notes** del detalle del libro queda para reseñas personales en Grimmory; el puente no la toca.
- Los subrayados se intercambian al abrir el libro, al sincronizar y en el barrido; si Grimmory no tiene el libro en el índice hash (porque cambió el archivo), no se empareja.
- La hora de las sesiones/estado/días se calcula con la zona `TZ` del compose (`.env`, `Etc/UTC` por defecto), que comparten Grimmory y el puente; las anotaciones creadas en la web toman su fecha de `createdAt` de Grimmory.
- La instancia local de pruebas tiene 63 sesiones de lectura sembradas por API (historial de 2026, racha de 8 días y las del 2025-12-20/21/23 del libro 3) para ver el mapa de calor y «Hace un año» en KOReader; son datos de prueba y se conservan.
- **Copias de seguridad del puente (F6):** automáticas en `/data/backups` (una al arrancar si no hay reciente y luego cada 24 h; se conservan 7). A mano, con el puente levantado: `docker compose exec bridge python -m bridge.backup backup`; para listar o verificar: `... python -m bridge.backup list` y `... verify /data/backups/<archivo>`. Para restaurar, para antes el puente (`docker compose --profile bridge stop bridge`), ejecuta `python -m bridge.backup restore <archivo> --yes` (deja una copia `.pre-restore-*`) y vuelve a arrancarlo.
- Si algo no responde: `docker compose --profile bridge --profile koreader ps` y `docker compose --profile bridge --profile koreader logs --tail 50 koreader` (y `bridge`).
