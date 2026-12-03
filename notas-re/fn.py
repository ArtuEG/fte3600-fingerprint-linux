import sys,pefile,capstone,bisect
pe=pefile.PE(sys.argv[1]);d=pe.get_memory_mapped_image()
t=next(s for s in pe.sections if s.Name.startswith(b'.text'))
F=sorted((e.struct.BeginAddress,e.struct.EndAddress) for e in pe.DIRECTORY_ENTRY_EXCEPTION);B=[f[0] for f in F]
md=capstone.Cs(capstone.CS_ARCH_X86,capstone.CS_MODE_64);md.detail=True
def s_at(r):
    s=d[r:r+120]
    return s.split(b'\0')[0].decode('latin1') if s[:1].isascii() and s[1:2]!=b'\0' else ''
def dump(a,depth,seen):
    k=bisect.bisect_right(B,a)-1;b,e=F[k]
    if b in seen: return
    seen.add(b);print(f"\n===== {b:#x} =====");calls=[]
    for i in md.disasm(bytes(d[b:e]),b):
        n=''
        for o in i.operands:
            if o.type==capstone.x86.X86_OP_MEM and o.mem.base==capstone.x86.X86_REG_RIP:
                r=i.address+i.size+o.mem.disp;x=s_at(r)
                if len(x)>3: n=f'  ; "{x[:80]}"'
                else: n=f'  ; [{r:#x}]'
        if 'D:\\work' in n or i.op_str in('0x3b61c',) : continue
        print(f"{i.address:08x}: {i.mnemonic:7} {i.op_str}{n}")
        if i.mnemonic=='call' and i.op_str.startswith('0x'): calls.append(int(i.op_str,16))
    if depth>0:
        for c in calls:
            if c not in (0x22be8,0x22b70): dump(c,depth-1,seen)
for a in sys.argv[3:]: dump(int(a,16),int(sys.argv[2]),set())
