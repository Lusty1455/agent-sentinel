import sys
from pathlib import Path

skeleton_dir = str(Path(__file__).resolve().parent.parent)
if skeleton_dir not in sys.path:
    sys.path.insert(0, skeleton_dir)
