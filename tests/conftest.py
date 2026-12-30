"""Session-wide test isolation.

Three process-global facts made this suite unsafe to run:

* ``zolai.config.config.paths`` is a single mutable ``Paths`` instance. Several
  test modules assign to ``paths.db`` / ``paths.data`` directly rather than
  through ``monkeypatch``, and the ~20 modules that open their own
  ``sqlite3.connect()`` read that instance at call time. A test that raised
  before its own restore line left every later test pointed at a
  since-deleted ``/tmp`` database.
* ``zolai.data.database._manager`` caches one ``DatabaseManager`` (and its
  connection pool) for the life of the process. The first test to call
  ``get_manager()`` pinned the path for every later test, whichever way the
  config had since moved.
* The default path *is* the 2.4 GB corpus. ``get_engine()`` handed out the real
  database to any test that never patched anything, so a write-behaviour test
  (``test_discovery_pipeline``) committed 120 hypothesis rows into it while the
  rest of the suite was reading it.

The first two are unwound around every test. The third is fenced before SQLite
opens the file: canonical connections must use a ``file:`` URI with
``mode=ro``. This matters even for tests that only issue SELECTs. A normal
read/write open runs the SQLAlchemy connect listener's ``journal_mode=WAL``
PRAGMA and may checkpoint an existing WAL into the database before a statement
trace can report anything.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sqlite3.dbapi2
import sys
import tempfile
from collections.abc import Iterator
from dataclasses import fields
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from zolai import zvs as zvs_mod
from zolai.config import config
from zolai.data import database as database_mod


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests on the installed asyncio backend only."""
    return "asyncio"

#: Every ``Paths`` dataclass field — the properties derive from these.
_PATH_FIELDS = tuple(f.name for f in fields(type(config.paths)))

#: Both stores a developer checkout may resolve before test isolation starts.
WORKSPACE_CANONICAL_DB = Path(__file__).resolve().parents[2] / "data" / "zolai.db"
CONFIGURED_DB = Path(config.paths.db).resolve()
PROTECTED_DBS = frozenset({WORKSPACE_CANONICAL_DB.resolve(), CONFIGURED_DB})

# Test modules import the application during collection, before a fixture can
# redirect its process-global manager. Seed one session database first so even
# import-time engines and lifespan migrations cannot reach either real store.
_TEST_DB_DIR = Path(tempfile.mkdtemp(prefix="zolai-core-pytest-", dir="/tmp/opencode"))
SESSION_DB = _TEST_DB_DIR / "zolai.db"
_SEED_DB = CONFIGURED_DB if CONFIGURED_DB.exists() else WORKSPACE_CANONICAL_DB
if _SEED_DB.exists():
    shutil.copyfile(_SEED_DB, SESSION_DB)
config.paths.db = SESSION_DB
# Child Python processes cannot inherit the in-memory ``config.paths`` change.
# Pin both supported selectors so subprocess tests resolve the same session DB.
os.environ["ZOLAI_DB_PATH"] = str(SESSION_DB)
os.environ["ZOLAI_DATA_ROOT"] = str(_TEST_DB_DIR)

def _is_canonical(target: object) -> bool:
    """Does this sqlite3 target name resolve to the corpus file?"""
    name = str(target)
    if name.startswith("file:"):
        name = name[5:].split("?", 1)[0]
    if not name or name == ":memory:":
        return False
    try:
        return Path(name).resolve() in PROTECTED_DBS
    except OSError:
        return False


def _is_read_only_uri(target: object, *, uri: bool) -> bool:
    """Return whether ``target`` explicitly asks SQLite for read-only access."""
    name = str(target)
    if not uri or not name.startswith("file:"):
        return False
    query = parse_qs(urlsplit(name).query)
    return query.get("mode") == ["ro"] and query.get("immutable") == ["1"]


_CONNECT = sqlite3.connect


def _fenced_connect(database, *args, **kwargs):  # noqa: ANN001, ANN002
    if _is_canonical(database) and not _is_read_only_uri(
        database, uri=bool(kwargs.get("uri", False))
    ):
        raise RuntimeError(
            f"pytest refused a writable connection to protected DB {database}; "
            "point the test at tmp_path, or use a file: URI with "
            "mode=ro&immutable=1 for a strictly read-only assertion"
        )
    return _CONNECT(database, *args, **kwargs)


def _sqlite_audit_fence(event: str, args: tuple[object, ...]) -> None:
    """Catch driver aliases captured before ``sqlite3.connect`` was patched."""
    if event != "sqlite3.connect" or not args or not _is_canonical(args[0]):
        return
    if not _is_read_only_uri(args[0], uri=True):
        raise RuntimeError(
            f"pytest audit hook refused SQLite open of protected DB {args[0]}; "
            "use the isolated session DB or mode=ro&immutable=1"
        )


# ``sqlite3.connect`` and ``sqlite3.dbapi2.connect`` are the same builtin but
# live on two module objects, and SQLAlchemy holds the *dbapi2* one. Patching
# only ``sqlite3.connect`` leaves every engine built through DatabaseManager
# invisible to the fence.
sqlite3.connect = _fenced_connect  # type: ignore[method-assign]
sqlite3.dbapi2.connect = _fenced_connect  # type: ignore[method-assign]
sys.addaudithook(_sqlite_audit_fence)


def pytest_sessionfinish() -> None:
    """Remove only the suite-owned session copy after pools have been reset."""
    database_mod.reset_manager()
    shutil.rmtree(_TEST_DB_DIR)


@pytest.fixture(autouse=True)
def isolate_db_globals() -> Iterator[None]:
    """Restore the shared config paths and drop the manager singleton per test."""
    saved = {name: getattr(config.paths, name) for name in _PATH_FIELDS}
    saved_words = zvs_mod._bible_words_cache
    database_mod.reset_manager()

    yield

    for name, value in saved.items():
        setattr(config.paths, name, value)
    # The ZVS validator caches the Bible word set in a module global, so a test
    # that ran against a scratch database would keep answering with the scratch
    # (usually empty) set for every later test.
    zvs_mod._bible_words_cache = saved_words
    database_mod.reset_manager()


@pytest.fixture
def scratch_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the whole process at an empty database under ``tmp_path``.

    Anything that writes through ``get_manager()`` *and* anything that reads
    ``config.paths.db`` directly (the eval store, ``default_db_url()``) resolve
    the same file, so a run cannot half-write to the corpus. Used by tests that
    exercise real CLI entry points, which persist history as a side effect.
    """
    db = tmp_path / "zolai.db"
    monkeypatch.setattr(config.paths, "db", db)
    database_mod.reset_manager()
    return db
