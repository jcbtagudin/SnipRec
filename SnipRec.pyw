"""Double-click to start SnipRec (.pyw runs with pythonw, so no console window opens)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sniprec.__main__ import main  # noqa: E402

sys.exit(main() or 0)
