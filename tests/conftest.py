import sys
from pathlib import Path

# Lets tests import scripts.lib.* from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
