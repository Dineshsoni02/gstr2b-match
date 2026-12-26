from pathlib import Path

import pytest

from gstr2b_match import samples
from gstr2b_match.store import Client, Store
from gstr2b_match.workbench import Workbench


@pytest.fixture
def workbench(tmp_path: Path) -> Workbench:
    return Workbench(Store(tmp_path / "test.sqlite3"))


@pytest.fixture
def client(workbench: Workbench) -> Client:
    return workbench.add_client(samples.GSTIN, "Sample Stores")
