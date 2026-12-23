# bookbridgeGR

Sincronización entre KOReader (Kindle) y **Grimmory 3.7.0** a través de un puente externo.

Uso personal. Proyecto en construcción: ver `PLAN.md`.

## Piezas

| Pieza | Dónde | Estado |
|---|---|---|
| Plugin de KOReader | `koreader-plugin/bookbridgegr.koplugin/` | F1 (bifurcación de BookOrbit) |
| Puente | `bridge/` | F2 |
| Entorno local (Docker Compose) | `docker-compose.yml`, `tools/koreader/` | F0 validada |

- **Manera B**: el puente habla con la API REST de Grimmory y con sus endpoints kosync nativos. No escribe en la base de datos.
- El plugin es una bifurcación del plugin de KOReader de [BookOrbit](https://github.com/bookorbit/bookorbit) (AGPL-3.0 con términos adicionales); conserva el aviso «Powered by BookOrbit» que exige su licencia.

## Arranque rápido

```bash
cp .env.example .env
docker compose up -d
```

- Grimmory de pruebas: <http://localhost:6060> (documentación de la API en `/api/docs`).
- Puente: <http://localhost:8080> (cuando exista `bridge/`).
- KOReader en el navegador: <http://localhost:6080/vnc.html> (requiere `--profile bridge --profile koreader`).

Los libros de prueba van en `libros_pruebas/` (no se versionan). Credenciales de la instancia local y estado detallado: `docs/entorno-local.md`.

## Documentación

- `PLAN.md` — plan de implementación, fases y decisiones.
- `docs/entorno-local.md` — entorno Docker, KOReader local y resultados de la Fase 0.
- `docs/referencia-plugin-bookorbit.md` — contrato HTTP y arquitectura del plugin original.
- `docs/inventario-grimmory-3.7.0.md` — API, autenticación y esquema de Grimmory 3.7.0.
