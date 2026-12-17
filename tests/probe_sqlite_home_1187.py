"""Not collected on its own (no test_ prefix): tests/test_sqlite_home_isolation_1187.py runs it in a child pytest whose
environment carries a CODEX_SQLITE_HOME of its own, the way a machine that sets it for good would."""
import os


def test_codex_sqlite_home_is_the_temp_codex_home():
    assert os.environ["CODEX_SQLITE_HOME"] == os.environ["CODEX_HOME"]
