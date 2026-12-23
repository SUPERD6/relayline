"""ccx/shelltext.py: a command's own variables written out, and only where bash and PowerShell would both do it so."""
from __future__ import annotations

import unittest

from test_ccx import ROOT  # noqa: F401 - puts the repository on the path

from ccx.shelltext import filled

# the last command of a real conversation that stopped (Antigravity, 2026-12-23), the user's name changed
REAL = r"""$mut = 'C:\Users\user\.gemini\antigravity-cli\brain\3f19\scratch\mut_a'; New-Item -ItemType Directory -Force -Path $mut | Out-Null; Copy-Item test_a.py $mut; (Get-Content a.py -Encoding utf8) -replace '\.lower\(\)', '' | Set-Content "$mut\a.py" -Encoding utf8; python -m pytest -q "$mut\test_a.py"; Write-Output "MUT_EXIT=$LASTEXITCODE\""""[:-2] + '"'


class TestFilled(unittest.TestCase):
    def test_a_real_one(self):
        first, rest = REAL.split("; ", 1)
        self.assertEqual(filled(REAL), first + "; " + rest.replace("$mut", first[8:-1]))

    def test_what_is_set_once_for_certain(self):
        for said, out in (
                ("X=/a/b; cd $X && make", "X=/a/b; cd /a/b && make"),
                ("export X='/a b'\ncd \"$X/c\"", "export X='/a b'\ncd \"/a\\ b/c\""),
                ('A=/a; B="$A/b"; cd "$B/d"; ls ${A}/x \'$A/q\'', 'A=/a; B="/a/b"; cd "/a/b/d"; ls /a/x \'$A/q\''),
                ("X=~/a && ls $X", "X=~/a && ls ~/a"), ('X="$HOME/a"; ls $X', 'X="$HOME/a"; ls $HOME/a'),
                ("X=$(pwd)/a; ls $X", "X=$(pwd)/a; ls $(pwd)/a"),
                ('$Dir = "C:\\a"; ls $dir\\b', '$Dir = "C:\\a"; ls C:\\a\\b'),
                ("# don't\nX=/a\nls $X # don't", "# don't\nX=/a\nls /a # don't"),
                (". .venv/bin/activate && X=/a && ls $X", ". .venv/bin/activate && X=/a && ls /a"),
                ("cat <<'EOF' > f\nit's $X\nEOF\nX=/a; ls $X", "cat <<'EOF' > f\nit's $X\nEOF\nX=/a; ls /a"),
                ("X=/a; if true; then ls $X; fi", "X=/a; if true; then ls /a; fi"),
                ("cd b && X=/a && ls $X | tee $X/c\nls $X", "cd b && X=/a && ls /a | tee /a/c\nls $X"),
                ("cat <<'END-X' > f\nX=/b\nEND-X\nX=/a &&\nls $X", "cat <<'END-X' > f\nX=/b\nEND-X\nX=/a &&\nls $X"),
                ("cat <<'END-X' > f\nit's\nEND-X\nX=/a &&\nls $X", "cat <<'END-X' > f\nit's\nEND-X\nX=/a &&\nls /a"),
                ("X=/a; cat <<EOF > f\n$X/b\nEOF", "X=/a; cat <<EOF > f\n/a/b\nEOF"),
                ("X=/a; echo $XY $X", "X=/a; echo $XY /a"), ("ls $X; X=/a; ls $X", "ls $X; X=/a; ls /a")):
            with self.subTest(said):
                self.assertEqual(filled(said), out)

    def test_what_is_not_certain_stays(self):
        for said in ("X=/a; X=/b; ls $X", "X=/a; X+=/b; ls $X", "if true; then X=/a; fi; ls $X", "f() { X=/a; }; ls $X",
                     "for X in 1 2; do ls $X; done", "X=/a; for X in 1; do ls $X; done", "X=/a; unset X; ls $X",
                     '[ -z "$X" ] && X=/a; ls $X', '[ -n "$X" ] ||\nX=/a\nls $X', '[ -n "$X" ] || # so\n\nX=/a\nls $X',
                     '[ -n "$X" ] || cat <<EOF ||\nx\nEOF\nX=/a\nls $X', "X=/a; if . ./c; then b; fi; ls $X",
                     "X=/a; command . ./c; ls $X", "X=/a; export $(cat .env | xargs); ls $X",
                     "X=/a; if b; then . ./c; fi; ls $X", "X=/a; { . ./c; }; ls $X", "X=/a; cat << (b; ls $X",
                     "X=/a ls $X/b", "false || X=/a; ls $X", "X=/a & ls $X", "X=/a | ls $X", "(X=/a); ls $X",
                     "X=$(mktemp -d); ls $X", "X=`pwd`; ls $X", "X=$1; ls $X", "X=/a*; ls $X", 'X="~/a"; ls $X',
                     "X=$PWD/../a; ls $X", "X='$HOME/a'; ls $X", "source x.sh; X=/a; ls $X", "X=/a; read X < f; ls $X",
                     "X=/a; eval $c; ls $X", "X=/a; bash -c 'X=/b; ls $X'", "$X=/a; ls $x", "X=/a; ls $x",
                     '$x = "C:\\a"; foreach ($x in 1) { ls $x }', '$x = "C:\\a"; $x += "b"; ls $x',
                     '$x = "C:\\a"; Get-Item b -OutVariable x; ls $x', '$x = Join-Path a b; ls $x',
                     # read differently by the two shells, or not to be told
                     'X="C:\\a\\"; ls $X', "echo it's; X=/a; ls $X", "X=/a; cat <<EOF\n$(ls)\nEOF\nls $X",
                     "cat <<EOF\nX=/a\nls $X"):
            with self.subTest(said):
                self.assertEqual(filled(said), said)


if __name__ == "__main__":
    unittest.main()
