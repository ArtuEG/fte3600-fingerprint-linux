# Cambios

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y
[Versionado Semántico](https://semver.org/lang/es/). La versión vigente está en `version.py`.

## [0.2.0-beta.1] - 2026-12-03

Integración con el sistema: la huella funciona con **fprintd, GNOME y `sudo`**.

### Añadido
- `libfprint-driver/`: driver **`focaltech_spi`** para libfprint (C) con comparador **SIFT + RANSAC** (C++/OpenCV).
  - Registro de 30 toques; exige levantar el dedo entre capturas y que cubra el sensor.
  - Decisión: mejor plantilla ≥ 12, o mejor ≥ 10 y segunda ≥ 6 (ajustable por variables de entorno).
  - Referencia sin dedo con corrección de deriva.
- `make-rpm.sh`: construye el RPM de libfprint de Fedora con el driver, la regla udev y la configuración de `spidev`.
- `61-focaltech-spi.rules`: conecta el sensor a `spidev` automáticamente al arrancar (ya no hace falta `probe.py`).
- `test-driver.sh` y `test_sift.c`: pruebas del driver y del comparador.
- README con la guía de instalación paso a paso.

### Resultados
- Prueba real: dedo registrado 7/10 aceptado al primer toque; otros dedos 0/10.

### Limitaciones conocidas
- Detección de dedo por sondeo (sin interrupción): algo más de consumo mientras fprintd espera el dedo.
- Hay que reconstruir el RPM cuando Fedora actualice libfprint (mientras tanto, `dnf versionlock`).
- Probado solo en el portátil RPU Company RWNC51428-S con Fedora 45.

## [0.1.0-beta.1] - 2026-12-03

Primera versión pública (beta). Captura de huellas desde Linux en espacio de usuario;
todavía **no** está integrada con fprintd/GNOME/sudo.

### Añadido
- `probe.py`: enlaza el sensor `spi-FTE3600:00` a `spidev` (búfer de 64 KB) y verifica el chip id `0x9362`.
- `ft9362.py`: driver nativo en Python, sin código de Windows: inicialización, calibración del DAC
  de imagen, referencia sin dedo, detección de dedo por sondeo y captura de imágenes de 64×80.
- `collect.py`: recogida de un conjunto de capturas para evaluar el reconocimiento.
- `eval/`: evaluación de comparadores. NBIS (libfprint) 0 %; SIFT + RANSAC 100 % (15/15) sin falsos aceptados (0/5).
- `emu.py`: emulador Unicorn del driver oficial de Windows, para investigar el protocolo.
- `notas-re/`: herramientas de desensamblado.
- Documentación del protocolo SPI y del plan de integración con libfprint (`AGENTS.md`).

### Limitaciones conocidas
- Sin integración con libfprint/fprintd todavía.
- La detección de dedo se hace sondeando imágenes (sin interrupción GPIO / modo FDT).
- Tasa de falsos aceptados medida con un conjunto de datos pequeño.
- Probado solo en el portátil RPU Company RWNC51428-S con Fedora 45.
