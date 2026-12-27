"""Use the same isolated Filegnos double in unit tests and CLI subprocesses."""
from contextlib import contextmanager
import os
from pathlib import Path
import sys
from unittest.mock import patch

from . import ipc


FIXTURES = Path(__file__).resolve().parents[1]


@contextmanager
def fake_filegnos():
    modules = {"filegnos": sys.modules[__name__], "filegnos.ipc": ipc}
    with patch.dict(sys.modules, modules), patch.dict(os.environ, {"PYTHONPATH": str(FIXTURES)}):
        yield
