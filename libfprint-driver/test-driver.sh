#!/bin/sh
# Prueba el driver focaltech_spi con los ejemplos de libfprint, SIN instalar nada en el sistema.
#   sudo sh libfprint-driver/test-driver.sh [enroll|verify|all] [n_verificaciones]
# Requiere haber compilado build/libfprint-v*/_build (meson + ninja).
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TREE=$(ls -d "$ROOT"/build/libfprint-v*/ | head -1)
B="$TREE/_build"
OUT="$ROOT/build/test"
WHAT=${1:-all}
NVER=${2:-5}
[ "$(id -u)" = 0 ] || { echo "ejecutalo con sudo"; exit 1; }
if [ "$WHAT" != verify ]; then rm -rf "$OUT/debug"; fi; mkdir -p "$OUT/debug"

python3 "$ROOT/probe.py" >/dev/null   # enlaza spidev (bufsiz 64K) y comprueba el chip

export LD_LIBRARY_PATH="$B/libfprint"
export G_MESSAGES_DEBUG="libfprint-focaltech_spi"
export FP_FOCALTECH_SPI_DEBUG_DIR="$OUT/debug"
cd "$OUT"

if [ "$WHAT" = enroll ] || [ "$WHAT" = all ]; then
    echo "=== REGISTRO: dedo INDICE DERECHO, 30 toques ==="
    echo "Pon el dedo, levantalo cuando avance la etapa, y repite moviendolo un poco."
    printf '6\n' | "$B/examples/enroll" 2>&1 | tee "$OUT/enroll.log"
fi

if [ "$WHAT" = verify ] || [ "$WHAT" = all ]; then
    echo
    echo "=== VERIFICACION: $NVER intentos con el INDICE DERECHO ==="
    ans="6\n"; i=1
    while [ $i -lt "$NVER" ]; do ans="${ans}y\n"; i=$((i + 1)); done
    printf "${ans}n\n" | "$B/examples/verify" 2>&1 | tee "$OUT/verify.log"
fi

if [ -n "${SUDO_UID:-}" ]; then chown -R "$SUDO_UID:$SUDO_GID" "$OUT"; fi
echo
echo "Logs en $OUT"
