import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.dirname(os.path.abspath(__file__))):
    if p not in sys.path:
        sys.path.insert(0, p)

from tools import build  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def built_binaries():
    """Assemble the real 8086 / 8085 programs once per test session."""
    return build.build_all()
