#!/usr/bin/env python3
"""
Sonda para el lector de huellas FocalTech FTE3600 (SPI).

Protocolo deducido del driver oficial de Windows (ftWbioUmdfDriverV2 2.0.3.102),
familia "fw9369":
  escribir SFR : 09 F6 <reg> <val>
  leer SFR     : 08 F7 <reg> 00 00          -> valor en byte[4]
  leer memoria : 04 FB <0x80|addrH> <addrL> <lenH> <lenL>  + rx (full duplex)
  chip id      : leer memoria 0x1A8B, 1 palabra -> se espera 0x9362
  init SPI     : SFR 0xC6 = 1, esperar 4 ms, releer 0xC6 == 1

Seguridad: solo opera sobre el dispositivo ACPI FTE3600 (controlador spi0).
La flash de la BIOS esta en otro controlador (spi1) y nunca se toca.

Uso (como root):
  python3 probe.py           # solo lecturas
  python3 probe.py --init    # ademas hace la escritura de init (0xC6=1)
  python3 probe.py --unbind  # devuelve el dispositivo a su estado original
"""
import array
import ctypes
import fcntl
import glob
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from version import __version__  # noqa: E402

DEV = "spi-FTE3600:00"
SYS = f"/sys/bus/spi/devices/{DEV}"

SPI_IOC_WR_MODE = 0x40016B01
SPI_IOC_WR_MAX_SPEED_HZ = 0x40046B04
SPI_IOC_MESSAGE_1 = 0x40206B00


class Xfer(ctypes.Structure):
    _fields_ = [
        ("tx_buf", ctypes.c_uint64), ("rx_buf", ctypes.c_uint64),
        ("len", ctypes.c_uint32), ("speed_hz", ctypes.c_uint32),
        ("delay_usecs", ctypes.c_uint16), ("bits_per_word", ctypes.c_uint8),
        ("cs_change", ctypes.c_uint8), ("tx_nbits", ctypes.c_uint8),
        ("rx_nbits", ctypes.c_uint8), ("word_delay_usecs", ctypes.c_uint8),
        ("pad", ctypes.c_uint8),
    ]


def die(msg):
    print("ERROR:", msg)
    sys.exit(1)


def bind_spidev():
    if not os.path.isdir(SYS):
        die(f"no existe {SYS}")
    drv = os.path.join(SYS, "driver")
    # las imagenes del sensor ocupan ~10 KB: spidev necesita un bufer mayor que 4096
    bufp = "/sys/module/spidev/parameters/bufsiz"
    if os.path.exists(bufp) and int(open(bufp).read()) < 65536:
        if os.path.islink(drv):
            with open(os.path.join(drv, "unbind"), "w") as f:
                f.write(DEV)
        subprocess.run(["modprobe", "-r", "spidev"], check=True)
    subprocess.run(["modprobe", "spidev", "bufsiz=65536"], check=True)
    if os.path.islink(drv) and os.path.basename(os.readlink(drv)) != "spidev":
        die(f"el dispositivo ya tiene otro driver: {os.readlink(drv)}")
    if not os.path.islink(drv):
        with open(os.path.join(SYS, "driver_override"), "w") as f:
            f.write("spidev")
        with open("/sys/bus/spi/drivers/spidev/bind", "w") as f:
            f.write(DEV)
        time.sleep(0.3)
    nodes = glob.glob(os.path.join(SYS, "spidev", "spidev*"))
    if len(nodes) != 1:
        die("no aparecio el nodo spidev del sensor")
    node = "/dev/" + os.path.basename(nodes[0])
    # comprobacion cruzada: el nodo debe colgar del dispositivo FTE3600
    real = os.path.realpath(f"/sys/class/spidev/{os.path.basename(node)}/device")
    if os.path.basename(real) != DEV:
        die(f"{node} no pertenece a {DEV} (apunta a {real}); aborto")
    return node


def unbind():
    drv = os.path.join(SYS, "driver")
    if os.path.islink(drv):
        with open(os.path.join(drv, "unbind"), "w") as f:
            f.write(DEV)
    with open(os.path.join(SYS, "driver_override"), "w") as f:
        f.write("\n")
    print("Dispositivo liberado y restaurado.")


class Spi:
    def __init__(self, node, speed, mode):
        self.fd = os.open(node, os.O_RDWR)
        self.speed = speed
        fcntl.ioctl(self.fd, SPI_IOC_WR_MODE, array.array("B", [mode]))
        fcntl.ioctl(self.fd, SPI_IOC_WR_MAX_SPEED_HZ, array.array("I", [speed]))

    def xfer(self, tx):
        n = len(tx)
        txb = (ctypes.c_uint8 * n)(*tx)
        rxb = (ctypes.c_uint8 * n)()
        x = Xfer(tx_buf=ctypes.addressof(txb), rx_buf=ctypes.addressof(rxb),
                 len=n, speed_hz=self.speed, bits_per_word=8)
        fcntl.ioctl(self.fd, SPI_IOC_MESSAGE_1, bytes(x))
        return bytes(rxb)

    def sfr_read(self, reg):
        return self.xfer([0x08, 0xF7, reg, 0, 0])[4]

    def sfr_write(self, reg, val):
        self.xfer([0x09, 0xF6, reg, val])

    def mem_read(self, addr, words=1):
        tx = [0x04, 0xFB, 0x80 | (addr >> 8), addr & 0xFF, words >> 8, words & 0xFF]
        rx = self.xfer(tx + [0] * (2 * words + 4))
        return rx[6:]

    def close(self):
        os.close(self.fd)


def hx(b):
    return " ".join(f"{x:02x}" for x in b)


def probe(node, do_init):
    found = False
    for speed in (1_000_000, 4_000_000):
        for mode in (0, 3):
            s = Spi(node, speed, mode)
            try:
                raw = s.mem_read(0x1A8B)
                cid = (raw[0] << 8) | raw[1]
                c6 = s.sfr_read(0xC6)
                print(f"[{speed//1000:>5} kHz, modo {mode}] chip id=0x{cid:04x}  "
                      f"(raw {hx(raw)})  reg C6=0x{c6:02x}")
                if cid == 0x9362:
                    found = True
            finally:
                s.close()
    if found:
        return True
    if not do_init:
        print("\nSin respuesta valida solo con lecturas. Prueba de nuevo con --init.")
        return False
    print("\nHaciendo init del driver de Windows (SFR 0xC6 = 1)...")
    for mode in (0, 3):
        s = Spi(node, 1_000_000, mode)
        try:
            for _ in range(30):
                s.sfr_write(0xC6, 1)
                time.sleep(0.004)
                if s.sfr_read(0xC6) == 1:
                    break
            raw = s.mem_read(0x1A8B)
            cid = (raw[0] << 8) | raw[1]
            print(f"[modo {mode}] tras init: C6=0x{s.sfr_read(0xC6):02x} "
                  f"chip id=0x{cid:04x} (raw {hx(raw)})")
            if cid == 0x9362:
                return True
        finally:
            s.close()
    return False


def main():
    if "--version" in sys.argv:
        print("probe.py " + __version__)
        return
    print("FTE3600 probe v" + __version__)
    if os.geteuid() != 0:
        die("ejecutalo con sudo")
    if "--unbind" in sys.argv:
        unbind()
        return
    node = bind_spidev()
    print(f"Sensor FTE3600 accesible en {node}\n")
    ok = probe(node, "--init" in sys.argv)
    print("\nRESULTADO:", "EL SENSOR RESPONDE (FT9362 detectado)" if ok
          else "sin identificacion valida todavia")


if __name__ == "__main__":
    main()
