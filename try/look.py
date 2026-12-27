import subprocess, tempfile, time, sys
from pathlib import Path
def g(at,*a,**k):
    r=subprocess.run(["git",*a],cwd=at,capture_output=True,text=True,**k); print("$ git"," ".join(a)[:150],"->",r.returncode,r.stdout.strip()[:300],r.stderr.strip()[:300],flush=True); return r.stdout.strip()
top=Path(tempfile.mkdtemp()); o,r=top/"origin.git",top/"repo"
print(subprocess.run(["git","--version"],capture_output=True,text=True).stdout)
g(top,"init","-q","--bare","-b","main",str(o)); g(top,"init","-q","-b","main",str(r))
g(r,"commit","-q","--allow-empty","-m","a"); g(r,"remote","add","origin",str(o)); g(r,"push","-q","origin","main")
g(r,"commit","-q","--allow-empty","-m","b"); g(r,"push","-q",str(o),"HEAD:main"); print("BY ADDRESS, tracking ref log:"); g(r,"reflog","show","refs/remotes/origin/main")
gate=top/"gate"
for up in ("sleep 3; git-upload-pack", f"i=0; while ! test -e '{gate.as_posix()}' && test $i -lt 600; do sleep 0.1; i=$((i+1)); done; git-upload-pack"):
    g(r,"config","remote.origin.uploadpack",up); g(r,"config","remote.origin.uploadpack")
    t=time.time(); p=subprocess.Popen(["git","ls-remote","--","origin","HEAD"],cwd=r,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    time.sleep(2); print("still waiting after 2 s:",p.poll() is None); gate.touch(); print(p.communicate()[0],round(time.time()-t,1),flush=True)
