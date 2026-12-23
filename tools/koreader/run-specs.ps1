# Ejecuta todas las especificaciones del plugin en la imagen de KOReader.
# Uso desde cualquier carpeta del repo:
#   pwsh tools/koreader/run-specs.ps1
#   pwsh tools/koreader/run-specs.ps1 -Image bookbridgegr/koreader:dev
param(
    [string]$Image = "bookbridgegr/koreader:dev"
)

$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

& docker run --rm `
    -v "${repo}\koreader-plugin:/work/koreader-plugin:ro" `
    -v "${PSScriptRoot}\run-specs.sh:/run-specs.sh:ro" `
    -w /work `
    $Image sh /run-specs.sh

exit $LASTEXITCODE
