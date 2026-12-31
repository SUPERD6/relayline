"""How often does a new process get the number of one that ended a few starts before?"""
import collections, subprocess, sys, threading, time
def chain(n, out):
    for _ in range(n):
        p = subprocess.Popen([sys.executable, "-I", "-S", "-c", ""]); p.wait(); out.append(p.pid)
t=time.time(); rows=[[], []]
ts=[threading.Thread(target=chain, args=(int(sys.argv[1]), r)) for r in rows]
[x.start() for x in ts]; [x.join() for x in ts]
print("seconds", round(time.time()-t), "different numbers", len(set(rows[0]+rows[1])), "of", len(rows[0])*2)
gap=collections.Counter()
for r in rows:
    for i, pid in enumerate(r):
        for d in range(1, 41):
            if i >= d and r[i-d] == pid: gap[d]+=1
n=len(rows[0])*2
print("same number d starts later, per 10000:", {d: round(gap[d]*10000/n,1) for d in range(1,41)})
