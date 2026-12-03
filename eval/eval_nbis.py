#!/usr/bin/env python3
"""Evalua el emparejador estandar de libfprint (NBIS/bozorth3) usando el driver virtual_image
de libfprint: registra el dedo A con imagenes del dataset y verifica el resto de A y todo B.

Ejecutar con el python del sistema (necesita gi + FPrint):  python3 eval/eval_nbis.py [escala]
"""
import os, socket, struct, sys, tempfile, threading, time, glob

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dataset")
SOCK = os.path.join(tempfile.mkdtemp(prefix="fpvirt"), "img.sock")
os.environ["FP_VIRTUAL_IMAGE"] = SOCK
os.environ["FP_DEVICE_EMULATION"] = "1"

import gi
gi.require_version("FPrint", "2.0")
from gi.repository import FPrint, GLib


def read_pgm(p):
    data = open(p, "rb").read()
    parts = data.split(maxsplit=4)
    assert parts[0] == b"P5"
    w, h = int(parts[1]), int(parts[2])
    return w, h, data[-w * h:]


class Sender:
    def __init__(self):
        self.sock = None

    def connect(self):
        for _ in range(50):
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.connect(SOCK)
                self.sock = s
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("no se pudo conectar al driver virtual")

    def send(self, path, delay=0.3):
        def run():
            time.sleep(delay)
            w, h, px = read_pgm(path)
            self.sock.sendall(struct.pack("<ii", w, h) + px)
        threading.Thread(target=run, daemon=True).start()


def main():
    scale = sys.argv[1] if len(sys.argv) > 1 else "1.5"
    d = os.path.join(ROOT, f"pgm_s{scale}")
    A = sorted(glob.glob(os.path.join(d, "A_*.pgm")))
    B = sorted(glob.glob(os.path.join(d, "B_*.pgm")))
    if len(A) < 8:
        sys.exit("faltan capturas (ejecuta collect.py y prep.py)")

    ctx = FPrint.Context()
    devs = [x for x in ctx.get_devices() if x.get_driver() == "virtual_image"]
    if not devs:
        sys.exit("libfprint no expone el driver virtual_image")
    dev = devs[0]
    dev.open_sync()
    snd = Sender()
    snd.connect()

    stages = dev.get_nr_enroll_stages()
    enroll_imgs = A[:stages]
    queue = list(enroll_imgs)
    print(f"[escala {scale}] registro con {stages} capturas: {[os.path.basename(x) for x in enroll_imgs]}")

    def progress(device, completed, print_, user_data, error):
        if error:
            print("   etapa rechazada:", error.message)
        if queue:
            snd.send(queue.pop(0))

    snd.send(queue.pop(0))
    template = FPrint.Print.new(dev)
    template.set_finger(FPrint.Finger.RIGHT_INDEX)
    try:
        template = dev.enroll_sync(template, None, progress, None)
    except GLib.Error as e:
        sys.exit(f"el registro fallo: {e.message}")

    def verify(path):
        snd.send(path)
        try:
            match, _ = dev.verify_sync(template, None, None, None)
            return bool(match)
        except GLib.Error as e:
            return f"error: {e.message}"

    genuine = A[stages:]
    gres = [verify(p) for p in genuine]
    ires = [verify(p) for p in B]
    for p, r in zip(genuine + B, gres + ires):
        print(f"   {os.path.basename(p)}: {r}")
    ok = sum(1 for r in gres if r is True)
    fa = sum(1 for r in ires if r is True)
    print(f"\nRESULTADO NBIS escala {scale}: reconocido {ok}/{len(gres)} veces "
          f"({100 * ok / len(gres):.0f}%), falsos aceptados {fa}/{len(ires)}")
    dev.close_sync()


if __name__ == "__main__":
    main()
