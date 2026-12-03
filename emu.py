#!/usr/bin/env python3
"""
Ejecuta funciones del driver oficial de Windows de FocalTech (ftWbioUmdfDriverV2.dll)
dentro de un emulador x86-64 (Unicorn), redirigiendo su transporte SPI
(User_TL_Transmit_N_Byte) al sensor real via /dev/spidev, o a un sensor falso (--fake).

Registra todo el trafico SPI en un log, junto con los mensajes de depuracion del driver.

Uso:
  sudo venv/bin/python emu.py DLL init            # fw9369_init_chip
  venv/bin/python emu.py DLL init --fake          # prueba sin hardware
"""
import os, sys, time, struct, re, json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from version import __version__  # noqa: E402
import pefile
from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE, UC_HOOK_MEM_UNMAPPED, UcError
from unicorn.x86_const import *

# ---- direcciones (RVA) en ftWbioUmdfDriverV2.dll 2.0.3.102 ----
RVA = dict(
    log_a=0x22BE8,            # fw9369 logger: (lvl, tag, fmt, line, ...)
    log_b=0x22B70,            # driver logger: (lvl, fmt, ...)
    transport=0x26B38,        # User_TL_Transmit_N_Byte(mode, buf, len) -> 0 ok
    delay_ms=0x23010,         # espera activa en ms
    loglvl1=0x73178, loglvl2=0x73174,
    sep_rw_flag=0x1A44A0,
    init_chip=0xFED8,
    probe_id=0x10088,
    capture_image=0x15938,
)
EXPECTED_SHA1 = "4f80a6cb0c9e453d4619667af7c92eadeb165e0f"  # del .cab (referencia)

STACK = 0x7FF000000000
STACK_SZ = 0x100000
HEAP = 0x7FE000000000
HEAP_SZ = 0x4000000
STUBS = 0x7FD000000000
TEB = 0x7FC000000000
SENTINEL = STUBS + 0xFFF0

FORBIDDEN_LOG = re.compile(r"upgrade|download.*firmware|update fw|write.*flash|erase", re.I)


class Spidev:
    def __init__(self, node, speed=1_000_000):
        import fcntl, array, ctypes
        self.fcntl, self.ctypes = fcntl, ctypes
        self.fd = os.open(node, os.O_RDWR)
        self.speed = speed
        fcntl.ioctl(self.fd, 0x40016B01, array.array("B", [0]))
        fcntl.ioctl(self.fd, 0x40046B04, array.array("I", [speed]))

    def xfer(self, tx):
        c = self.ctypes
        n = len(tx)
        txb = (c.c_uint8 * n).from_buffer_copy(bytes(tx))
        rxb = (c.c_uint8 * n)()
        hdr = struct.pack("<QQIIHBBBBBB", c.addressof(txb), c.addressof(rxb), n, self.speed, 0, 8, 0, 0, 0, 0, 0)
        self.fcntl.ioctl(self.fd, 0x40206B00, hdr)
        return bytes(rxb)


class FakeSensor:
    """Sensor simulado minimo: SFR y lectura del chip id."""
    def __init__(self):
        self.sfr = {}

    def xfer(self, tx):
        rx = bytearray(len(tx))
        if tx[:2] == b"\x09\xf6" and len(tx) >= 4:
            self.sfr[tx[2]] = tx[3]
        elif tx[:2] == b"\x08\xf7" and len(tx) >= 5:
            rx[4] = self.sfr.get(tx[2], 0)
        elif tx[:2] == b"\x04\xfb" and len(tx) >= 8:
            addr = ((tx[2] & 0x7F) << 8) | tx[3]
            if addr == 0x1A8B:
                rx[6:8] = b"\x93\x62"
        return bytes(rx)


def cfmt(fmt, args_iter, mem_str):
    out = []
    i = 0
    for m in re.finditer(r"%(%|[-+ #0]*\d*(?:\.\d+)?(?:ll|l|h|hh|I64|z)?[diuxXcspSn!]|![A-Z]+!)", fmt):
        out.append(fmt[i:m.start()])
        i = m.end()
        spec = m.group(1)
        if spec == "%":
            out.append("%"); continue
        v = next(args_iter, 0)
        conv = spec[-1]
        if spec.startswith("!"):
            out.append(f"0x{v & 0xffffffff:x}"); continue
        flags = re.match(r"[-+ #0]*\d*", spec).group(0)
        if conv in "s":
            out.append(mem_str(v))
        elif conv == "S":
            out.append(mem_str(v, wide=True))
        elif conv == "p":
            out.append(f"0x{v:x}")
        elif conv == "c":
            out.append(chr(v & 0xFF))
        elif conv in "xX":
            out.append(("%" + flags + conv) % (v & (0xffffffffffffffff if 'll' in spec or 'I64' in spec else 0xffffffff)))
        else:
            v &= 0xffffffff
            if conv in "di" and v & 0x80000000:
                v -= 1 << 32
            out.append(("%" + flags + "d") % v)
    out.append(fmt[i:])
    return "".join(out)


class Emu:
    def __init__(self, dll, dev, log):
        self.pe = pe = pefile.PE(dll)
        self.base = pe.OPTIONAL_HEADER.ImageBase
        self.dev = dev
        self.log = log
        self.spi_count = 0
        self.dumpdir = None
        self.uc = uc = Uc(UC_ARCH_X86, UC_MODE_64)
        size = (pe.OPTIONAL_HEADER.SizeOfImage + 0xFFF) & ~0xFFF
        uc.mem_map(self.base, size)
        uc.mem_write(self.base, bytes(pe.get_memory_mapped_image()))
        for addr, sz in ((STACK, STACK_SZ), (HEAP, HEAP_SZ), (STUBS, 0x10000), (TEB, 0x10000)):
            uc.mem_map(addr, sz)
        uc.reg_write(UC_X86_REG_GS_BASE, TEB)
        uc.mem_write(TEB + 0x30, struct.pack("<Q", TEB))
        self.heap_ptr = HEAP
        # habilitar todos los logs del driver
        for k in ("loglvl1", "loglvl2"):
            uc.mem_write(self.base + RVA[k], struct.pack("<i", 0))
        # transferencias full-duplex combinadas (no separadas)
        uc.mem_write(self.base + RVA["sep_rw_flag"], struct.pack("<i", 0))
        # importaciones -> stubs
        self.stubs = {}
        n = 0
        for e in pe.DIRECTORY_ENTRY_IMPORT:
            for imp in e.imports:
                name = imp.name.decode() if imp.name else f"{e.dll.decode()}#{imp.ordinal}"
                stub = STUBS + n * 16
                n += 1
                uc.mem_write(stub, b"\xc3")
                uc.mem_write(imp.address, struct.pack("<Q", stub))
                self.stubs[stub] = name
        self.hooks = {
            self.base + RVA["log_a"]: self.h_log_a,
            self.base + RVA["log_b"]: self.h_log_b,
            self.base + RVA["transport"]: self.h_transport,
            self.base + RVA["delay_ms"]: self.h_delay,
        }
        uc.hook_add(UC_HOOK_CODE, self.on_code, begin=STUBS, end=STUBS + 0xFFFF)
        for a in self.hooks:
            uc.hook_add(UC_HOOK_CODE, self.on_hook, begin=a, end=a)
        uc.hook_add(UC_HOOK_MEM_UNMAPPED, self.on_bad)

    # --- utilidades ---
    def r(self, reg): return self.uc.reg_read(reg)
    def w(self, reg, v): self.uc.reg_write(reg, v)
    def q(self, addr): return struct.unpack("<Q", self.uc.mem_read(addr, 8))[0]

    def mstr(self, addr, wide=False):
        if not addr: return "(null)"
        try:
            b = bytes(self.uc.mem_read(addr, 512))
        except UcError:
            return f"<0x{addr:x}>"
        if wide:
            return b.decode("utf-16-le", "replace").split("\0")[0]
        return b.split(b"\0")[0].decode("latin1")

    def ret(self, value=0):
        rsp = self.r(UC_X86_REG_RSP)
        self.w(UC_X86_REG_RIP, self.q(rsp))
        self.w(UC_X86_REG_RSP, rsp + 8)
        self.w(UC_X86_REG_RAX, value)

    def args(self, first_stack_index):
        rsp = self.r(UC_X86_REG_RSP)
        k = first_stack_index
        while True:
            yield self.q(rsp + 8 * k)
            k += 1

    def emit(self, s):
        print(s)
        self.log.write(s + "\n")
        self.log.flush()
        if FORBIDDEN_LOG.search(s) and not s.startswith("SPI"):
            raise SystemExit(f"ABORTADO por seguridad: el driver intenta '{s}'")

    # --- hooks ---
    def on_bad(self, uc, access, addr, size, value, _):
        self.emit(f"!! acceso a memoria no mapeada 0x{addr:x} rip=0x{self.r(UC_X86_REG_RIP) - self.base:x}")
        return False

    def on_hook(self, uc, addr, size, _):
        self.hooks[addr]()

    def h_log_a(self):
        fmt = self.mstr(self.r(UC_X86_REG_R8))
        it = iter([self.r(UC_X86_REG_R9)])
        def chain():
            yield from it
            yield from self.args(5)
        self.emit("LOG " + cfmt(fmt, chain(), self.mstr).rstrip())
        self.ret(0)

    def h_log_b(self):
        fmt = self.mstr(self.r(UC_X86_REG_RDX))
        def chain():
            yield self.r(UC_X86_REG_R8)
            yield self.r(UC_X86_REG_R9)
            yield from self.args(5)
        self.emit("LOG " + cfmt(fmt, chain(), self.mstr).rstrip())
        self.ret(0)

    def h_delay(self):
        ms = self.r(UC_X86_REG_RCX) & 0xFFFFFFFF
        time.sleep(ms / 1000.0)
        self.ret(0)

    def h_transport(self):
        mode = self.r(UC_X86_REG_RCX) & 0xFF
        buf = self.r(UC_X86_REG_RDX)
        n = self.r(UC_X86_REG_R8) & 0xFFFF
        tx = bytes(self.uc.mem_read(buf, n)) if mode == 2 else bytes(n)
        rx = self.dev.xfer(tx)
        self.uc.mem_write(buf, rx)
        self.spi_count += 1
        def short(b):
            h = b.hex(" ")
            return h if len(b) <= 24 else f"{b[:16].hex(' ')} ... ({len(b)} bytes)"
        self.emit(f"SPI#{self.spi_count} m{mode} TX {short(tx)} | RX {short(rx)}")
        if len(rx) > 1024 and self.dumpdir:
            p = os.path.join(self.dumpdir, f"spi{self.spi_count:05d}_{tx[:6].hex()}.bin")
            with open(p, "wb") as f:
                f.write(rx)
        self.ret(0)

    def on_code(self, uc, addr, size, _):
        if addr == SENTINEL:
            uc.emu_stop(); return
        name = self.stubs.get(addr)
        if name is None: return
        c, d = self.r(UC_X86_REG_RCX), self.r(UC_X86_REG_RDX)
        v = 0
        if name in ("malloc", "calloc"):
            sz = c if name == "malloc" else c * d
            v = self.heap_ptr
            self.heap_ptr += (sz + 0x2F) & ~0xF
            self.uc.mem_write(v, bytes(sz))
        elif name == "free":
            pass
        elif name == "Sleep":
            time.sleep((c & 0xFFFFFFFF) / 1000.0)
        elif name == "GetTickCount":
            v = int(time.monotonic() * 1000) & 0xFFFFFFFF
        elif name == "QueryPerformanceCounter":
            self.uc.mem_write(c, struct.pack("<q", time.perf_counter_ns() // 100)); v = 1
        elif name == "QueryPerformanceFrequency":
            self.uc.mem_write(c, struct.pack("<q", 10_000_000)); v = 1
        elif name == "GetSystemTimeAsFileTime":
            self.uc.mem_write(c, struct.pack("<Q", int(time.time() * 1e7) + 116444736000000000))
        elif name == "WaitForSingleObject":
            v = 0x102  # WAIT_TIMEOUT
        elif name in ("EnterCriticalSection", "LeaveCriticalSection", "OutputDebugStringA", "SetEvent", "ResetEvent"):
            pass
        else:
            self.emit(f"IMPORT {name}(0x{c:x}, 0x{d:x}) -> 0")
        self.ret(v)

    def call(self, rva, *a):
        rsp = STACK + STACK_SZ - 0x1000
        rsp -= 8
        self.uc.mem_write(rsp, struct.pack("<Q", SENTINEL))
        self.uc.mem_write(SENTINEL, b"\x90")
        regs = [UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8, UC_X86_REG_R9]
        for reg, val in zip(regs, a):
            self.w(reg, val)
        self.w(UC_X86_REG_RSP, rsp)
        self.uc.emu_start(self.base + rva, SENTINEL)
        return self.r(UC_X86_REG_RAX)


def main():
    if "--version" in sys.argv:
        print("emu.py " + __version__)
        return
    print("Emulador fw9369 v" + __version__)
    dll = sys.argv[1]
    what = sys.argv[2]
    fake = "--fake" in sys.argv
    if fake:
        dev = FakeSensor()
    else:
        if os.geteuid() != 0:
            sys.exit("ejecutalo con sudo (o usa --fake)")
        import glob
        nodes = glob.glob("/sys/bus/spi/devices/spi-FTE3600:00/spidev/spidev*")
        if len(nodes) != 1:
            sys.exit("el sensor no esta enlazado a spidev: ejecuta antes probe.py")
        dev = Spidev("/dev/" + os.path.basename(nodes[0]))
    outdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    os.makedirs(outdir, exist_ok=True)
    logpath = os.path.join(outdir, f"{what}{'-fake' if fake else ''}-{time.strftime('%H%M%S')}.log")
    with open(logpath, "w") as log:
        emu = Emu(dll, dev, log)
        emu.dumpdir = logpath[:-4] + "-dumps"
        os.makedirs(emu.dumpdir, exist_ok=True)
        try:
            if what == "capture":
                rv = emu.call(RVA["init_chip"])
                emu.emit(f"== init devolvio 0x{rv & 0xffffffff:x}")
                out = emu.heap_ptr
                emu.heap_ptr += 0x10000
                print("\n>>> APOYA EL DEDO en el sensor y dejalo quieto...")
                for s in (3, 2, 1):
                    print(f"    {s}..."); time.sleep(1)
                for n in range(1, 6):
                    emu.uc.mem_write(out, bytes(0x10000))
                    emu.emit(f"== captura {n}")
                    rv = emu.call(RVA["capture_image"], out)
                    emu.emit(f"== capture_image devolvio 0x{rv & 0xffffffff:x}")
                    with open(os.path.join(emu.dumpdir, f"proc{n}.bin"), "wb") as f:
                        f.write(bytes(emu.uc.mem_read(out, 0x10000)))
                    time.sleep(0.3)
                print(">>> Listo, puedes retirar el dedo.")
            else:
                rva = RVA.get(what) or RVA.get(what + "_chip")
                if rva is None:
                    sys.exit(f"funcion desconocida: {what}")
                rv = emu.call(rva)
                emu.emit(f"== {what} devolvio 0x{rv & 0xffffffff:x}  ({emu.spi_count} transferencias SPI)")
        except UcError as e:
            emu.emit(f"!! error de emulacion: {e} rip=0x{emu.r(UC_X86_REG_RIP) - emu.base:x}")
    if os.environ.get("SUDO_UID"):
        os.chown(logpath, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
        for root, dirs, files in os.walk(outdir):
            for x in dirs + files:
                os.chown(os.path.join(root, x), int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
        os.chown(outdir, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
    print("\nlog guardado en", logpath)


if __name__ == "__main__":
    main()
