#!/usr/bin/env python3
"""Convierte volcados de imagen del FT9362 (06 F9 ..., 6 bytes de cabecera, 64x80, 16 bits BE)
a PNG en escala de grises, con contraste normalizado y ampliado x4.

Uso: raw2png.py archivo.bin [mas.bin ...]   [--base referencia.bin]
"""
import os, struct, sys, zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from version import __version__  # noqa: E402

W, H, SCALE = 64, 80, 4


def load(path):
    p = open(path, "rb").read()[6:6 + W * H * 2]
    return list(struct.unpack(">%dH" % (W * H), p))


def write_png(path, pix, w, h):
    raw = b"".join(b"\0" + bytes(pix[y * w:(y + 1) * w]) for y in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b"")
    open(path, "wb").write(png)


def normalize(v):
    s = sorted(v)
    lo, hi = s[len(s) // 100], s[-len(s) // 100 - 1]  # percentiles 1-99
    rng = max(hi - lo, 1)
    return [max(0, min(255, (x - lo) * 255 // rng)) for x in v]


def upscale(pix):
    out = []
    for y in range(H):
        row = []
        for x in range(W):
            row += [pix[y * W + x]] * SCALE
        out += row * SCALE
    return out


def main():
    if "--version" in sys.argv:
        print("raw2png.py " + __version__)
        return
    args = sys.argv[1:]
    base = None
    if "--base" in args:
        i = args.index("--base")
        base = load(args[i + 1])
        del args[i:i + 2]
    for f in args:
        v = load(f)
        if base:
            v = [b - x for x, b in zip(v, base)]  # crestas = menos senal
        out = f.rsplit(".", 1)[0] + (".diff" if base else "") + ".png"
        write_png(out, upscale(normalize(v)), W * SCALE, H * SCALE)
        print(out)


if __name__ == "__main__":
    main()
