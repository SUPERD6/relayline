import ntpath, sys, tempfile
from pathlib import Path
from ccx import queuecopy
real = ntpath._getfinalpathname_nonstrict
with tempfile.TemporaryDirectory() as d:
    root = Path(d).resolve() / "r"; root.mkdir(); seen = []
    def between(path, **kw):
        out = real(path, **kw)
        if not (root / ".ccx").exists():
            (root / ".ccx").mkdir()             # someone else, between the first look of realpath and its last
        return out
    ntpath._getfinalpathname_nonstrict = between
    try:
        queuecopy.own_folder(root); said = "accepted"
    except ValueError as e:
        said = "REFUSED: " + str(e)[-150:]
print(sys.argv[1], sys.version.split()[0], "own_folder:", said, flush=True)
sys.exit((sys.argv[1] == "new") == said.startswith("REFUSED"))
