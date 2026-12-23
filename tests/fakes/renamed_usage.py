"""Any fake CLI (REAL_FAKE: its file) whose output calls some fields something else (RENAME: "old=new,old=new"), as a
new release of the real one may (#1564)."""
import os
import subprocess
import sys

r = subprocess.run([sys.executable, os.environ["REAL_FAKE"], *sys.argv[1:]], capture_output=True)
out = r.stdout
for pair in os.environ["RENAME"].split(","):
    old, new = pair.split("=")
    out = out.replace(f'"{old}"'.encode(), f'"{new}"'.encode())
sys.stdout.buffer.write(out)
sys.stderr.buffer.write(r.stderr)
sys.exit(r.returncode)
