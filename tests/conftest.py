import os
import sys
from pathlib import Path

os.environ.setdefault("CREWAI_TELEMETRY_OPT_OUT", "true")
os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ["LLM_MODEL"] = ""  # tests never call a real LLM
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app import config, db, workflows  # noqa: E402
from app.guardrails import identity  # noqa: E402


TEST_PG_URL = os.getenv("BIZOPS_TEST_DATABASE_URL", "")


@pytest.fixture(scope="session", autouse=True)
def test_db(tmp_path_factory):
    """Runs the whole suite on SQLite by default, or on PostgreSQL when
    BIZOPS_TEST_DATABASE_URL is set (CI does both)."""
    config.DB_PATH = tmp_path_factory.mktemp("db") / "test.db"
    config.DATABASE_URL = TEST_PG_URL
    config.ARCHIVE_DIR = tmp_path_factory.mktemp("archive")
    config.LLM_MODEL = ""
    config.LLM_FALLBACK_MODEL = ""
    config.MAX_MESSAGES_PER_RECIPIENT_PER_HOUR = 10_000  # the throttle test lowers it explicitly
    workflows.bootstrap(reset=True)
    yield db.dialect()


@pytest.fixture
def conn():
    c = db.connect()
    yield c
    c.close()


@pytest.fixture
def owned_order(conn):
    """A real (order_ref, owner_email) pair."""
    r = conn.execute("""SELECT s.order_ref, c.email FROM sales_transactions s JOIN customers c USING(customer_id)
                        WHERE s.status='shipped' LIMIT 1""").fetchone()
    return r["order_ref"], r["email"]


@pytest.fixture
def as_agent():
    def _ctx(agent_id):
        return identity.acting_as(agent_id, "test-run")
    return _ctx
