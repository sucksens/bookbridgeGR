#!/bin/sh
# Ejecuta todas las especificaciones del plugin dentro de la imagen de KOReader.
#
# Uso desde la raíz del repo (Windows):
#   pwsh tools/koreader/run-specs.ps1
# o directamente con Docker:
#   docker run --rm \
#     -v "$PWD/koreader-plugin:/work/koreader-plugin:ro" \
#     -v "$PWD/tools/koreader/run-specs.sh:/run-specs.sh:ro" \
#     -w /work bookbridgegr/koreader:dev sh /run-specs.sh
#
# Sale con 0 solo si pasan todas.

cd /work || exit 2
LUAJIT=/opt/koreader/usr/lib/koreader/luajit
pass=0
fail=0
: > /tmp/specs-failures.txt

for f in koreader-plugin/spec/*_test.lua; do
    name=$(basename "$f")
    out=$("$LUAJIT" "$f" 2>&1)
    rc=$?
    if [ $rc -eq 0 ] && [ -n "$out" ]; then
        pass=$((pass + 1))
    else
        fail=$((fail + 1))
        {
            echo "### $name (rc=$rc)"
            printf '%s\n' "$out" | tail -n 8
        } >> /tmp/specs-failures.txt
    fi
done

echo "RESULTADO: pass=$pass fail=$fail"
if [ $fail -gt 0 ]; then
    echo "--- fallos ---"
    cat /tmp/specs-failures.txt
    exit 1
fi
exit 0
