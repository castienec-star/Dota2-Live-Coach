import copy
import json
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"


@pytest.fixture
def payload():
    with (DATA / "sample_payload.json").open(encoding="utf-8") as f:
        return copy.deepcopy(json.load(f))


REAL = {}  # functions the autouse fixtures replace, for their own tests


@pytest.fixture(autouse=True)
def _no_log_files(monkeypatch):
    """main() writes a log file in the app folder; never from the tests."""
    import coach.__main__ as main_mod

    REAL["log_to_file"] = REAL.get("log_to_file") or main_mod.log_to_file
    monkeypatch.setattr(main_mod, "log_to_file", lambda app_dir, command: None)
