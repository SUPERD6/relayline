import tempfile, time
from pathlib import Path
from ccx.jsonfile import atomic_json
d = Path(tempfile.mkdtemp())
for size in (200, 40000):
    for cache in (False, True):
        took = []
        for i in range(200):
            t = time.perf_counter()
            atomic_json(d / "a.json", {"n": i, "x": "x" * size}, cache=cache)
            took.append((time.perf_counter() - t) * 1000)
        took.sort()
        print(size, "cache" if cache else "onto the disk", f"middle {took[100]:.2f} ms, slowest {took[-1]:.2f} ms")
