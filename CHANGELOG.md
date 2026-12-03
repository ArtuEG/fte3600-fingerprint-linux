# Cambios

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y
[Versionado Semántico](https://semver.org/lang/es/). La versión vigente está en `version.py`.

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
