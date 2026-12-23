"""OI-041: no test file may name a folder under a user home (a test uses an env var with a temp-folder default)."""

from pathlib import Path

TESTS = Path(__file__).resolve().parent
NEEDLE = "/" + "Users" + "/"  # split so that this file does not contain it


def test_no_test_file_has_a_users_path():
    hits = []
    for path in sorted(TESTS.rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if NEEDLE in line:
                hits.append(f"{path.relative_to(TESTS.parent)}:{number}: {line.strip()[:100]}")
    assert not hits, "a user-home path in tests/:\n" + "\n".join(hits)
