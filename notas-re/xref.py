#!/usr/bin/env python3
"""Find code referencing given strings in a PE x64 DLL and dump the enclosing function."""
import sys, pefile, capstone, bisect

pe = pefile.PE(sys.argv[1])
needles = sys.argv[2:]
base = pe.OPTIONAL_HEADER.ImageBase
data = pe.get_memory_mapped_image()
text = next(s for s in pe.sections if s.Name.startswith(b'.text'))
tstart = text.VirtualAddress
tcode = data[tstart:tstart + text.Misc_VirtualSize]

# function starts from .pdata (x64 unwind table)
funcs = []
if hasattr(pe, 'DIRECTORY_ENTRY_EXCEPTION'):
    for e in pe.DIRECTORY_ENTRY_EXCEPTION:
        funcs.append((e.struct.BeginAddress, e.struct.EndAddress))
funcs.sort()
fstarts = [f[0] for f in funcs]

def find_str(n):
    hits = []
    for enc in ('ascii', 'utf-16-le'):
        b = n.encode(enc)
        i = data.find(b)
        while i != -1:
            # walk back to string start
            j = i
            step = 2 if enc != 'ascii' else 1
            while j - step >= 0 and data[j - step:j] != b'\0' * step:
                j -= step
            hits.append(j)
            i = data.find(b, i + 1)
    return sorted(set(hits))

md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
md.detail = True
insns = list(md.disasm(bytes(tcode), tstart))

def strat(rva):
    s = data[rva:rva + 200]
    if len(s) > 1 and s[1] == 0:
        return s.split(b'\0\0')[0].decode('utf-16-le', 'replace')
    return s.split(b'\0')[0].decode('ascii', 'replace')

def ripref(ins):
    for op in ins.operands:
        if op.type == capstone.x86.X86_OP_MEM and op.mem.base == capstone.x86.X86_REG_RIP:
            return ins.address + ins.size + op.mem.disp
    return None

def dump_func(rva):
    k = bisect.bisect_right(fstarts, rva) - 1
    if k < 0:
        return
    b, e = funcs[k]
    print(f"\n===== func {b:#x}-{e:#x} =====")
    for ins in insns:
        if b <= ins.address < e:
            note = ''
            r = ripref(ins)
            if r is not None and 0 < r < len(data):
                s = strat(r)
                if s and all(32 <= ord(c) < 127 for c in s[:4]):
                    note = f'   ; "{s[:90]}"'
            print(f"{ins.address:08x}: {ins.mnemonic:7} {ins.op_str}{note}")

seen = set()
for n in needles:
    for s in find_str(n):
        for ins in insns:
            if ripref(ins) == s:
                k = bisect.bisect_right(fstarts, ins.address) - 1
                if k >= 0 and funcs[k][0] not in seen:
                    seen.add(funcs[k][0])
                    print(f"\n### ref to {n!r} at {ins.address:#x}")
                    dump_func(ins.address)
