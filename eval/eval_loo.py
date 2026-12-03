#!/usr/bin/env python3
"""Validacion 'dejando una fuera': cada captura de A se verifica contra las demas de A (registro);
las de B se verifican contra todas las de A. Compara SIFT+RANSAC y correlacion con rotacion.

  venv/bin/python eval/eval_loo.py
"""
import glob, os
import numpy as np
import cv2
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("es", os.path.join(HERE, "eval_sift.py"))
es = importlib.util.module_from_spec(spec); spec.loader.exec_module(es)
D = os.path.join(HERE, "..", "dataset", "pgm_s2.0")


def load(p):
    g = cv2.imread(p, cv2.IMREAD_GRAYSCALE).astype(np.float32)
    g = (g - g.mean()) / (g.std() + 1e-6)
    return g


def corr_score(a, b):
    """Max NCC sobre rotaciones de b (-30..30 grados) y traslaciones con solape >= ~45%."""
    h, w = a.shape
    pad = int(0.55 * min(h, w))   # desplazamiento maximo permitido
    A = cv2.copyMakeBorder(a, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0)
    best = 0.0
    for ang in range(-30, 31, 6):
        M = cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0)
        rb = cv2.warpAffine(b, M, (w, h), flags=cv2.INTER_LINEAR, borderValue=0)
        core = rb[h // 4: 3 * h // 4, w // 4: 3 * w // 4]   # parte central de la muestra
        r = cv2.matchTemplate(A, core, cv2.TM_CCOEFF_NORMED)
        best = max(best, float(r.max()))
    return best


def main():
    A = sorted(glob.glob(os.path.join(D, "A_*.pgm")))
    B = sorted(glob.glob(os.path.join(D, "B_*.pgm")))
    F = {p: es.feats(p) for p in A + B}
    I = {p: load(p) for p in A + B}
    res = {}
    for name, fn in (("SIFT", lambda x, y: es.score(F[x], F[y])),
                     ("CORR", lambda x, y: corr_score(I[y], I[x]))):
        g = [max(fn(p, e) for e in A if e != p) for p in A]
        i = [max(fn(p, e) for e in A) for p in B]
        res[name] = (g, i)
        fmt = (lambda v: f"{v:.2f}") if name == "CORR" else str
        print(f"\n{name}")
        print("  mismo dedo:", " ".join(fmt(x) for x in g))
        print("  otro dedo :", " ".join(fmt(x) for x in i))
        thr = max(i)
        ok = sum(1 for x in g if x > thr)
        print(f"  -> con umbral justo por encima del mejor impostor ({fmt(thr)}): "
              f"reconocido {ok}/{len(g)} ({100 * ok / len(g):.0f}%)")


if __name__ == "__main__":
    main()
