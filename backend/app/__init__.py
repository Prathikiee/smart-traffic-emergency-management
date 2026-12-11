"""Backend FastAPI package initialization.

Ensures sibling monorepo directories (`shared` and repo root for `emergency_module`)
are importable even when running uvicorn directly inside ``backend/``.
"""

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SHARED_DIR = _REPO_ROOT / "shared"
for _path in (_SHARED_DIR, _REPO_ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
