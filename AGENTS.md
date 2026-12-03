# Driver Linux para el lector de huellas FocalTech FTE3600 (FT9362)

Proyecto para hacer funcionar en Fedora el lector de huellas integrado en el touchpad de un
portátil que **no tiene soporte en libfprint**. Este documento es el punto de entrada para
retomar el trabajo (personas o agentes de IA). Idioma de trabajo con el usuario: **español**.

Última actualización: 2026-12-03

---

## 1. Estado actual (resumen)

| Fase | Estado |
|---|---|
| 1. Identificar el chip | ✅ FT9362, id `0x9362` |
| 2. Inicializar / calibrar | ✅ |
| 3. Capturar imagen | ✅ 64×80, 12 bits |
| 4. Driver propio sin código de Windows | ✅ `ft9362.py` (Python, espacio de usuario) |
| 4b. Evaluación de reconocimiento | ✅ NBIS 0 %, **SIFT+RANSAC 100 %** (15/15, 0/5 falsos) |
| 5. Integración libfprint/fprintd (GNOME, sudo) | ✅ **beta** (v0.2.0): driver `focaltech_spi` en `libfprint-driver/`, RPM instalado y `fprintd-verify` OK |
| 6. Robustez / tasa de falsos aceptados con más datos | ⏳ (prueba real: 7/10 genuinos, 0/10 impostores) |
| Extra: detección de dedo por interrupción (modo FDT) | ⏳ hoy se detecta por sondeo de imágenes |

---

## 2. Hardware

- Portátil: **RPU Company RWNC51428-S**, CPU Intel Tiger Lake, Fedora 45 (kernel 7.3.x).
- Sensor: ACPI `FTE3600` → dispositivo Linux **`spi-FTE3600:00`** en el bus **`spi0`**
  (controlador LPSS `pxa2xx-spi`, PCI `0000:00:1e.3`). Sin driver en el kernel.
- Chip: **FocalTech FT9362**, familia "fw9369" en el driver de Windows. OTP: versión de chip 4 (E), Freq_Data 0.
- SPI: **modo 0**, funciona a 1 y 4 MHz. Transferencias full-duplex con CS mantenido.
- Touchpad: `HTIX5288` por I2C-HID (no relacionado, ya funciona).

### ⚠️ Reglas de seguridad (NO romper)
1. **La flash de la BIOS está en `spi1` (`spi1.0`, `spi-nor`, PCI `00:1f.5`). Nunca tocar `spi1`.**
   Todos los scripts verifican que el nodo `spidev` pertenezca a `spi-FTE3600:00`.
2. No enviar comandos de actualización de firmware ni de escritura en flash al sensor.
   `emu.py` aborta si el log del driver menciona upgrade/download firmware/flash/erase.
3. El usuario ejecuta él mismo todo lo que requiere `sudo` (sudo pide contraseña), con el
   prefijo `!` en Claude Code, y pega o deja la salida en `logs/`.
4. El sistema de permisos automático de Claude Code **bloqueó que el agente ejecutara `emu.py`**
   (ejecuta código de un binario descargado, aunque sea emulado). Si hace falta volver a emularlo,
   pedir al usuario que lo ejecute.

---

## 3. Protocolo SPI (deducido del driver oficial de Windows)

Origen: driver oficial `ftWbioUmdfDriverV2` **2.0.3.102** (07/2025), descargado del
Microsoft Update Catalog (búsqueda `FTE3600`, id de actualización `43f41996-c114-420e-8889-ea95d019e7ce`).
Copia en `driver-win/`. La lógica del chip está en `ftWbioUmdfDriverV2.dll` (driver UMDF, x64, sin ofuscar,
con muchos mensajes de log que nombran las funciones `fw9369_*`).

| Operación | Bytes TX | Respuesta |
|---|---|---|
| Escribir SFR (registro 8 bits) | `09 F6 <reg> <val>` | — |
| Leer SFR | `08 F7 <reg> 00 00` | valor en `rx[4]` |
| Leer memoria/registro 16 bits | `04 FB <aH> <aL> <nH> <nL>` + `2n+4` bytes de relleno | palabras big-endian desde `rx[6]` |
| Escribir memoria | `05 FA <aH> <aL> <nH> <nL> <datos BE...>` | — |
| Leer imagen | `06 F9 9A 05 14 00` + 10240 bytes de relleno | 5120 palabras BE desde `rx[6]` |
| Comando de 2 bytes | `<a> <b> 00` | — |

Las direcciones de 16 bits ya incluyen el bit `0x80` del byte alto (p. ej. registro `0x1A8B` → `9A 8B`).

### Registros y comandos conocidos
- **Chip id**: leer `9A8B` → `0x9362`.
- **Modo SPI** (init): SFR `0xC6 = 1`, esperar 4 ms y comprobar que vale 1 (hasta 30 intentos).
- **Flags de interrupción**: escribir `9A84` (`0xFFFF` borra todo, `0x0020` = imagen leída).
- **Estado** SFR `0x80`: `0x50` reposo, `0x52` modo FDT (detección de dedo), `0x54` modo imagen.
- Comandos: `5A A5` despertar, `A5 5A` fin de despertar, `C0 3F` volver a reposo,
  `C4 3B` entrar a modo imagen, `C2 3D` entrar a modo FDT.
- **DAC de imagen**: `9801 = 0xFC80 | dac` (en este equipo, dac ≈ 57; media sin dedo ≈ 2380).
- **DAC FDT**: mismo registro en modo FDT (dac ≈ 26). Referencias FDT: leer 4 palabras en `80B8`,
  restar 30 y escribirlas en `80B0` (con SFR `9A=5A` antes y `9A=00` después).
- Inicio de escaneo: `9800 |= 1` (de `4FFE` a `4FFF`).

### Secuencia de captura (lo que hace `ft9362.py`, copiada de la traza real)
1. Despertar: `5A A5`; leer SFR `80`; si no es `0x50` → `C0 3F`; `A5 5A`.
2. `img_mode_init`: `9801=FC80|dac`, `9800=4FFE`, `9804=27CA`, velocidad de escaneo "2M"
   (`9806=(r&0xFF)|0x0400`, `980A=0483`, `980B=0208`), `9807=18E1`, `9887=0002`, `9805=0000`,
   `9811=01FE`, `9A83 |= 0x20`, `9A83 |= 0x40`, SFR `8E=F4, 90=00, 91=07, 92=D0, 90=01`.
3. `C4 3B`; leer SFR `80` (`0x54`); `9800 |= 1`.
4. Leer imagen `06 F9 9A 05 14 00` (10246 bytes en una sola transferencia).
5. `9A84 = 0x0020`.

### Formato de imagen
- **64 columnas × 80 filas**, 16 bits big-endian, 12 bits útiles (0–4095).
- Bordes de blindaje: columnas 0–1 y 62–63, filas 0 y 79 (el driver de Windows las descarta).
- El dedo **reduce** la señal: imagen útil = `referencia_sin_dedo − captura`.

Trazas completas con logs del propio driver de Windows: `logs/init-*.log` y `logs/capture-*.log`.

---

## 4. Archivos

> En el repositorio git (`github.com/ArtuEG/fte3600-fingerprint-linux`) **no** se incluyen
> `driver-win/`, `logs/`, `capturas/`, `dataset/` ni `notas-re/*.txt`: son datos biométricos del usuario
> o material propietario de FocalTech. Existen solo en la copia local
> `~/Documentos/driver_huella`. Para regenerarlos: descargar el driver (sección 3) y volver a ejecutar
> `emu.py` / `collect.py`.

| Ruta | Qué es |
|---|---|
| `version.py` | **Versión del proyecto** (único lugar donde se cambia). |
| `CHANGELOG.md` | Historial de cambios por versión. |
| `probe.py` | Enlaza `spi-FTE3600:00` a `spidev` (con `bufsiz=65536`, necesario para imágenes de 10 KB) y lee el chip id. `--init`, `--unbind`. **Ejecutar primero tras cada arranque.** |
| `ft9362.py` | **Driver nativo** en Python: init, calibración del DAC de imagen, referencia, captura, detección de dedo por sondeo. `info`, `capture [N]`. |
| `collect.py` | Recoge dataset: 15 capturas del dedo A + 5 del dedo B → `dataset/`. |
| `raw2png.py` | Convierte volcados `.bin` (con cabecera de 6 bytes) a PNG; `--base` para restar referencia. |
| `emu.py` | Emulador Unicorn que ejecuta funciones del DLL de Windows (`init`, `capture`) redirigiendo SPI al sensor real o a uno falso (`--fake`). Herramienta de investigación. |
| `eval/prep.py` | `dataset/*.raw` → PGM 8 bits en escalas 1.0, 1.5 y 2.0. |
| `eval/eval_nbis.py` | Evalúa NBIS con el driver `virtual_image` de libfprint (python del sistema + `gi`). |
| `eval/eval_sift.py` | Comparador SIFT + RANSAC (afín parcial, escala 0.8–1.25). |
| `eval/eval_loo.py` | Validación dejando una fuera: SIFT vs correlación. |
| `notas-re/` | Herramientas de desensamblado (`xref.py`, `fn.py`, `cg.py` con capstone+pefile), cadenas del DLL y desensamblados parciales. |
| `driver-win/` | Driver oficial de Windows (solo para investigación; no redistribuir). |
| `logs/` | Trazas SPI reales y volcados de imágenes de calibración y captura. |
| `capturas/`, `dataset/` | **Imágenes de huellas del usuario: datos biométricos privados.** No subir a ningún repositorio ni servicio. |
| `libfprint-driver/focaltech_spi.c` | **Driver de libfprint** (C, `FpDevice`): SPI por ioctl, calibración, sondeo de dedo, enroll/verify/identify. |
| `libfprint-driver/focaltech_spi_sift.{h,cpp}` | Comparador SIFT + RANSAC (OpenCV) y serialización de plantillas. |
| `libfprint-driver/apply.sh` | Copia el driver a un árbol de libfprint y parchea los `meson.build` (helper `opencv`). |
| `libfprint-driver/make-rpm.sh` | SRPM de Fedora + parche regenerado → RPM `libfprint-…ft9362.<versión>` en `build/rpmbuild/`. |
| `libfprint-driver/0001-focaltech_spi.patch` | Parche generado por `make-rpm.sh` (no editar a mano). |
| `libfprint-driver/61-focaltech-spi.rules`, `focaltech-spi.conf` | Regla udev (enlaza `FTE3600` a spidev) y `options spidev bufsiz=65536`. |
| `libfprint-driver/test-driver.sh` | Prueba con los ejemplos de libfprint sin instalar (`sudo sh … [enroll|verify|all] N`); logs e imágenes en `build/test/`. |
| `libfprint-driver/test_sift.c` | Prueba del comparador C++ con el dataset. |
| `build/` | Compilaciones, RPMs y pruebas. **Contiene imágenes de huellas: no se sube.** |

### Direcciones útiles en `ftWbioUmdfDriverV2.dll` 2.0.3.102 (RVA, base `0x180000000`)
`fw9369_init_chip 0xFED8`, `fw9369_probe_id 0x10088`, `fw9369_config_spi_mode 0xFD94`,
`fw9369_config_power_mode 0xFBA0`, `fw9369_cfg_init 0x10BEC`, `fw9369_fdt_auto_start 0x11800`,
`fw9369_fdt_mode_init 0x12F20`, `fw9369_img_mode_init 0x168C8`, `fw9369_capture_image 0x15938`,
transporte `User_TL_Transmit_N_Byte 0x26B38` (modo 2 = full-duplex en el mismo búfer, 1 = solo lectura),
logs `0x22BE8`/`0x22B70`, espera ms `0x23010`, niveles de log `0x73178`/`0x73174`,
SFR write `0x18368`, SFR read `0x1830C`, mem read `0x183B0`.

---

## 5. Versiones y releases

- La versión vive **solo** en `version.py` (`__version__`, SemVer, sufijo `-beta.N` mientras sea beta).
  Todos los scripts la importan y aceptan `--version`.
- Para publicar una versión nueva:
  1. cambiar `__version__` en `version.py`,
  2. añadir una entrada en `CHANGELOG.md` y actualizar la línea "Versión actual" del `README.md`,
  3. hacer el commit, crear la etiqueta `v<versión>` y hacer push con `--tags`,
  4. crear la release: `gh release create v<versión> --prerelease ...` (quitar `--prerelease` al salir de beta).
- **Commits y PRs sin ninguna atribución a Claude** (sin `Co-Authored-By`, sin "Generated with Claude Code").

## 6. Cómo reproducir (tras reiniciar)

```bash
cd ~/Documentos/driver_huella
python3 -m venv venv && venv/bin/pip install -r requirements.txt   # solo la primera vez
sudo python3 probe.py                  # enlaza el sensor a spidev y comprueba el id
sudo python3 ft9362.py capture 3       # captura 3 huellas -> capturas/*.png
sudo python3 collect.py                # (opcional) nuevo dataset
venv/bin/python eval/prep.py && venv/bin/python eval/eval_loo.py
python3 eval/eval_nbis.py 1.5          # usa el python del sistema (gi/FPrint)
sudo python3 probe.py --unbind         # devolver el dispositivo a su estado original
```

---

## 7. Resultados de reconocimiento (dataset de 15 A + 5 B)

- **NBIS (libfprint estándar)**: 0 % en las escalas 1.0, 1.5 y 2.0. Muy pocas minucias en 64×80 → **no sirve**.
- **Correlación con rotación**: 87 %, con poco margen frente a impostores (0.86).
- **SIFT + RANSAC** (escala ×2, CLAHE, ratio 0.75, umbral de reproyección 4 px), registro de 14 toques:
  **15/15 aceptados**; dedo propio con puntuaciones de 8 a 46 (mayoría >20); impostores máximo **3**.
  Las capturas no son duplicadas (NCC directo máximo 0.45).
- Limitación: el dataset es pequeño; la tasa de falsos aceptados aún no está medida con rigor.

---

## 8. Fase 5: driver de libfprint (hecho, beta)

Instalado en el portátil del usuario: `libfprint-1.94.100-1.ft9362.0_1_0beta_1.fc45` con
`dnf versionlock`; `authselect` ya tenía `with-fingerprint` (GNOME y sudo). Guía de instalación en el README.

Diseño de `focaltech_spi.c`:
- `FpDevice` (no `FpImageDevice`), tipo udev `SPIDEV`, id `spi_acpi_id = "FTE3600"`. Plantillas propias
  (`FPI_PRINT_RAW`, GVariant `(uu@ay)`: versión 1, nº de plantillas, blob `[u32 n][n×2 f32][n×128 u8]` por plantilla).
- SPI con **un solo ioctl full-duplex** (`SPI_IOC_MESSAGE(1)`, modo 0, 4 MHz). `FpiSpiTransfer` NO sirve:
  hace escritura y lectura en transferencias separadas y no fija velocidad/modo (el chip no responde), y además
  emite `g_propagate_error` críticos. Comprueba `spidev bufsiz >= 10304`.
- La regla udev generada por libfprint espera `acpi:FTE3600:` exacto, pero el modalias real es
  `acpi:FTE3600:FTE3600:` → se instala `61-focaltech-spi.rules` propia.
- Detección de dedo por sondeo (40 ms): presente si media>150 y desviación>120 sobre la referencia.
  Antes de cada captura exige que el sensor esté **libre** (toque nuevo). Espera a cobertura ≥0.85 de bloques 8×8
  (máx. 1 s; acepta la mejor ≥0.70, si no pide reintento). Actualiza la referencia con deriva lenta cuando está vacío.
- Registro: **30 toques** (con 15 el sensor de 3×4 mm no cubre bien la zona habitual del dedo).
- Decisión: acepta si `mejor ≥ 12` **o** (`mejor ≥ 10` y `segunda ≥ 6`). Variables de entorno
  `FP_FOCALTECH_SPI_THRESHOLD`, `…_THRESHOLD2`, `…_THRESHOLD_SOLO`, `FP_FOCALTECH_SPI_DEBUG_DIR`.
- Resultados reales (03/12/2026): genuinos 7/10 (fallos con 0–4 puntos = zona no registrada), impostores 0/10;
  impostor máximo en todas las pruebas: 9. Los primeros "NO MATCH" eran el usuario usando **otro dedo**
  o **otra zona** del dedo, no un fallo del comparador (las puntuaciones del driver coinciden con el Python offline).

Lecciones para depurar: comparar las capturas de `FP_FOCALTECH_SPI_DEBUG_DIR` con el dataset A/B
(qué dedo es) y mirar la orientación de las crestas (centro curvo vs. punta casi recta).

## 9. Siguientes pasos

1. Confirmar tras reiniciar que la regla udev enlaza el sensor sola (sin `probe.py`) y probar GNOME/sudo.
2. Mejorar la tasa de aciertos: **actualizar plantillas** con cada verificación correcta (añadir zonas nuevas),
   o permitir más plantillas.
3. Medir falsos aceptados con más dedos y más intentos antes de recomendarlo sin reservas.
4. Modo FDT con interrupción GPIO (ver las funciones `fw9369_fdt_*` y la traza `logs/init-*.log`),
   para no sondear imágenes (consumo). Falta leer la tabla ACPI DSDT (`sudo cat /sys/firmware/acpi/tables/DSDT`)
   para conocer el GPIO de interrupción y el de reset.
5. Reconstruir el RPM cuando Fedora actualice libfprint (quitar versionlock, `make-rpm.sh`, instalar, volver a bloquear).
