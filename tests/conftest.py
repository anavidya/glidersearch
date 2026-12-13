import os
from datetime import date
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from glidersearch.api import create_app
from glidersearch.config import Settings
from glidersearch.db import Store
from glidersearch.harvest import harvest
from glidersearch.nlquery import RuleParser
from glidersearch.nvs import FileVocab
from glidersearch.source import FileSource

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 9)
DSN = os.environ.get("GS_TEST_DATABASE_URL", "postgresql://postgres@/glidersearch_test?host=/tmp")


class FixedDateRules(RuleParser):
    def parse(self, question, today=None, vocabulary=None):
        return super().parse(question, today or TODAY, vocabulary)


@pytest.fixture(scope="session")
async def harvested():
    return await harvest(FileSource(FIXTURES), FileVocab(FIXTURES / "nvs_broader.json", FIXTURES / "nvs_terms.json",
                                                 FIXTURES / "nvs_instruments.json"), today=TODAY)


@pytest.fixture(scope="session")
async def deployments(harvested):
    return harvested.deployments


@pytest.fixture(scope="session")
async def store(harvested):
    s = Store(DSN)
    await s.open()
    await s.replace_all(harvested)
    yield s
    await s.close()


def make_client(**overrides):
    settings = Settings(database_url=DSN, **overrides)
    app = create_app(settings=settings, store=Store(DSN), parser=FixedDateRules())
    return app


@pytest.fixture
async def client(store):
    app = make_client()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            yield c
