# Procedencia de la bifurcación

Este plugin es una versión modificada de BookOrbit:

- **Original**: `bookorbit/bookorbit` — <https://github.com/bookorbit/bookorbit>
- **Versión importada**: rama `main`, commit `4bd897d55db341cb537e6565b564b64d42b0eb51` (2026-12-23), `PLUGIN_VERSION = "2.7.0"`.
- **Copyright**: (C) 2025-2026 neon y el resto de colaboradores de BookOrbit.
- **Licencia**: GNU AGPL v3 (solo) con términos adicionales no permisivos. Ver `LICENSE`, `NOTICE` y `ADDITIONAL_TERMS.md` en la raíz del repositorio y copiados dentro de `koreader-plugin/bookbridgegr.koplugin/`.

## Qué se importó

De `koreader-plugin/` del upstream:

| Original | En este repositorio |
|---|---|
| `bookorbit.koplugin/` (89 módulos Lua, 15 sprites, `l10n/`, `assets/`) | `koreader-plugin/bookbridgegr.koplugin/` |
| `spec/` (127 pruebas y 11 ayudantes) | `koreader-plugin/spec/` |
| `l10n/` (plantilla y utilidades de traducción) | `koreader-plugin/l10n/` |
| `tools/` (generador de sprites) | `koreader-plugin/tools/` |

No se importa el resto del repositorio de BookOrbit (servidor, aplicación web, etc.).

## Qué cambia en la bifurcación

Todo cambio respecto al upstream está en el historial de Git de este repositorio (a partir del commit de importación). En resumen:

- Identidad del producto renombrada a `bookbridgeGR` (carpeta, módulos, ajustes, textos visibles y estado local).
- El contrato con el puente conserva las rutas (`/api/v1/koreader/…`), cabeceras `x-auth-*`, cuerpos, nombres de campo y capacidades del original. **Se renombraron** los nombres propios de red: cabeceras `x-bookorbit-*` → `x-bookbridgegr-*` y centinela `bookorbit-web` → `bookbridgegr-web`. El puente `bookbridgeGR` replica los nombres nuevos; esta bifurcación ya no habla con un servidor BookOrbit original.
- Página «Acerca de / Avisos legales» con la atribución exigida por la licencia.
- Verificación de integridad opcional del paquete de autoactualización.

## Si hay que traer cambios del upstream

1. Añadir el remoto: `git remote add bookorbit https://github.com/bookorbit/bookorbit.git` y traer el commit deseado.
2. Comparar `koreader-plugin/` del upstream con nuestra base importada y portar solo los cambios que no toquen la identidad.
3. Reprocesar el renombrado con `tools/rebrand.py` (idempotente) y ejecutar todas las especificaciones (`tools/koreader/run-specs.sh`).
