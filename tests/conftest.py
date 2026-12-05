import pytest

from community_bridge.db import connect
from community_bridge.seed import reset_database


@pytest.fixture
def db_file(tmp_path):
    path = tmp_path / "cb.db"
    reset_database(path)
    return path


@pytest.fixture
def conn(db_file):
    c = connect(db_file)
    yield c
    c.close()


@pytest.fixture
def anyio_backend():
    return "asyncio"
