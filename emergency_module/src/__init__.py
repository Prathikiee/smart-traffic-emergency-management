"""Emergency Detection, NetworkX Routing & V2V package (owned by Medha)."""

from pathlib import Path
import sys

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SHARED_DIR = _REPO_ROOT / "shared"
if str(_SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(_SHARED_DIR))
