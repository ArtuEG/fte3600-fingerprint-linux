#!/usr/bin/env python3
"""Evalua un emparejador basado en puntos SIFT + RANSAC (estilo SIGFM, pensado para sensores pequenos).
Registro = varias capturas del dedo A. Puntuacion = max. inliers geometricos contra cualquier plantilla.

  venv/bin/python eval/eval_sift.py [n_registro]
"""
import glob, os, sys
import numpy as np
import cv2

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dataset", "pgm_s2.0")
sift = cv2.SIFT_create(contrastThreshold=0.01, edgeThreshold=20)
bf = cv2.BFMatcher(cv2.NORM_L2)


def feats(p):
    g = cv2.imread(p, cv2.IMREAD_GRAYSCALE)
    g = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4)).apply(g)
    return sift.detectAndCompute(g, None)


def score(fa, fb):
    ka, da = fa
    kb, db = fb
    if da is None or db is None or len(ka) < 3 or len(kb) < 3:
        return 0
    good = []
    for m in bf.knnMatch(da, db, k=2):
        if len(m) == 2 and m[0].distance < 0.75 * m[1].distance:
            good.append(m[0])
    if len(good) < 3:
        return 0
    src = np.float32([ka[m.queryIdx].pt for m in good])
    dst = np.float32([kb[m.trainIdx].pt for m in good])
    M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=4.0)
    if M is None:
        return 0
    s = np.hypot(M[0, 0], M[1, 0])           # escala de la transformacion: debe ser ~1
    if not 0.8 < s < 1.25:
        return 0
    return int(inl.sum())


def main():
    n_enroll = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    A = sorted(glob.glob(os.path.join(ROOT, "A_*.pgm")))
    B = sorted(glob.glob(os.path.join(ROOT, "B_*.pgm")))
    if len(A) <= n_enroll:
        sys.exit("faltan capturas")
    F = {p: feats(p) for p in A + B}
    print("puntos SIFT por imagen:", int(np.mean([len(F[p][0]) for p in A + B])))
    enroll, genuine = A[:n_enroll], A[n_enroll:]
    best = lambda p: max(score(F[p], F[e]) for e in enroll)
    g = [best(p) for p in genuine]
    i = [best(p) for p in B]
    print(f"registro con {n_enroll} capturas")
    print("  puntuaciones mismo dedo  :", g)
    print("  puntuaciones otro dedo   :", i)
    # punto de operacion: umbral minimo que no acepta ningun impostor (+ margen)
    thr = max(i) + 2 if i else 8
    ok = sum(1 for x in g if x >= thr)
    print(f"\nRESULTADO SIFT: con umbral {thr} -> reconocido {ok}/{len(g)} ({100 * ok / len(g):.0f}%), "
          f"falsos aceptados 0/{len(i)}")


if __name__ == "__main__":
    main()
