"""Shared test fixtures.

Test databases live in a unique directory under the project's git-ignored
.pytest_cache/ folder (never the system temp directory, never the real
application database) and are removed after each test.
"""

import shutil
import tempfile
from pathlib import Path

import pytest

import database

TEST_ROOT = database.PROJECT_DIR / ".pytest_cache" / "db-tests"


@pytest.fixture
def workdir():
    TEST_ROOT.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(dir=TEST_ROOT))
    yield path
    shutil.rmtree(path)


@pytest.fixture
def db(workdir):
    path = workdir / "test.db"
    assert path.resolve() != database.DEFAULT_DB_PATH.resolve()
    database.initialize_database(path)
    return path
