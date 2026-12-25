"""Run the share i/n of the test files (by a hash of the name: the same files for both versions) and print each test's time."""
import subprocess, sys, zlib, xml.etree.ElementTree as ET, time
from pathlib import Path
label, root, share = sys.argv[1], Path(sys.argv[2]).resolve(), sys.argv[3]
i, n = map(int, share.split("/"))
mine = sorted(f.relative_to(root).as_posix() for f in (root / "tests").glob("test_*.py") if zlib.crc32(f.name.encode()) % n == i - 1)
for kind, args in (("par", ["-n", "auto", "--dist", "loadfile", "-m", "not serial"]), ("ser", ["-m", "serial"])):
    xml = root.parent / f"{label}-{kind}.xml"
    a = time.perf_counter()
    subprocess.call([sys.executable, "-m", "pytest", "-q", "--tb=no", "-p", "no:cacheprovider", f"--junitxml={xml}",
                     "-o", "faulthandler_timeout=600", *args, *mine], cwd=root, stdout=subprocess.DEVNULL)
    print(f"WALL {label} {kind} files {len(mine)} {time.perf_counter() - a:.0f} s", flush=True)
    for c in ET.parse(xml).getroot().iter("testcase"):
        name = c.get("name").encode("ascii", "replace").decode().replace("\n", " ").replace("\t", " ")[:110]
        state = "F" if c.find("failure") is not None or c.find("error") is not None else "S" if c.find("skipped") is not None else "P"
        print(f"T\t{label}\t{c.get('classname')}\t{name}\t{float(c.get('time')):.2f}\t{state}")
