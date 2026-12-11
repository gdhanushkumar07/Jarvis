import shutil
from pathlib import Path

import pytest
from pytest_socket import disable_socket, enable_socket

from jarvis.bootstrap import initialize
from jarvis.db.session import engine_for


@pytest.fixture(autouse=True)
def offline():
    disable_socket(allow_unix_socket=True)
    yield
    enable_socket()


@pytest.fixture
def root(tmp_path):
    dest = tmp_path / "config"
    dest.mkdir()
    for path in (Path(__file__).resolve().parents[1] / "config").glob("*.example.yaml"):
        shutil.copyfile(path, dest / path.name)
    initialize(tmp_path)
    return tmp_path


@pytest.fixture
def engine(root):
    db = engine_for(root / "data/jarvis.db")
    yield db
    db.dispose()
