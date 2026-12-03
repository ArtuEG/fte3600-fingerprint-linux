#!/bin/sh
# Integra el driver focaltech_spi en un arbol de codigo de libfprint.
#   ./apply.sh /ruta/a/libfprint-vX.Y.Z
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
TREE=${1:?uso: apply.sh RUTA_LIBFPRINT}

mkdir -p "$TREE/libfprint/drivers/focaltech_spi"
cp "$HERE/focaltech_spi.c" "$HERE/focaltech_spi_sift.cpp" "$HERE/focaltech_spi_sift.h" \
   "$TREE/libfprint/drivers/focaltech_spi/"

python3 - "$TREE" <<'EOF'
import sys, re
tree = sys.argv[1]

p = f"{tree}/meson.build"
s = open(p).read()
if "'focaltech_spi'" not in s:
    s = s.replace(
        "    'elanspi': { 'spi': true, 'helper': ['udev'], 'optional': not have_spi },\n",
        "    'elanspi': { 'spi': true, 'helper': ['udev'], 'optional': not have_spi },\n"
        "    'focaltech_spi': { 'spi': true, 'helper': ['udev', 'opencv'], 'optional': not have_spi },\n", 1)
    s = s.replace(
        "    elif i == 'udev'\n",
        "    elif i == 'opencv'\n"
        "        opencv_dep = dependency('opencv4', required: false)\n"
        "        if not opencv_dep.found()\n"
        "            error('OpenCV 4 is required for @0@'.format(driver))\n"
        "        endif\n"
        "        optional_deps += opencv_dep\n"
        "    elif i == 'udev'\n", 1)
    assert "'focaltech_spi'" in s and "i == 'opencv'" in s, "no se pudo parchear meson.build"
    open(p, "w").write(s)

p = f"{tree}/libfprint/meson.build"
s = open(p).read()
if "focaltech_spi" not in s:
    s = s.replace(
        "    'elanspi' : files('drivers/elanspi.c'),\n",
        "    'elanspi' : files('drivers/elanspi.c'),\n"
        "    'focaltech_spi' : files('drivers/focaltech_spi/focaltech_spi.c',\n"
        "                            'drivers/focaltech_spi/focaltech_spi_sift.cpp'),\n", 1)
    s = s.replace("    'udev': files(),\n", "    'udev': files(),\n    'opencv': files(),\n", 1)
    assert "focaltech_spi" in s and "'opencv': files()" in s, "no se pudo parchear libfprint/meson.build"
    open(p, "w").write(s)
print("driver focaltech_spi integrado en", tree)
EOF
