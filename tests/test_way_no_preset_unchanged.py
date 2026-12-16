"""#917 PR B: `ccx way` without --preset prints what it printed before presets existed, byte for byte once the parts
that differ between any two runs (run ids, times, temp folders) are replaced. The stored text was recorded on the code
before the change; `python tests/test_way_no_preset_unchanged.py --record` rewrites it."""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_ways import WayEnv  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "data" / "way_no_preset_golden.json"
WHO = ("--with", "codex,claude,gemini", "--from", "claude")
CASES = {
    "dry_low": ("way", *WHO, "--dry-run", "change x"),
    "dry_visible": ("way", "--risk", "visible", *WHO, "--dry-run", "change x"),
    "dry_critical": ("way", "--risk", "critical", *WHO, "--dry-run", "change x"),
    "critical_without_yes": ("way", "--risk", "critical", *WHO, "change x"),
    "stats": ("way", "--stats"),
    "no_task": ("way", "--dry-run"),
    "run_low": ("way", *WHO, "change x to 2"),
}


def _plain(text: str, tmp: str) -> str:
    """The same output with what no two runs share taken out."""
    for form in (tmp.replace("\\", "\\\\"), tmp.replace("\\", "/"), tmp):
        text = text.replace(form, "<tmp>")
    text = re.sub(r"\d{8}-\d{6}-[0-9a-f]{4,}(-\d+)?", "<run>", text)
    text = re.sub(r'("(?:started_at|ended_at)": )"[^"]*"', r'\1"<time>"', text)
    # prices and token counts change with the price table and the fakes, not with `ccx way` itself
    money = "seconds|usd|ae_usd|cost_usd|quota_units|input|cache_write|cached|output"
    return re.sub(r'("(?:' + money + r')": )[0-9.]+', r"\1<n>", text)


class TestWayWithoutPreset(WayEnv):
    def outputs(self) -> dict:
        out = {}
        for name, args in CASES.items():
            r = self.ccx(*args, "--cwd", str(self.work), env={**self.env, "FAKE_WRITE": "a.py=x = 2\n"})
            tmp = str(Path(self.tmp.name))
            text = _plain(r.stdout, str(Path(tmp).resolve()))
            out[name] = {"code": r.returncode, "stdout": _plain(text, tmp)}
        return out

    def test_output_is_what_it_was(self):
        want = json.loads(GOLDEN.read_text(encoding="utf-8"))
        got = self.outputs()
        self.assertEqual(sorted(got), sorted(want))
        for name in CASES:
            with self.subTest(name):
                self.assertEqual(got[name], want[name])


def _record() -> None:
    case = TestWayWithoutPreset("test_output_is_what_it_was")
    case.setUp()
    try:
        with open(GOLDEN, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(case.outputs(), ensure_ascii=False, indent=1) + "\n")
    finally:
        case.tearDown()


if __name__ == "__main__":
    if "--record" in sys.argv:
        _record()
    else:
        unittest.main()
