"""Make the repo root importable from tests.

The pipeline modules (`filters`, `dedup`, `discover`, `main`, `output`) sit at
the repo root rather than inside an installed package, so `import filters`
only resolves if the root is on `sys.path`.

`python -m pytest` puts it there automatically; the bare `pytest` console
script does not. CI runs the console script, so relying on the invocation
style silently breaks there and nowhere else.

`pythonpath = ["."]` in pyproject.toml covers this too, but only on
pytest >= 7 and only when pytest finds that config. This file has no such
conditions, so it's the belt to that suspenders.
"""
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

for path in (REPO_ROOT, REPO_ROOT / 'scripts'):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))
