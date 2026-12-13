"""Shared test setup: make the project modules importable from anywhere."""

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

FIXTURES = BASE_DIR / "tests" / "fixtures"
