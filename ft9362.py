#!/usr/bin/env python3
"""
Driver nativo (prototipo) para el lector de huellas FocalTech FT9362 (ACPI FTE3600, SPI).
No usa codigo de Windows: reproduce la secuencia de registros observada en el driver oficial.

Uso (como root, con el sensor enlazado a spidev via probe.py):
  sudo python3 ft9362.py info
  sudo python3 ft9362.py capture [N]     # espera el dedo y guarda N capturas (PNG + raw)
"""
import array, ctypes, fcntl, glob, os, struct, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from version import __version__  # noqa: E402

W, H = 64, 80
IMG_WORDS = W * H
CHIP_ID = 0x9362


# ------------------------------------------------------------------ transporte
class Spi:
    def __init__(self, speed=4_000_000, trace=False):
        nodes = glob.glob("/sys/bus/spi/devices/spi-FTE3600:00/spidev/spidev*")
        if len(nodes) != 1:
            sys.exit("el sensor no esta enlazado a spidev: ejecuta antes 'sudo python3 probe.py'")
        self.fd = os.open("/dev/" + os.path.basename(nodes[0]), os.O_RDWR)
        self.speed = speed
        self.trace = trace
        fcntl.ioctl(self.fd, 0x40016B01, array.array("B", [0]))          # modo SPI 0
        fcntl.ioctl(self.fd, 0x40046B04, array.array("I", [speed]))

    def xfer(self, tx):
        n = len(tx)
        txb = (ctypes.c_uint8 * n).from_buffer_copy(bytes(tx))
        rxb = (ctypes.c_uint8 * n)()
        hdr = struct.pack("<QQIIHBBBBBB", ctypes.addressof(txb), ctypes.addressof(rxb),
                          n, self.speed, 0, 8, 0, 0, 0, 0, 0)
        fcntl.ioctl(self.fd, 0x40206B00, hdr)
        rx = bytes(rxb)
        if self.trace:
            print("  TX", bytes(tx[:12]).hex(" "), "| RX", rx[:12].hex(" "))
        return rx


# ------------------------------------------------------------------ chip
class FT9362:
    def __init__(self, spi):
        self.s = spi
        self.img_dac = None
        self.base = None

    # primitivas del protocolo
    def cmd(self, a, b):
        self.s.xfer([a, b, 0])

    def sfr_w(self, reg, val):
        self.s.xfer([0x09, 0xF6, reg, val])

    def sfr_r(self, reg):
        return self.s.xfer([0x08, 0xF7, reg, 0, 0])[4]

    def mem_r(self, addr, words=1):
        tx = [0x04, 0xFB, addr >> 8, addr & 0xFF, words >> 8, words & 0xFF]
        rx = self.s.xfer(tx + [0] * (2 * words + 4))
        return list(struct.unpack(">%dH" % words, rx[6:6 + 2 * words]))

    def mem_w(self, addr, *vals):
        tx = [0x05, 0xFA, addr >> 8, addr & 0xFF, len(vals) >> 8, len(vals) & 0xFF]
        for v in vals:
            tx += [v >> 8, v & 0xFF]
        self.s.xfer(tx)

    def r16(self, addr):
        return self.mem_r(addr)[0]

    def rmw_or(self, addr, bits):
        self.mem_w(addr, self.r16(addr) | bits)

    # pasos de alto nivel (secuencias del driver fw9369)
    def config_spi_mode(self):
        for _ in range(30):
            self.sfr_w(0xC6, 1)
            time.sleep(0.004)
            if self.sfr_r(0xC6) == 1:
                return
        raise RuntimeError("el chip no acepta el modo SPI")

    def chip_id(self):
        return self.r16(0x9A8B)

    def clear_int(self, mask=0xFFFF):
        self.mem_w(0x9A84, mask)

    def wakeup(self):
        self.cmd(0x5A, 0xA5)
        st = self.sfr_r(0x80)
        if st != 0x50:          # no esta en reposo: volver a idle
            self.cmd(0xC0, 0x3F)
        self.cmd(0xA5, 0x5A)
        return st

    def img_mode_init(self, dac):
        self.wakeup()
        self.mem_w(0x9801, 0xFC80 | dac)
        self.mem_w(0x9800, 0x4FFE)
        self.mem_w(0x9804, 0x27CA)
        # Set_Scan_Rate_2M
        self.mem_w(0x9806, (self.r16(0x9806) & 0x00FF) | 0x0400)
        self.r16(0x980A); self.mem_w(0x980A, 0x0483)
        self.r16(0x980B); self.mem_w(0x980B, 0x0208)
        self.mem_w(0x9807, 0x18E1)
        self.mem_w(0x9887, 0x0002)
        self.r16(0x9805); self.mem_w(0x9805, 0x0000)
        self.r16(0x9811); self.mem_w(0x9811, 0x01FE)
        self.rmw_or(0x9A83, 0x0020)
        self.rmw_or(0x9A83, 0x0040)
        # "power on or ESD revert initial"
        self.sfr_w(0x8E, 0xF4)
        self.sfr_w(0x90, 0x00)
        self.sfr_w(0x91, 0x07)
        self.sfr_w(0x92, 0xD0)
        self.sfr_w(0x90, 0x01)

    def scan(self, dac):
        """Una captura completa. Devuelve 5120 valores de 12 bits."""
        self.img_mode_init(dac)
        self.cmd(0xC4, 0x3B)                       # entrar a modo imagen
        self.sfr_r(0x80)
        self.mem_w(0x9800, self.r16(0x9800) | 1)   # iniciar escaneo
        rx = self.s.xfer([0x06, 0xF9, 0x9A, 0x05, IMG_WORDS >> 8, IMG_WORDS & 0xFF] + [0] * (IMG_WORDS * 2))
        self.clear_int(0x0020)                     # img_scan_end
        return list(struct.unpack(">%dH" % IMG_WORDS, rx[6:]))

    def sleep_mode(self):
        self.wakeup()
        self.cmd(0xC0, 0x3F)

    # inicializacion + calibracion
    def init(self):
        self.config_spi_mode()
        self.config_spi_mode()
        cid = self.chip_id()
        if cid != CHIP_ID:
            raise RuntimeError(f"chip id inesperado 0x{cid:04x}")
        self.clear_int()
        self.wakeup()
        return cid

    @staticmethod
    def center_mean(img):
        vals = [img[y * W + x] for y in range(10, H - 10) for x in range(8, W - 8)]
        return sum(vals) / len(vals)

    def calibrate(self, target=2350, verbose=True):
        """Busca el DAC de imagen que deja el sensor vacio cerca de 'target' (el driver de
        Windows convergio a DAC 57 con media ~2380 en este equipo) y guarda la referencia."""
        dac, lo, hi = 57, 20, 120
        seen = {}
        for _ in range(12):
            img = self.scan(dac)
            m = self.center_mean(img)
            seen[dac] = (m, img)
            if verbose:
                print(f"  calibracion: DAC {dac:3d} -> media {m:7.1f}")
            if abs(m - target) < 250:
                break
            nxt = dac + 1 if m < target else dac - 1
            if nxt in seen or not lo <= nxt <= hi:
                break
            dac = nxt
        dac = min(seen, key=lambda d: abs(seen[d][0] - target))
        self.img_dac = dac
        # referencia: promedio de 4 capturas sin dedo
        imgs = [self.scan(dac) for _ in range(4)]
        self.base = [sum(px) // 4 for px in zip(*imgs)]
        return dac

    def diff(self, img):
        return [b - r for r, b in zip(img, self.base)]   # el dedo reduce la senal

    def finger_score(self, img):
        d = self.diff(img)
        vals = [d[y * W + x] for y in range(2, H - 2) for x in range(3, W - 3)]
        m = sum(vals) / len(vals)
        var = sum((v - m) ** 2 for v in vals) / len(vals)
        return m, var ** 0.5

    def wait_finger(self, timeout=15, present=True):
        t0 = time.time()
        k = 0
        while time.time() - t0 < timeout:
            img = self.scan(self.img_dac)
            m, sd = self.finger_score(img)
            k += 1
            if k % 10 == 0:
                print(f"    (senal media {m:6.0f}, contraste {sd:5.0f})")
            on = m > 150 and sd > 120
            if on == present:
                return img
            time.sleep(0.05)
        return None


# ------------------------------------------------------------------ imagen
def to_8bit(d):
    """Normaliza la diferencia a 0-255; crestas en negro."""
    s = sorted(d)
    lo, hi = s[len(s) // 100], s[-len(s) // 100 - 1]
    rng = max(hi - lo, 1)
    return [255 - max(0, min(255, (x - lo) * 255 // rng)) for x in d]


def write_png(path, pix, w, h, scale=4):
    import zlib
    rows = []
    for y in range(h):
        row = bytearray()
        for x in range(w):
            row += bytes([pix[y * w + x]]) * scale
        rows += [b"\0" + bytes(row)] * scale
    def chunk(t, dd):
        return struct.pack(">I", len(dd)) + t + dd + struct.pack(">I", zlib.crc32(t + dd) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w * scale, h * scale, 8, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")
    open(path, "wb").write(png)


def chown_back(path):
    if os.environ.get("SUDO_UID"):
        os.chown(path, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))


def main():
    if "--version" in sys.argv:
        print("ft9362.py " + __version__)
        return
    print("Driver FT9362 v" + __version__)
    if os.geteuid() != 0:
        sys.exit("ejecutalo con sudo")
    what = sys.argv[1] if len(sys.argv) > 1 else "info"
    chip = FT9362(Spi(trace="--trace" in sys.argv))
    cid = chip.init()
    print(f"Chip FT9362 OK (id 0x{cid:04x})")
    if what == "info":
        print(f"estado reg 0x80 = 0x{chip.sfr_r(0x80):02x}")
        return
    if what == "capture":
        n = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 3
        print("Calibrando (no toques el sensor)...")
        dac = chip.calibrate()
        print(f"DAC de imagen elegido: {dac}")
        out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "capturas")
        os.makedirs(out, exist_ok=True); chown_back(out)
        stamp = time.strftime("%H%M%S")
        for i in range(1, n + 1):
            print(f"\n[{i}/{n}] Apoya el dedo...")
            img = chip.wait_finger(present=True)
            if img is None:
                print("  no se detecto dedo (tiempo agotado)"); break
            time.sleep(0.15)
            img = chip.scan(chip.img_dac)            # captura con el dedo ya asentado
            m, sd = chip.finger_score(img)
            p = os.path.join(out, f"{stamp}_{i}")
            open(p + ".raw", "wb").write(struct.pack(">%dH" % IMG_WORDS, *img)); chown_back(p + ".raw")
            write_png(p + ".png", to_8bit(chip.diff(img)), W, H); chown_back(p + ".png")
            print(f"  capturada (senal media {m:.0f}, contraste {sd:.0f}) -> {p}.png")
            print("  Retira el dedo...")
            chip.wait_finger(present=False, timeout=10)
        chip.sleep_mode()
        return
    sys.exit(f"orden desconocida: {what}")


if __name__ == "__main__":
    main()
