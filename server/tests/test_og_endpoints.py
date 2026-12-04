"""Integration tests for OG meta + PNG endpoints."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import speedfog_racing.api.og as og_api
from speedfog_racing.config import settings
from speedfog_racing.database import Base, get_db
from speedfog_racing.main import app
from speedfog_racing.models import (
    ParticipantStatus,
    Race,
    RaceStatus,
    Seed,
    SeedStatus,
    User,
    UserRole,
)
from tests.relay_fixtures import make_relay_race


@pytest.fixture(autouse=True)
def _isolate_og_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "og_cache_dir", str(tmp_path / "og"))
    og_api._avatar_cache.cache_clear()
    yield
    og_api._avatar_cache.cache_clear()


@pytest.fixture
async def async_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def async_session(async_engine):
    return async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
async def organizer(async_session):
    async with async_session() as db:
        user = User(
            twitch_id="og_org",
            twitch_username="organizer",
            twitch_display_name="The Organizer",
            api_token="og_token",
            role=UserRole.ORGANIZER,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


@pytest.fixture
async def seed(async_session):
    async with async_session() as db:
        s = Seed(
            seed_number="og123",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/tmp/og.zip",
            status=SeedStatus.AVAILABLE,
        )
        db.add(s)
        await db.commit()
        await db.refresh(s)
        return s


@pytest.fixture
async def setup_race(async_session, organizer, seed):
    async with async_session() as db:
        race = Race(
            name="Friday Night Fog",
            organizer_id=organizer.id,
            status=RaceStatus.SETUP,
            seed_id=seed.id,
            is_public=True,
            max_participants=20,
        )
        db.add(race)
        await db.commit()
        await db.refresh(race)
        return race


@pytest.fixture
def client(async_session):
    async def override_get_db():
        async with async_session() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    yield AsyncClient(transport=transport, base_url="http://test")
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_meta_endpoint_returns_html_with_og_tags(client, setup_race):
    async with client as c:
        r = await c.get(f"/api/og/race/{setup_race.id}/meta")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    body = r.text
    assert '<meta property="og:title"' in body
    assert "Friday Night Fog" in body
    assert f"/api/og/race/{setup_race.id}.png" in body
    assert '<meta property="og:type" content="website"' in body


@pytest.mark.asyncio
async def test_meta_endpoint_unknown_race_returns_default_html(client):
    async with client as c:
        r = await c.get(f"/api/og/race/{uuid.uuid4()}/meta")
    assert r.status_code == 200
    assert "/og-image.png" in r.text


@pytest.mark.asyncio
async def test_png_endpoint_returns_png_with_cache_headers(client, setup_race):
    async with client as c:
        r = await c.get(f"/api/og/race/{setup_race.id}.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"
    assert r.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert "max-age=300" in r.headers["cache-control"]


@pytest.mark.asyncio
async def test_png_endpoint_unknown_race_redirects_to_static(client):
    async with client as c:
        r = await c.get(f"/api/og/race/{uuid.uuid4()}.png", follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].endswith("/og-image.png")


@pytest.mark.asyncio
async def test_relay_race_meta_and_png(client, async_session, organizer):
    """A finished relay race read from the database: teams loaded with the race,
    results ranked (finish times are naive on SQLite), a team-shaped description."""
    async with async_session() as db:
        users = [
            User(twitch_id=f"og_relay_{i}", twitch_username=f"runner{i}", api_token=f"og_r{i}")
            for i in range(4)
        ]
        db.add_all(users)
        await db.flush()
        race = await make_relay_race(db, organizer, team_size=2, teams=[users[:2], users[2:], []])
        race.status = RaceStatus.FINISHED
        for team, igt in zip(race.relay_teams, (2_400_000, 2_100_000), strict=False):
            team.status = ParticipantStatus.FINISHED
            team.igt_ms = igt
            team.finished_at = dt.datetime(2026, 12, 4, 21, 0)
        await db.commit()
        race_id = race.id

    async with client as c:
        meta = await c.get(f"/api/og/race/{race_id}/meta")
        png = await c.get(f"/api/og/race/{race_id}.png")
    assert "Finished relay race, 2 teams of 2, Standard, hosted by The Organizer" in meta.text
    assert png.status_code == 200
    assert png.content.startswith(b"\x89PNG\r\n\x1a\n")
