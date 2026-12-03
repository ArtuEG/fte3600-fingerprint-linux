# Driver de huella FocalTech FTE3600 para Linux

Proyecto para hacer funcionar en **Fedora Linux** el lector de huellas integrado en el touchpad
del portátil **RPU Company RWNC51428-S**. Este lector no tiene soporte oficial en Linux (libfprint).

El sensor es un **FocalTech FT9362** conectado por SPI (identificador ACPI `FTE3600`).

> 📘 La documentación técnica completa (protocolo, registros, decisiones y plan) está en
> [`AGENTS.md`](AGENTS.md). Este README es la guía rápida.

---

## Estado

| Fase | Estado |
|---|---|
| Identificar el chip | ✅ |
| Inicializar y calibrar | ✅ |
| Capturar la imagen de la huella (64×80 px) | ✅ |
| Driver propio, sin código de Windows | ✅ `ft9362.py` |
| Prueba de reconocimiento | ✅ 100 % con SIFT (el estándar NBIS no sirve) |
| Integración con el sistema (GNOME, `sudo`) | ⏳ pendiente |

Hoy ya se pueden **capturar huellas** desde Linux. Lo que falta es conectarlo con `fprintd`
para usarlo en el inicio de sesión y con `sudo`.

---

## Requisitos

- Fedora con Python 3.
- Permisos de administrador (`sudo`) para acceder al sensor.
- Para la evaluación y las herramientas de investigación, un entorno de Python:

```bash
python3 -m venv venv
venv/bin/pip install -r requirements.txt
```

---

## Uso rápido

```bash
cd ~/Documentos/driver_huella

# 1. Conectar el sensor (hay que hacerlo después de cada reinicio)
sudo python3 probe.py

# 2. Capturar 3 huellas -> se guardan como PNG en capturas/
sudo python3 ft9362.py capture 3

# 3. Dejar el sensor como estaba (opcional)
sudo python3 probe.py --unbind
```

Durante la captura:
- **No toques el sensor** mientras calibra (los primeros segundos).
- Cuando diga **"Apoya el dedo"**, pon el dedo. Cuando diga **"Retira el dedo"**, quítalo.

### Evaluar el reconocimiento

```bash
sudo python3 collect.py                 # 15 capturas de un dedo + 5 de otro -> dataset/
venv/bin/python eval/prep.py            # prepara las imágenes
venv/bin/python eval/eval_loo.py        # compara los métodos SIFT y correlación
python3 eval/eval_nbis.py 1.5           # prueba el método estándar de libfprint (NBIS)
```

---

## Archivos principales

| Archivo | Para qué sirve |
|---|---|
| `probe.py` | Conecta el sensor y comprueba que responde. |
| `ft9362.py` | **El driver**: inicializa, calibra y captura huellas. |
| `collect.py` | Recoge capturas para las pruebas de reconocimiento. |
| `eval/` | Scripts que miden qué tan bien reconoce la huella. |
| `raw2png.py` | Convierte capturas en bruto a imágenes PNG. |
| `emu.py` | Herramienta de investigación: ejecuta el driver de Windows en un emulador. |
| `notas-re/` | Notas y herramientas del análisis del driver de Windows. |
| `AGENTS.md` | Documentación técnica completa, para retomar el proyecto. |

---

## ⚠️ Seguridad y privacidad

- Los scripts **solo** acceden al sensor (`spi-FTE3600:00`). En otro bus SPI está la memoria de la BIOS,
  que nunca debe tocarse; los scripts lo comprueban antes de hacer nada.
- Las carpetas `capturas/`, `dataset/` y `logs/` contienen **imágenes de tus huellas**:
  son datos biométricos privados. **No las compartas ni las subas a internet.** El `.gitignore` las excluye.
- `driver-win/` contiene el driver oficial de Windows, descargado del catálogo de Microsoft Update.
  Se usó solo para investigar y no debe redistribuirse.

---

## Cómo se hizo

1. Se descargó el driver oficial de Windows del catálogo de Microsoft Update.
2. Se desensambló para deducir los comandos SPI del chip.
3. Se ejecutó ese driver dentro de un emulador de CPU (Unicorn), enviando sus comandos al sensor real,
   para registrar la secuencia exacta de inicialización y captura.
4. Con esa información se escribió un driver propio en Python que no usa código de Windows.
5. Se comprobó que el método estándar de Linux (NBIS) no funciona con un sensor tan pequeño,
   y que un método basado en SIFT sí reconoce la huella de forma fiable.

## Versión

Versión actual: **0.1.0-beta.1** (beta). La versión está escrita en un único lugar,
[`version.py`](version.py); todos los scripts la leen de ahí (`python3 ft9362.py --version`).
Historial de cambios en [`CHANGELOG.md`](CHANGELOG.md).

## Licencia

El código de este repositorio se publica bajo la licencia **LGPL-2.1**, la misma que libfprint
(ver [`LICENSE`](LICENSE)). El driver de Windows de FocalTech **no** forma parte del repositorio;
para usar las herramientas de investigación (`emu.py`), descárgalo del catálogo de Microsoft Update
(búsqueda `FTE3600`) y extráelo en `driver-win/`.

## Próximo paso

Escribir el driver en C dentro de **libfprint**, junto con un comparador SIFT, para que la huella
funcione en el inicio de sesión de GNOME y con `sudo`. Ver la sección 8 de [`AGENTS.md`](AGENTS.md).
