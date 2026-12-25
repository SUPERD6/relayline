import os
_f=os.environ.get("PROBE_LOG")
if _f:
    import subprocess, sys
    _i=subprocess.Popen.__init__
    def __init__(self,args,*a,**k):
        w=[args] if isinstance(args,(str,bytes,os.PathLike)) else [os.fspath(x) for x in args]
        n=os.path.basename(str(w[0])).lower().removesuffix(".exe")
        if n=="git":
            r=[str(x) for x in w[1:]]
            while r and r[0].startswith("-"): r=r[2:] if r[0] in ("-c","-C","--git-dir","--work-tree") else r[1:]
            n="git "+(" ".join(r[:2]) if r else "")
        elif n.startswith("python"): n="python "+" ".join(os.path.basename(str(x)) for x in w[1:4])
        try:
            with open(_f,"a",encoding="utf-8") as h: h.write(n.replace("\n"," ")[:90]+"\n")
        except OSError: pass
        return _i(self,args,*a,**k)
    subprocess.Popen.__init__=__init__
