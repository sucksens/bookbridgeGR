# bookbridgeGR

Sincronización entre KOReader (Kindle) y **Grimmory 3.7.0** a través de un puente externo.

Uso personal. Proyecto en construcción: ver `PLAN.md`.

## Piezas

| Pieza | Dónde | Estado |
|---|---|---|
| Plugin de KOReader | `koreader-plugin/bookbridgegr.koplugin/` | v0.9.3: bifurcación, renombrado, atribución, rendimiento, corrección del dashboard y botón Wi‑Fi de tres estados en Inicio (133/133 pruebas) |
| Puente | `bridge/` | F2–F6 hechas (v0.9.0): enlace de cuenta, índice hash, progreso, estado/valoración, sesiones de lectura, subrayados, marcadores, catálogo completo, tablero completo, manifiesto masivo y endurecimiento (reintentos, cola durable, caché, backups, healthcheck) |
| Entorno local (Docker Compose) | `docker-compose.yml`, `tools/koreader/` | F0 validada; puente incluido en el perfil `bridge` |

- **Manera B**: el puente habla con la API REST de Grimmory y con sus endpoints kosync nativos. No escribe en la base de datos.
- El plugin es una bifurcación del plugin de KOReader de [BookOrbit](https://github.com/bookorbit/bookorbit) (AGPL-3.0 con términos adicionales); conserva el aviso «Powered by BookOrbit» que exige su licencia.

## Arranque rápido

```bash
cp .env.example .env
docker compose --profile bridge up -d --build
```

- Grimmory de pruebas: <http://localhost:6060> (documentación de la API en `/api/docs`).
- Puente: <http://localhost:8080> (página de enlace de cuenta y estado).
- KOReader en el navegador: <http://localhost:6080/vnc.html> (requiere `--profile bridge --profile koreader`).

Los libros de prueba van en `libros_pruebas/` (no se versionan). Credenciales de la instancia local y estado detallado: `docs/entorno-local.md`.

Pruebas del plugin (dentro de la imagen de KOReader):

```powershell
pwsh tools/koreader/run-specs.ps1
```

Pruebas del puente:

```bash
python -m unittest discover -s bridge/tests -v
```

## Documentación

- `PLAN.md` — plan de implementación, fases y decisiones.
- `CHANGELOG.md` — historial de versiones publicadas.
- `docs/entorno-local.md` — entorno Docker, KOReader local y resultados de las fases.
- `bridge/README.md` — contrato del puente, enlace de cuenta, conversor, reglas y catálogo.
- `docs/referencia-plugin-bookorbit.md` — contrato HTTP y arquitectura del plugin original.
- `docs/inventario-grimmory-3.7.0.md` — API, autenticación y esquema de Grimmory 3.7.0.

## Flujo de trabajo con Git

- Todo cambio va en este repositorio local, en la rama `main`.
- **Un commit por cambio importante**, no uno por hito: si dentro de una fase se tocan cosas independientes (p. ej. script de renombrado, página de atribución, adaptación de un módulo), cada una lleva su commit.
- Mensajes con tipo y alcance: `feat(plugin): …`, `fix(puente): …`, `docs: …`, `test: …`, `chore: …`.
- Las etiquetas (`v0.x.y`, anotadas) marcan los hitos y versiones que se quieran señalar; no sustituyen a los commits.
- No se versionan: `.env`, `libros_pruebas/`, artefactos de compilación ni secretos.
- Antes de cada commit: `git status` limpio de lo que no toca y pruebas que apliquen en verde.
