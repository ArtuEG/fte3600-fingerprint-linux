#!/usr/bin/env python3
"""
Recoge un conjunto de capturas para evaluar el reconocimiento.

  sudo python3 collect.py           # 15 del dedo A (indice derecho) + 5 del dedo B (otro dedo)

Guarda en dataset/: A_01.raw ... A_15.raw, B_01.raw ... B_05.raw, base.raw (referencia sin dedo),
mas sus PNG para revisarlos.
"""
import os, struct, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from version import __version__  # noqa: E402
from ft9362 import FT9362, Spi, W, H, IMG_WORDS, to_8bit, write_png, chown_back

PLAN = [
    ("A", 15, "tu INDICE DERECHO (el dedo que usaras para desbloquear)"),
    ("B", 5, "OTRO dedo distinto (por ejemplo el pulgar o el indice izquierdo)"),
]


def save(path, img):
    open(path, "wb").write(struct.pack(">%dH" % IMG_WORDS, *img))
    chown_back(path)


def main():
    if "--version" in sys.argv:
        print("collect.py " + __version__)
        return
    print("Recolector de dataset v" + __version__)
    if os.geteuid() != 0:
        sys.exit("ejecutalo con sudo")
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dataset")
    os.makedirs(out, exist_ok=True); chown_back(out)
    chip = FT9362(Spi())
    chip.init()
    print("Calibrando (no toques el sensor)...")
    print(f"DAC {chip.calibrate(verbose=False)}")
    save(os.path.join(out, "base.raw"), chip.base)
    for label, n, desc in PLAN:
        print(f"\n===== Ahora usa {desc}: {n} capturas =====")
        print("Entre captura y captura, levanta el dedo y vuelve a apoyarlo")
        print("moviendolo un poco (mas arriba, abajo, girado) como harias al desbloquear.")
        input("Pulsa Enter cuando estes listo...")
        i = 1
        while i <= n:
            print(f"  [{label} {i}/{n}] apoya el dedo...", end="", flush=True)
            if chip.wait_finger(present=True, timeout=30) is None:
                print(" (tiempo agotado, otra vez)"); continue
            time.sleep(0.15)
            img = chip.scan(chip.img_dac)
            m, sd = chip.finger_score(img)
            p = os.path.join(out, f"{label}_{i:02d}")
            save(p + ".raw", img)
            write_png(p + ".png", to_8bit(chip.diff(img)), W, H); chown_back(p + ".png")
            print(f" ok (contraste {sd:.0f}). Retiralo.")
            chip.wait_finger(present=False, timeout=15)
            i += 1
    chip.sleep_mode()
    print(f"\nListo. {sum(n for _, n, _ in PLAN)} capturas en {out}")


if __name__ == "__main__":
    main()
