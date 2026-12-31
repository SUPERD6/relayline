import sys, pathlib, collections, ast
rows=[]
for f in pathlib.Path(sys.argv[1]).glob("*.txt"):
    for line in f.read_text().splitlines():
        n, s, names = line.split(" ", 2); rows.append((int(n), float(s), ast.literal_eval(names)))
for n in (1, 2):
    x=sorted(s for k, s, _ in rows if k==n)
    if x: print(f"start {n}: {len(x)} times, middle {x[len(x)//2]} s, 99% {x[int(len(x)*.99)]} s, longest {x[-5:]}")
same=[r for r in rows if r[0]==2 and len(r[2])==2 and len({y.split('-')[1] for y in r[2]})==1]
print("both starts of one case had one number:", len(same), same[:5])
