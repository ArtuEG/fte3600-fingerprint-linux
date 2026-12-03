#!/usr/bin/env python3
"""Convierte dataset/*.raw (12 bits, 64x80) a PGM de 8 bits (crestas oscuras) en varias escalas.
Ejecutar con el venv (usa OpenCV):  venv/bin/python eval/prep.py
"""
import glob, os, sys
import numpy as np
import cv2

W, H = 64, 80
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dataset")


def load(p):
    return np.frombuffer(open(p, "rb").read(), dtype=">u2").astype(np.float32).reshape(H, W)


def enhance(raw, base):
    d = base - raw                       # crestas = mas diferencia
    d = d[1:H - 1, 2:W - 2]              # quitar filas/columnas de blindaje del sensor
    lo, hi = np.percentile(d, 1), np.percentile(d, 99)
    g = np.clip((d - lo) / max(hi - lo, 1) * 255, 0, 255).astype(np.uint8)
    g = 255 - g                          # crestas negras sobre fondo blanco (convencion NBIS)
    return g


def main():
    base = load(os.path.join(ROOT, "base.raw"))
    files = sorted(glob.glob(os.path.join(ROOT, "[AB]_*.raw")))
    if not files:
        sys.exit("no hay capturas en dataset/ (ejecuta collect.py)")
    for scale in (1.0, 1.5, 2.0):
        out = os.path.join(ROOT, f"pgm_s{scale}")
        os.makedirs(out, exist_ok=True)
        for f in files:
            g = enhance(load(f), base)
            if scale != 1.0:
                g = cv2.resize(g, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            cv2.imwrite(os.path.join(out, os.path.basename(f)[:-4] + ".pgm"), g)
    print(f"{len(files)} capturas preparadas en 3 escalas")


if __name__ == "__main__":
    main()
