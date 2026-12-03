# Driver de huella FocalTech FTE3600 para Linux

Driver para usar en **Fedora Linux** el lector de huellas integrado en el touchpad del portátil
**RPU Company RWNC51428-S**. Este lector no tiene soporte oficial en Linux (libfprint).

El sensor es un **FocalTech FT9362** conectado por SPI (identificador ACPI `FTE3600`).

Con este proyecto, la huella funciona como en cualquier lector compatible:
**inicio de sesión de GNOME, pantalla de bloqueo, `sudo`** y la configuración de **Usuarios** de GNOME.

> 📘 La documentación técnica completa (protocolo, registros, decisiones y plan) está en
> [`AGENTS.md`](AGENTS.md). Este README es la guía de instalación y uso.

> ⚠️ **Versión beta.** Funciona, pero se ha probado en un solo portátil. Mantén siempre tu contraseña:
> la huella es una comodidad, no la sustituye.

---

## Estado

| Fase | Estado |
|---|---|
| Identificar el chip | ✅ |
| Inicializar, calibrar y capturar (imagen de 64×80 px) | ✅ |
| Driver propio, sin código de Windows | ✅ |
| Reconocimiento (SIFT; el estándar NBIS no sirve) | ✅ |
| **Driver de libfprint: fprintd, GNOME y `sudo`** | ✅ **beta** |
| Detección de dedo por interrupción (sin sondeo) | ⏳ pendiente |

Resultados de la última prueba real (registro de 30 toques, índice derecho):

| | Resultado |
|---|---|
| Dedo registrado | 7 de 10 intentos aceptados al primer toque |
| Otros dedos | 0 de 10 aceptados (en todas las pruebas, la puntuación máxima de otro dedo fue 9; el umbral es 10–12) |

Si el primer toque falla, basta con volver a apoyar el dedo: GNOME y `sudo` permiten varios intentos.

---

## Instalación paso a paso

Probado en **Fedora 45** (libfprint 1.94.100). Todos los comandos se ejecutan en una terminal.

### Paso 1. Comprobar que tienes este sensor

```bash
ls /sys/bus/spi/devices/ | grep FTE3600
```

Debe aparecer `spi-FTE3600:00`. Si no aparece nada, tu portátil tiene otro sensor y este driver no sirve.

### Paso 2. Descargar el proyecto

```bash
git clone https://github.com/ArtuEG/fte3600-fingerprint-linux.git
cd fte3600-fingerprint-linux
```

### Paso 3. Instalar las herramientas de compilación (solo la primera vez)

```bash
sudo dnf install -y git rpm-build rpmdevtools opencv-devel fprintd fprintd-pam
sudo dnf builddep -y libfprint
```

### Paso 4. Construir el paquete

Este script descarga el código fuente de la libfprint de Fedora, le añade el driver y genera un RPM.
**No necesita `sudo`** y tarda unos minutos.

```bash
sh libfprint-driver/make-rpm.sh
```

Al terminar muestra la ruta del paquete, algo como
`build/rpmbuild/RPMS/x86_64/libfprint-1.94.100-1.ft9362.….fc45.x86_64.rpm`.

> Si en la [página de Releases](https://github.com/ArtuEG/fte3600-fingerprint-linux/releases) hay un RPM
> ya compilado para **tu misma versión de Fedora y de libfprint**, puedes descargarlo y saltarte los pasos 3 y 4.

### Paso 5. Instalar el paquete

```bash
sudo dnf install -y build/rpmbuild/RPMS/x86_64/libfprint-[0-9]*.ft9362.*.rpm
```

Sustituye la libfprint de Fedora por la versión con el driver. Además instala:
- una regla udev que conecta el sensor automáticamente al arrancar (`/usr/lib/udev/rules.d/61-focaltech-spi.rules`),
- la configuración de `spidev` con un búfer de 64 KB (`/usr/lib/modprobe.d/focaltech-spi.conf`).

### Paso 6. Proteger el paquete de las actualizaciones

Sin esto, la próxima actualización de Fedora volvería a instalar su libfprint y el lector dejaría de funcionar.

```bash
sudo dnf versionlock add libfprint
```

### Paso 7. Reiniciar

```bash
sudo reboot
```

Al volver, comprueba que el sensor está conectado:

```bash
readlink /sys/bus/spi/devices/spi-FTE3600:00/driver    # debe terminar en .../spidev
cat /sys/module/spidev/parameters/bufsiz               # debe ser 65536
```

### Paso 8. Registrar tu huella

```bash
fprintd-enroll -f right-index-finger
```

(o desde **Configuración → Sistema → Usuarios → Inicio de sesión con huella**).

Son **30 toques**. Así se hace bien:
- Usa el dedo que te salga **natural** en el touchpad, y apóyalo **como lo harás para desbloquear**.
- En cada toque cambia un poco la posición: un milímetro más arriba o más abajo, ligeramente girado.
- **Levanta el dedo del todo** entre toques; el siguiente no cuenta hasta que el sensor queda libre.
- **No uses otro dedo** durante el registro.

> El sensor solo ve unos 3×4 mm del dedo. Si registras una zona (por ejemplo, el centro de la yema)
> y luego apoyas otra (la punta), no te reconocerá. Por eso el registro debe imitar el uso real.

### Paso 9. Probar

```bash
fprintd-verify
```

Debe terminar con `verify-match`.

### Paso 10. Activar la huella en el inicio de sesión y en `sudo`

En Fedora suele venir activado. Compruébalo:

```bash
authselect current
```

Si en la lista **no** aparece `with-fingerprint`, actívalo:

```bash
sudo authselect enable-feature with-fingerprint
sudo authselect apply-changes
```

Pruébalo:

```bash
sudo -k && sudo echo "sudo con huella OK"
```

Para GNOME, bloquea la pantalla con `Super+L` y desbloquea con el dedo. En el **primer** inicio de sesión
tras arrancar, GNOME puede pedirte la contraseña igualmente para abrir el llavero; es normal.

---

## Solución de problemas

| Síntoma | Qué revisar |
|---|---|
| `fprintd-enroll` dice que no hay dispositivos | `readlink /sys/bus/spi/devices/spi-FTE3600:00/driver` debe acabar en `spidev`. Si no, reinicia. Comprueba que el paquete está instalado: `rpm -q libfprint` debe contener `ft9362`. |
| Error del búfer de `spidev` en el registro del sistema | `cat /sys/module/spidev/parameters/bufsiz` debe ser `65536`. Reinicia para que se aplique `/usr/lib/modprobe.d/focaltech-spi.conf`. |
| Me reconoce pocas veces | Borra la huella (`fprintd-delete $USER`) y vuelve a registrarla siguiendo las indicaciones del paso 8. |
| Dejó de funcionar tras actualizar Fedora | `rpm -q libfprint` ya no contiene `ft9362`: repite los pasos 4 a 6. |
| Ver qué hace el driver | `journalctl -u fprintd -b` |

### Ajustes avanzados

El driver lee estas variables de entorno (para fprintd se configuran con
`sudo systemctl edit fprintd`, añadiendo `Environment=...` en la sección `[Service]`):

| Variable | Por defecto | Significado |
|---|---|---|
| `FP_FOCALTECH_SPI_THRESHOLD` | 10 | Puntuación mínima de la mejor plantilla (con la segunda condición). |
| `FP_FOCALTECH_SPI_THRESHOLD2` | 6 | Puntuación mínima de la segunda mejor plantilla. |
| `FP_FOCALTECH_SPI_THRESHOLD_SOLO` | 12 | Puntuación con la que basta una sola plantilla. |
| `FP_FOCALTECH_SPI_DEBUG_DIR` | — | Carpeta donde guardar las imágenes capturadas (solo para depurar: son datos biométricos). |

Subir los umbrales reduce el riesgo de aceptar otro dedo, a cambio de más intentos fallidos.

---

## Desinstalar

```bash
sudo dnf versionlock delete libfprint
sudo dnf distro-sync -y libfprint     # vuelve a la libfprint oficial de Fedora
fprintd-delete $USER                  # borra las huellas guardadas
sudo reboot
```

---

## Para desarrolladores

### Probar el driver sin instalarlo

```bash
# compilar libfprint con el driver en build/ (después de make-rpm.sh, o descomprimiendo el fuente a mano)
tar xzf build/srpm/libfprint-v*.tar.gz -C build
sh libfprint-driver/apply.sh build/libfprint-v1.94.100
cd build/libfprint-v1.94.100
meson setup _build -Ddrivers=focaltech_spi -Ddoc=false -Dgtk-examples=false
ninja -C _build
cd ../..

# registrar y verificar con los ejemplos de libfprint (logs e imágenes en build/test/)
sudo sh libfprint-driver/test-driver.sh all 10
```

### Herramientas en Python (espacio de usuario)

```bash
python3 -m venv venv && venv/bin/pip install -r requirements.txt

sudo python3 probe.py                   # conecta el sensor a spidev y comprueba el chip
sudo python3 ft9362.py capture 3        # captura 3 huellas -> capturas/*.png
sudo python3 collect.py                 # 15 capturas de un dedo + 5 de otro -> dataset/
venv/bin/python eval/prep.py && venv/bin/python eval/eval_loo.py
sudo python3 probe.py --unbind          # deja el sensor como estaba
```

### Archivos principales

| Archivo | Para qué sirve |
|---|---|
| `libfprint-driver/focaltech_spi.c` | **Driver de libfprint**: SPI, calibración, detección de dedo, registro y verificación. |
| `libfprint-driver/focaltech_spi_sift.cpp` | Comparador de huellas SIFT + RANSAC (OpenCV). |
| `libfprint-driver/apply.sh` | Integra el driver en un árbol de código de libfprint. |
| `libfprint-driver/make-rpm.sh` | Construye el RPM de Fedora con el driver. |
| `libfprint-driver/61-focaltech-spi.rules`, `focaltech-spi.conf` | Regla udev y configuración de `spidev`. |
| `libfprint-driver/test-driver.sh`, `test_sift.c` | Pruebas del driver y del comparador. |
| `ft9362.py` | Driver de referencia en Python. |
| `probe.py`, `collect.py`, `raw2png.py`, `eval/` | Herramientas de captura y evaluación. |
| `emu.py`, `notas-re/` | Herramientas de investigación del driver de Windows. |
| `AGENTS.md` | Documentación técnica completa, para retomar el proyecto. |

---

## ⚠️ Seguridad y privacidad

- Todo accede **solo** al sensor (`spi-FTE3600:00`). En otro bus SPI está la memoria de la BIOS,
  que nunca debe tocarse; la regla udev y los scripts solo actúan sobre el dispositivo `FTE3600`.
- Las huellas registradas las guarda fprintd en `/var/lib/fprint/` (solo accesible para root).
- Las carpetas `capturas/`, `dataset/`, `logs/` y `build/` contienen **imágenes de huellas**:
  son datos biométricos privados. **No las compartas ni las subas a internet.** El `.gitignore` las excluye.
- El driver de Windows se usó solo para investigar y **no** forma parte del repositorio.

---

## Cómo se hizo

1. Se descargó el driver oficial de Windows del catálogo de Microsoft Update.
2. Se desensambló para deducir los comandos SPI del chip.
3. Se ejecutó ese driver dentro de un emulador de CPU (Unicorn), enviando sus comandos al sensor real,
   para registrar la secuencia exacta de inicialización y captura.
4. Con esa información se escribió un driver propio en Python que no usa código de Windows.
5. Se comprobó que el método estándar de Linux (NBIS) no funciona con un sensor tan pequeño,
   y que un método basado en SIFT sí reconoce la huella de forma fiable.
6. Se portó todo a un driver en C dentro de libfprint, con el comparador SIFT en C++ (OpenCV),
   empaquetado como RPM para Fedora.

## Versión

Versión actual: **0.2.0-beta.1** (beta). La versión está escrita en un único lugar,
[`version.py`](version.py); los scripts y el RPM la leen de ahí (`python3 ft9362.py --version`).
Historial de cambios en [`CHANGELOG.md`](CHANGELOG.md).

## Licencia

El código de este repositorio se publica bajo la licencia **LGPL-2.1**, la misma que libfprint
(ver [`LICENSE`](LICENSE)). El driver de Windows de FocalTech **no** forma parte del repositorio;
para usar las herramientas de investigación (`emu.py`), descárgalo del catálogo de Microsoft Update
(búsqueda `FTE3600`) y extráelo en `driver-win/`.
