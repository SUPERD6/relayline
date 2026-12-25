"""probe.py <checkout> <site dir>: time and processes of common ccx commands with the fake tools."""
import sys, os, time, json, statistics, collections, subprocess, tempfile
from pathlib import Path
co, site = Path(sys.argv[1]).resolve(), sys.argv[2]; n=int(sys.argv[3]) if len(sys.argv)>3 else 5
os.chdir(co); sys.path[:0]=[str(co), str(co/"tests")]
import test_ccx as t
class E(t.Env):
    def runTest(self): pass
def spawn(argv,k=20):
    x=[]
    for _ in range(k):
        a=time.perf_counter(); subprocess.run(argv,capture_output=True); x.append(time.perf_counter()-a)
    return statistics.median(x)
print("spawn git", round(spawn(["git","--version"])*1000,1),"ms; python -c pass", round(spawn([sys.executable,"-c","pass"])*1000,1),"ms; python -S -E", round(spawn([sys.executable,"-S","-E","-c","pass"])*1000,1))
print("import ccx.cli", round(spawn([sys.executable,"-c","import ccx.cli"],7)*1000,1),"ms")
def git(w,*a): subprocess.run(["git",*a],cwd=w,check=True,capture_output=True)
ops={"--version":["--version"],"ls":["ls"],"mem delta":["mem","delta","--as","codex"],
 "q add":["q","add","--to","codex","--mode","read","x"],
 "run read codex":["run","--to","codex","--mode","read","look at it"],
 "run read claude":["run","--to","claude","--mode","read","look at it"],
 "run write codex":["run","--to","codex","--mode","write","--review","off","change it"],
 "run write codex, nothing after":None}
for name,argv in ops.items():
    if argv is None: continue
    e=E(); e.setUp()
    git(e.work,"init","-q"); (e.work/"a.txt").write_text("one\n"); git(e.work,"add","."); git(e.work,"-c","user.name=t","-c","user.email=t@e.x","commit","-qm","x")
    log=Path(e.tmp.name)/"probe.log"; T=[]; C=None; rc=set()
    for i in range(n):
        a=time.perf_counter(); r=e.ccx(*argv); T.append(time.perf_counter()-a); rc.add(r.returncode)
    r=e.ccx(*argv,env={"PROBE_LOG":str(log),"PYTHONPATH":site})
    C=collections.Counter(log.read_text(encoding="utf-8").splitlines()) if log.exists() else {}
    g=sum(v for k,v in C.items() if k.startswith("git")); p=sum(v for k,v in C.items() if k.startswith("python"))
    print(f"{name:18} median {statistics.median(T):6.2f} s  min {min(T):6.2f}  rc {sorted(rc)}  git {g}  python {p}  other {sum(C.values())-g-p}", flush=True)
    if "write" in name: print("   ", dict(C.most_common(14)))
    e.tearDown()
