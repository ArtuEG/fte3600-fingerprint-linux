import sys,pefile,capstone,bisect,re
pe=pefile.PE(sys.argv[1]);d=pe.get_memory_mapped_image()
t=next(s for s in pe.sections if s.Name.startswith(b'.text'))
F=sorted((e.struct.BeginAddress,e.struct.EndAddress) for e in pe.DIRECTORY_ENTRY_EXCEPTION);B=[f[0] for f in F]
md=capstone.Cs(capstone.CS_ARCH_X86,capstone.CS_MODE_64);md.detail=True
ins=list(md.disasm(bytes(d[t.VirtualAddress:t.VirtualAddress+t.Misc_VirtualSize]),t.VirtualAddress))
def sa(r):
    s=d[r:r+80].split(b'\0')[0]
    try: return s.decode()
    except: return ''
fn={};calls={}
for i in ins:
    k=bisect.bisect_right(B,i.address)-1
    if k<0 or i.address>=F[k][1]: continue
    f=F[k][0]
    for o in i.operands:
        if o.type==capstone.x86.X86_OP_MEM and o.mem.base==capstone.x86.X86_REG_RIP:
            s=sa(i.address+i.size+o.mem.disp)
            if re.fullmatch(r'(fw9369|ff|ft93xx|fw93xx)_[a-z0-9_]+',s) and f not in fn: fn[f]=s
    if i.mnemonic in('call','jmp') and re.fullmatch(r'0x[0-9a-f]+',i.op_str):
        c=int(i.op_str,16)
        if not(F[k][0]<=c<F[k][1]): calls.setdefault(f,[]).append(c)
name={v:k for k,v in fn.items()}
def walk(f,dep,seen,ind=0):
    print('  '*ind+f"{fn.get(f,'?')} @{f:#x}")
    if dep==0 or f in seen: return
    seen.add(f)
    for c in dict.fromkeys(calls.get(f,[])):
        if c in fn: walk(c,dep-1,seen,ind+1)
for n in sys.argv[3:]: walk(name[n],int(sys.argv[2]),set())
