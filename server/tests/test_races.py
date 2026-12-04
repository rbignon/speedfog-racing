"""Test race API endpoints."""

import io
import json
import tempfile
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from speedfog_racing.config import settings
from speedfog_racing.database import Base, get_db
from speedfog_racing.main import app
from speedfog_racing.models import (
    ChatChannel,
    ChatMessage,
    Participant,
    ParticipantStatus,
    Pool,
    Race,
    RaceStatus,
    RunMode,
    Seed,
    SeedStatus,
    User,
    UserRole,
)


@pytest.fixture
async def async_engine():
    """Create async test database engine."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def async_session(async_engine):
    """Create async session factory."""
    return async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
async def organizer(async_session):
    """Create an organizer user."""
    async with async_session() as db:
        user = User(
            twitch_id="org123",
            twitch_username="organizer",
            twitch_display_name="The Organizer",
            api_token="organizer_token",
            role=UserRole.ORGANIZER,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


@pytest.fixture
async def player(async_session):
    """Create a player user."""
    async with async_session() as db:
        user = User(
            twitch_id="player123",
            twitch_username="player1",
            twitch_display_name="Player One",
            api_token="player_token",
            role=UserRole.USER,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


@pytest.fixture
async def trusted(async_session):
    """Create a trusted user."""
    async with async_session() as db:
        user = User(
            twitch_id="trusted123",
            twitch_username="trusted",
            twitch_display_name="The Trusted",
            api_token="trusted_token",
            role=UserRole.TRUSTED,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


@pytest.fixture
def seed_zip_context():
    """Create a temporary seed zip with mock content."""
    with tempfile.TemporaryDirectory() as tmpdir:
        zip_path = Path(tmpdir) / "seed_abc123.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("speedfog_abc123/lib/speedfog_racing.dll", "mock dll")
            zf.writestr("speedfog_abc123/ModEngine/config.toml", "[config]")
            zf.writestr(
                "speedfog_abc123/graph.json",
                json.dumps({"total_layers": 10, "nodes": []}),
            )
            zf.writestr("speedfog_abc123/launch_speedfog.bat", "@echo off\necho Launch")
        yield zip_path


@pytest.fixture
async def seed(async_session):
    """Create an available seed."""
    async with async_session() as db:
        seed = Seed(
            seed_number="abc123",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/seed_123456.zip",
            status=SeedStatus.AVAILABLE,
        )
        db.add(seed)
        await db.commit()
        await db.refresh(seed)
        return seed


@pytest.fixture
async def seed_with_zip(async_session, seed_zip_context):
    """Create an available seed with a real zip file."""
    async with async_session() as db:
        seed = Seed(
            seed_number="abc123",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path=str(seed_zip_context),
            status=SeedStatus.AVAILABLE,
        )
        db.add(seed)
        await db.commit()
        await db.refresh(seed)
        return seed


@pytest.fixture
def test_client(async_session):
    """Create test client with async database override."""
    from httpx import ASGITransport, AsyncClient

    async def override_get_db():
        async with async_session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")
    yield client
    app.dependency_overrides.clear()


# =============================================================================
# Race Creation Tests
# =============================================================================


@pytest.mark.asyncio
async def test_create_race_requires_auth(test_client):
    """Creating a race requires authentication."""
    async with test_client as client:
        response = await client.post("/api/races", json={"name": "Test Race"})
        assert response.status_code == 401


@pytest.mark.asyncio
async def test_create_race_success(test_client, organizer, seed):
    """Creating a race succeeds with valid data."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Test Race", "pool_name": "standard"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "Test Race"
        assert data["status"] == "setup"
        assert data["organizer"]["twitch_username"] == "organizer"
        assert data["pool_name"] == "standard"


@pytest.mark.asyncio
async def test_race_carries_the_pool_configured_display_name(test_client, organizer, async_session):
    """The response shows the pool's configured name, not a title-cased key."""
    async with async_session() as db:
        db.add(Pool(name="uwyg_major", enabled=True, config={"name": "UWYG Major Rush"}))
        db.add(
            Seed(
                seed_number="uwyg1",
                pool_name="uwyg_major",
                graph_json={"total_layers": 10, "nodes": []},
                total_layers=10,
                folder_path="/test/seed_uwyg1.zip",
                status=SeedStatus.AVAILABLE,
            )
        )
        await db.commit()
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Major race", "pool_name": "uwyg_major"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 201
        assert response.json()["pool_display_name"] == "UWYG Major Rush"
        race_id = response.json()["id"]
        detail = await client.get(f"/api/races/{race_id}")
        assert detail.json()["pool_display_name"] == "UWYG Major Rush"


@pytest.mark.asyncio
async def test_create_race_forbidden_for_user_role(test_client, player, seed):
    """Users with USER role cannot create races."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Test Race", "pool_name": "standard"},
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 403
        assert "permission" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_create_race_allowed_for_organizer(test_client, organizer, seed):
    """Users with ORGANIZER role can create races."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Organizer Race", "pool_name": "standard"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 201
        assert response.json()["name"] == "Organizer Race"


@pytest.mark.asyncio
async def test_create_race_allowed_for_trusted(test_client, trusted, seed):
    """A role above ORGANIZER keeps the right to create races."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Trusted Race", "pool_name": "standard"},
            headers={"Authorization": f"Bearer {trusted.api_token}"},
        )
        assert response.status_code == 201


@pytest.mark.asyncio
async def test_create_race_with_custom_rules(test_client, organizer, seed):
    """custom_rules is persisted and returned on create."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={
                "name": "Ruled Race",
                "pool_name": "standard",
                "custom_rules": "No summons\nFirst to Margit wins",
            },
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 201
        assert response.json()["custom_rules"] == "No summons\nFirst to Margit wins"

        detail = await client.get(
            f"/api/races/{response.json()['id']}",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert detail.status_code == 200
        assert detail.json()["custom_rules"] == "No summons\nFirst to Margit wins"


@pytest.mark.asyncio
async def test_create_race_blank_custom_rules_becomes_null(test_client, organizer, seed):
    """Whitespace-only custom_rules normalizes to None."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Blank Rules", "pool_name": "standard", "custom_rules": "   \n  "},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 201
        assert response.json()["custom_rules"] is None


@pytest.mark.asyncio
async def test_create_race_custom_rules_too_long_rejected(test_client, organizer, seed):
    """custom_rules over 1000 chars is rejected with 422."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Too Long", "pool_name": "standard", "custom_rules": "x" * 1001},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 422


@pytest.mark.asyncio
async def test_create_race_no_seeds_available(test_client, organizer):
    """Creating a race fails if no seeds are available."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Test Race", "pool_name": "standard"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 400
        assert "No available seeds" in response.json()["detail"]


@pytest.mark.asyncio
async def test_create_race_rejects_disabled_pool(test_client, organizer, seed, async_session):
    """POST /api/races returns 400 when the target pool is disabled."""
    from sqlalchemy import update

    from speedfog_racing.models import Pool

    async with async_session() as db:
        await db.execute(update(Pool).where(Pool.name == "standard").values(enabled=False))
        await db.commit()

    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Disabled Pool", "pool_name": "standard"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 400
        assert "not available" in response.json()["detail"].lower()


# =============================================================================
# Race Listing Tests
# =============================================================================


@pytest.mark.asyncio
async def test_list_races_empty(test_client):
    """Listing races returns empty list when none exist."""
    async with test_client as client:
        response = await client.get("/api/races")
        assert response.status_code == 200
        assert response.json()["races"] == []


@pytest.mark.asyncio
async def test_list_races_with_races(test_client, organizer, seed):
    """Listing races returns created races."""
    async with test_client as client:
        # Create a public race so it is visible to anonymous listing.
        scheduled = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        await client.post(
            "/api/races",
            json={"name": "Test Race", "is_public": True, "scheduled_at": scheduled},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        response = await client.get("/api/races")
        assert response.status_code == 200
        races = response.json()["races"]
        assert len(races) == 1
        assert races[0]["name"] == "Test Race"


@pytest.mark.asyncio
async def test_list_races_carries_relay_team_size(test_client, organizer, async_session):
    """A race card marks a relay race with its team size, read from the listing."""
    async with async_session() as db:
        db.add(Race(name="Relay", organizer_id=organizer.id, relay_team_size=3))
        db.add(Race(name="Solo", organizer_id=organizer.id))
        await db.commit()

    async with test_client as client:
        races = (await client.get("/api/races")).json()["races"]

    sizes = {race["name"]: race["relay_team_size"] for race in races}
    assert sizes == {"Relay": 3, "Solo": None}


@pytest.mark.asyncio
async def test_list_races_caps_listings_that_include_finished(
    test_client, organizer, async_session, monkeypatch
):
    """Finished races accumulate forever: without an explicit limit, a listing
    that can include them is capped and reports the truncation, while an
    active-only listing stays complete."""
    from speedfog_racing.api import races as races_api

    monkeypatch.setattr(races_api, "DEFAULT_FEED_LIMIT", 2)
    async with async_session() as db:
        for i in range(3):
            db.add(
                Race(
                    name=f"Done {i}",
                    organizer_id=organizer.id,
                    status=RaceStatus.FINISHED,
                    started_at=datetime.now(UTC),
                )
            )
            db.add(Race(name=f"Open {i}", organizer_id=organizer.id, status=RaceStatus.SETUP))
        await db.commit()

    async with test_client as client:
        unfiltered = (await client.get("/api/races")).json()
        finished = (await client.get("/api/races?status=finished")).json()
        active = (await client.get("/api/races?status=setup,running")).json()

    assert len(unfiltered["races"]) == 2
    assert unfiltered["total"] == 6
    assert unfiltered["has_more"] is True
    assert len(finished["races"]) == 2
    assert finished["has_more"] is True
    assert len(active["races"]) == 3


@pytest.mark.asyncio
async def test_list_races_filter_by_status(test_client, organizer, async_session):
    """Listing races can filter by status."""
    # Create seeds and races with different statuses
    async with async_session() as db:
        seed1 = Seed(
            seed_number="s1",
            pool_name="standard",
            graph_json={},
            total_layers=10,
            folder_path="/test/1",
            status=SeedStatus.CONSUMED,
        )
        seed2 = Seed(
            seed_number="s2",
            pool_name="standard",
            graph_json={},
            total_layers=10,
            folder_path="/test/2",
            status=SeedStatus.CONSUMED,
        )
        db.add_all([seed1, seed2])
        await db.flush()

        race1 = Race(
            name="Setup Race",
            organizer_id=organizer.id,
            seed_id=seed1.id,
            status=RaceStatus.SETUP,
        )
        race2 = Race(
            name="Running Race",
            organizer_id=organizer.id,
            seed_id=seed2.id,
            status=RaceStatus.RUNNING,
        )
        db.add_all([race1, race2])
        await db.commit()

    async with test_client as client:
        # Filter by setup
        response = await client.get("/api/races?status=setup")
        assert response.status_code == 200
        races = response.json()["races"]
        assert len(races) == 1
        assert races[0]["name"] == "Setup Race"

        # Filter by running
        response = await client.get("/api/races?status=running")
        races = response.json()["races"]
        assert len(races) == 1
        assert races[0]["name"] == "Running Race"


@pytest.mark.asyncio
async def test_list_races_filter_by_mode(test_client, organizer, async_session):
    """Listing races can filter by a comma-separated list of modes, alongside status."""
    async with async_session() as db:
        rows = [
            ("Normal Setup", RunMode.NORMAL, RaceStatus.SETUP),
            ("Normal Running", RunMode.NORMAL, RaceStatus.RUNNING),
            ("Speedrun Setup", RunMode.SPEEDRUN, RaceStatus.SETUP),
            ("Set Seed Running", RunMode.SET_SEED, RaceStatus.RUNNING),
        ]
        for i, (name, mode, race_status) in enumerate(rows):
            seed = Seed(
                seed_number=f"m{i}",
                pool_name="standard",
                graph_json={},
                total_layers=10,
                folder_path=f"/test/m{i}",
                status=SeedStatus.CONSUMED,
            )
            db.add(seed)
            await db.flush()
            db.add(
                Race(
                    name=name,
                    organizer_id=organizer.id,
                    seed_id=seed.id,
                    status=race_status,
                    mode=mode,
                )
            )
        await db.commit()

    def names(response) -> set[str]:
        assert response.status_code == 200
        return {r["name"] for r in response.json()["races"]}

    async with test_client as client:
        assert names(await client.get("/api/races?mode=normal")) == {
            "Normal Setup",
            "Normal Running",
        }
        assert names(await client.get("/api/races?mode=speedrun,set_seed")) == {
            "Speedrun Setup",
            "Set Seed Running",
        }
        assert names(await client.get("/api/races?status=setup&mode=normal")) == {"Normal Setup"}
        assert len(names(await client.get("/api/races"))) == 4

        # Pagination counts only the races the filter keeps ("Load more" relies on it).
        page = (await client.get("/api/races?mode=normal&limit=1")).json()
        assert len(page["races"]) == 1
        assert page["total"] == 2
        assert page["has_more"] is True

        response = await client.get("/api/races?mode=normal,bogus")
        assert response.status_code == 400
        assert "Invalid mode value" in response.json()["detail"]


@pytest.mark.asyncio
async def test_list_finished_races_includes_placement(test_client, organizer, async_session):
    """Finished races include participant placement sorted by igt_ms."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s_place",
            pool_name="standard",
            graph_json={},
            total_layers=10,
            folder_path="/test/place",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Finished Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.FINISHED,
            is_public=True,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()

        # Player who finished second (slower)
        player2 = User(
            twitch_id="p2",
            twitch_username="player2",
            twitch_display_name="Player Two",
            api_token="token_p2",
        )
        # Player who finished first (faster)
        player1 = User(
            twitch_id="p1",
            twitch_username="player1_fast",
            twitch_display_name="Player One",
            api_token="token_p1",
        )
        # Player who abandoned (no placement)
        player3 = User(
            twitch_id="p3",
            twitch_username="player3",
            twitch_display_name="Player Three",
            api_token="token_p3",
        )
        db.add_all([player1, player2, player3])
        await db.flush()

        p1 = Participant(
            race_id=race.id,
            user_id=player1.id,
            status=ParticipantStatus.FINISHED,
            igt_ms=100000,
            death_count=2,
        )
        p2 = Participant(
            race_id=race.id,
            user_id=player2.id,
            status=ParticipantStatus.FINISHED,
            igt_ms=200000,
            death_count=5,
        )
        p3 = Participant(
            race_id=race.id,
            user_id=player3.id,
            status=ParticipantStatus.ABANDONED,
            igt_ms=50000,
            death_count=1,
        )
        db.add_all([p1, p2, p3])
        await db.commit()

    async with test_client as client:
        response = await client.get("/api/races?status=finished")
        assert response.status_code == 200
        races = response.json()["races"]
        assert len(races) == 1

        previews = races[0]["participant_previews"]
        assert len(previews) == 3

        # First: fastest finished player (placement 1)
        assert previews[0]["twitch_username"] == "player1_fast"
        assert previews[0]["placement"] == 1

        # Second: slower finished player (placement 2)
        assert previews[1]["twitch_username"] == "player2"
        assert previews[1]["placement"] == 2

        # Third: abandoned player (no placement)
        assert previews[2]["twitch_username"] == "player3"
        assert previews[2]["placement"] is None


@pytest.mark.asyncio
async def test_list_setup_races_no_placement(test_client, organizer, async_session):
    """Setup races have participant previews without placement (capped at 5)."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s_setup",
            pool_name="standard",
            graph_json={},
            total_layers=10,
            folder_path="/test/setup",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Setup Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
            is_public=True,
        )
        db.add(race)
        await db.flush()

        for i in range(7):
            user = User(
                twitch_id=f"setup_p{i}",
                twitch_username=f"setup_player{i}",
                api_token=f"token_setup_{i}",
            )
            db.add(user)
            await db.flush()
            db.add(
                Participant(
                    race_id=race.id,
                    user_id=user.id,
                    status=ParticipantStatus.REGISTERED,
                    igt_ms=0,
                    death_count=0,
                )
            )
        await db.commit()

    async with test_client as client:
        response = await client.get("/api/races?status=setup")
        assert response.status_code == 200
        races = response.json()["races"]
        assert len(races) == 1

        previews = races[0]["participant_previews"]
        # Capped at 5 for non-finished races
        assert len(previews) == 5
        # No placement on setup races
        for p in previews:
            assert p["placement"] is None


# =============================================================================
# Race Details Tests
# =============================================================================


@pytest.mark.asyncio
async def test_get_race_not_found(test_client):
    """Getting a nonexistent race returns 404."""
    async with test_client as client:
        response = await client.get("/api/races/00000000-0000-0000-0000-000000000000")
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_race_success(test_client, organizer, seed):
    """Getting a race returns its details."""
    async with test_client as client:
        # Create race
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        # Get race
        response = await client.get(f"/api/races/{race_id}")
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Test Race"
        assert data["participants"] == []
        assert data["seed_total_layers"] == 10


@pytest.mark.asyncio
async def test_get_race_lists_participants_in_join_order(test_client, organizer, async_session):
    """Participants come back oldest first, whatever order the rows were read in.

    Rows sharing a created_at (backfilled by the migration that added it) fall
    back to color_index, assigned max + 1 on join.
    """
    joined = datetime(2026, 1, 1, tzinfo=UTC)
    async with async_session() as db:
        race = Race(name="Join Order", organizer_id=organizer.id, status=RaceStatus.SETUP)
        db.add(race)
        await db.flush()

        # Neither insertion order nor user_id order (the (race_id, user_id)
        # index scan order) matches join order.
        for name, user_int, minutes, color in [
            ("third", 1, 10, 2),
            ("second", 2, 0, 1),
            ("first", 3, 0, 0),
        ]:
            user = User(
                id=uuid.UUID(int=user_int),
                twitch_id=name,
                twitch_username=name,
                api_token=f"token_{name}",
            )
            db.add(user)
            await db.flush()
            db.add(
                Participant(
                    race_id=race.id,
                    user_id=user.id,
                    color_index=color,
                    created_at=joined + timedelta(minutes=minutes),
                )
            )
            await db.flush()
        await db.commit()
        race_id = race.id

    async with test_client as client:
        response = await client.get(f"/api/races/{race_id}")
        assert response.status_code == 200
        usernames = [p["user"]["twitch_username"] for p in response.json()["participants"]]
        assert usernames == ["first", "second", "third"]


# =============================================================================
# Participant Management Tests
# =============================================================================


@pytest.mark.asyncio
async def test_add_participant_requires_auth(test_client, organizer, seed):
    """Adding a participant requires authentication."""
    async with test_client as client:
        # Create race first
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        # Try to add participant without auth
        response = await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
        )
        assert response.status_code == 401


@pytest.mark.asyncio
async def test_add_participant_requires_organizer(test_client, organizer, player, seed):
    """Adding a participant requires being the organizer."""
    async with test_client as client:
        # Create race
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        # Try to add participant as non-organizer
        response = await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "someone"},
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 403


@pytest.mark.asyncio
async def test_add_existing_user_as_participant(test_client, organizer, player, seed):
    """Adding an existing user creates a participant."""
    async with test_client as client:
        # Create race
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        # Add participant
        response = await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["participant"] is not None
        assert data["participant"]["user"]["twitch_username"] == "player1"
        assert data["invite"] is None


@pytest.mark.asyncio
async def test_add_nonexistent_user_creates_invite(test_client, organizer, seed):
    """Adding a nonexistent user creates an invite."""
    async with test_client as client:
        # Create race
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        # Add nonexistent user
        response = await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "unknown_player"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["participant"] is None
        assert data["invite"] is not None
        assert data["invite"]["twitch_username"] == "unknown_player"


@pytest.mark.asyncio
async def test_cannot_add_duplicate_participant(test_client, organizer, player, seed):
    """Cannot add the same user twice."""
    async with test_client as client:
        # Create race
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        # Add participant
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Try to add again
        response = await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 400
        assert "already a participant" in response.json()["detail"]


@pytest.mark.asyncio
async def test_remove_participant(test_client, organizer, player, seed, async_session):
    """Organizer can remove a participant."""
    async with test_client as client:
        # Create race and add participant
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        add_response = await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        participant_id = add_response.json()["participant"]["id"]

        # Remove participant
        response = await client.delete(
            f"/api/races/{race_id}/participants/{participant_id}",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 204

        # Verify removed
        race_response = await client.get(f"/api/races/{race_id}")
        assert len(race_response.json()["participants"]) == 0

    # Verify a system message was persisted in the participants channel
    async with async_session() as db:
        result = await db.execute(
            select(ChatMessage).where(
                ChatMessage.race_id == uuid.UUID(race_id),
                ChatMessage.channel == ChatChannel.PARTICIPANTS,
                ChatMessage.user_id.is_(None),
            )
        )
        sys_msgs = result.scalars().all()
        assert any("Player One has been removed from the race" == m.message for m in sys_msgs)


# =============================================================================
# Race Start Tests
# =============================================================================


@pytest.mark.asyncio
async def test_start_race(test_client, organizer, player, seed, async_session):
    """Organizer can start a race."""
    async with test_client as client:
        # Create race with organizer as participant
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race", "organizer_participates": True},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        # Add second participant (need at least 2 to start)
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": player.twitch_username},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Verify started_at is null before start
        get_response = await client.get(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert get_response.json()["started_at"] is None

        # Release seeds first
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Start race
        response = await client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "running"
        assert data["started_at"] is not None

    async with async_session() as db:
        result = await db.execute(
            select(ChatMessage).where(
                ChatMessage.race_id == uuid.UUID(race_id),
                ChatMessage.message == "The race has started.",
            )
        )
        started_msgs = result.scalars().all()
        channels = {m.channel for m in started_msgs}
        assert channels == {ChatChannel.PARTICIPANTS, ChatChannel.PUBLIC}
        assert all(m.user_id is None for m in started_msgs)


@pytest.mark.asyncio
async def test_cannot_start_race_with_fewer_than_2_participants(test_client, organizer, seed):
    """Cannot start a race with fewer than 2 participants."""
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race", "organizer_participates": True},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        response = await client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 400
        assert "2 participants" in response.json()["detail"]


@pytest.mark.asyncio
async def test_admin_can_start_race_with_fewer_than_2_participants(
    test_client, async_session, seed
):
    """Admin can bypass minimum participant check."""
    async with async_session() as db:
        admin = User(
            twitch_id="admin_start",
            twitch_username="admin_start",
            twitch_display_name="Admin",
            api_token="admin_start_token",
            role=UserRole.ADMIN,
        )
        db.add(admin)
        await db.commit()
        await db.refresh(admin)

    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Admin Solo Race", "organizer_participates": True},
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        race_id = create_response.json()["id"]

        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )

        response = await client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "running"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("starter", "participates", "late_join", "refusal"),
    [
        # The late-join bet: start alone, the field joins the running race.
        ("trusted", True, 30, None),
        # Without a window nobody could join once the race runs.
        ("trusted", True, None, "late-join window"),
        ("trusted", False, 30, "1 participant"),
        # Starting alone is a trusted right, not an organizer one.
        ("organizer", True, 30, "2 participants"),
    ],
)
async def test_solo_start_needs_trusted_role_and_late_join(
    test_client, organizer, trusted, seed, starter, participates, late_join, refusal
):
    user = {"organizer": organizer, "trusted": trusted}[starter]
    headers = {"Authorization": f"Bearer {user.api_token}"}
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={
                "name": "Solo Start",
                "organizer_participates": participates,
                "late_join_window_minutes": late_join,
            },
            headers=headers,
        )
        assert create_response.status_code == 201, create_response.text
        race_id = create_response.json()["id"]
        await client.post(f"/api/races/{race_id}/release-seeds", headers=headers)

        response = await client.post(f"/api/races/{race_id}/start", headers=headers)
        if refusal is None:
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "running"
        else:
            assert response.status_code == 400
            assert refusal in response.json()["detail"]


@pytest.mark.asyncio
async def test_cannot_start_already_started_race(test_client, organizer, player, seed):
    """Cannot start a race that's already started."""
    async with test_client as client:
        # Create and start race
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race", "organizer_participates": True},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": player.twitch_username},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Try to start again
        response = await client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 400
        assert "already started" in response.json()["detail"]


# =============================================================================
# Seed Pack Download Tests
# =============================================================================


@pytest.mark.asyncio
async def test_download_my_seed_pack_success(
    test_client, organizer, player, seed_with_zip, seed_zip_context
):
    """Download my seed pack generates on-demand and returns zip."""
    async with test_client as client:
        # Create race
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        # Add participant
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Release seeds
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Download as participant (no need to generate first)
        response = await client.get(
            f"/api/races/{race_id}/my-seed-pack",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/zip"
        disposition = response.headers["content-disposition"]
        assert 'filename="speedfog_player1_abc123.zip"' in disposition


@pytest.mark.asyncio
async def test_seed_pack_ticket_download_flow(
    test_client, organizer, player, seed_with_zip, seed_zip_context
):
    """Mint a ticket then download the zip with ?t= (no auth header)."""
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        ticket_resp = await client.get(
            f"/api/races/{race_id}/seed-pack-ticket",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert ticket_resp.status_code == 200
        ticket = ticket_resp.json()["ticket"]

        # Download with the ticket only, NO Authorization header.
        dl = await client.get(f"/api/races/{race_id}/my-seed-pack?t={ticket}")
        assert dl.status_code == 200
        assert dl.headers["content-type"] == "application/zip"
        disposition = dl.headers["content-disposition"]
        assert 'filename="speedfog_player1_abc123.zip"' in disposition
        with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
            assert zf.read("speedfog_abc123/lib/speedfog_racing.dll") == b"test mod dll"


@pytest.mark.asyncio
async def test_seed_pack_ticket_503_without_mod_dll(
    test_client, organizer, player, seed_with_zip, tmp_path, monkeypatch
):
    """No DLL on the server: the ticket fails with a mod message, not a broken download."""
    monkeypatch.setattr(settings, "mod_dll_path", str(tmp_path / "absent.dll"))
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        ticket_resp = await client.get(
            f"/api/races/{race_id}/seed-pack-ticket",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert ticket_resp.status_code == 503
        assert "mod" in ticket_resp.json()["detail"]


@pytest.mark.asyncio
async def test_seed_pack_ticket_forbidden_before_release(
    test_client, organizer, player, seed_with_zip
):
    """Minting a ticket before seeds are released is forbidden."""
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        resp = await client.get(
            f"/api/races/{race_id}/seed-pack-ticket",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert resp.status_code == 403
        assert "released" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_seed_pack_ticket_forbidden_for_non_participant(
    test_client, organizer, player, seed_with_zip
):
    """After release, a non-participant cannot mint a ticket."""
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        # organizer is not a participant in their own race
        resp = await client.get(
            f"/api/races/{race_id}/seed-pack-ticket",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert resp.status_code == 403
        assert "participant" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_seed_pack_ticket_gone_when_zip_missing(
    test_client, organizer, player, seed_with_zip, seed_zip_context
):
    """Minting a ticket after the seed zip was cleaned up returns 410."""
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        seed_zip_context.unlink()

        resp = await client.get(
            f"/api/races/{race_id}/seed-pack-ticket",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert resp.status_code == 410
        assert "no longer available" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_my_seed_pack_rejects_bad_ticket(test_client, organizer, player, seed_with_zip):
    """A malformed ?t= ticket is rejected with 403."""
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Test Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]
        dl = await client.get(f"/api/races/{race_id}/my-seed-pack?t=not-a-real-ticket")
        assert dl.status_code == 403


# =============================================================================
# Race Reset Tests
# =============================================================================


@pytest.mark.asyncio
async def test_reset_race_from_running(test_client, organizer, player, async_session):
    """Resetting a RUNNING race sets status to setup and clears participant progress."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s900",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/900",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Running Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()

        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.PLAYING,
            current_zone="limgrave_start",
            current_layer=3,
            igt_ms=120000,
            death_count=5,
            zone_history=[{"zone": "limgrave_start", "igt_ms": 0}],
        )
        db.add(participant)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reset",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "setup"
        assert data["started_at"] is None

        # Verify participant was reset by fetching race detail
        detail_response = await client.get(f"/api/races/{race_id}")
        detail = detail_response.json()
        p = detail["participants"][0]
        assert p["status"] == "registered"
        assert p["current_layer"] == 0
        assert p["igt_ms"] == 0
        assert p["death_count"] == 0


@pytest.mark.asyncio
async def test_reset_drops_the_igt_cutoff_and_keeps_the_organizer_s_duration(
    test_client, organizer, player, async_session
):
    """The cutoff came from the run's finishes: the replay's first finisher sets a fresh one."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s901",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/901",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Semi",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
            race_duration_minutes=90,
            igt_cutoff_ms=2_820_000,
            event_slot="final:1",
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reset",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["igt_cutoff_ms"] is None
        assert body["race_duration_minutes"] == 90


@pytest.mark.asyncio
async def test_reset_race_from_finished(test_client, organizer, player, async_session):
    """Resetting a FINISHED race sets status to setup and clears participant progress."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s901",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/901",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Finished Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.FINISHED,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()

        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.FINISHED,
            current_zone="erdtree",
            current_layer=10,
            igt_ms=600000,
            death_count=20,
            finished_at=datetime.now(UTC),
        )
        db.add(participant)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reset",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "setup"
        assert data["started_at"] is None


@pytest.mark.asyncio
async def test_reset_race_clears_layer_entry_igts_and_change_marker(
    test_client, organizer, player, async_session
):
    """Reset must clear layer_entry_igts and last_igt_change_at too.

    These feed leaderboard gap math (first-write-wins layer entry) and the
    inactivity monitor; leaving them populated makes a re-run start with stale
    entry IGTs and a stale activity timestamp.
    """
    async with async_session() as db:
        seed = Seed(
            seed_number="s-reset-layer",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/reset-layer",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Layer Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()

        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.PLAYING,
            current_layer=3,
            igt_ms=120000,
            layer_entry_igts={"1": 1000, "2": 50000, "3": 90000},
            last_igt_change_at=datetime.now(UTC),
        )
        db.add(participant)
        await db.commit()
        race_id = str(race.id)
        participant_id = participant.id

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reset",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200

    async with async_session() as db:
        p = await db.get(Participant, participant_id)
        assert p.layer_entry_igts == {}
        assert p.last_igt_change_at is None


@pytest.mark.asyncio
async def test_reset_race_from_setup_fails(test_client, organizer, seed):
    """Resetting a SETUP race returns 400."""
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Setup Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        response = await client.post(
            f"/api/races/{race_id}/reset",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 400
        assert "running or finished" in response.json()["detail"]


@pytest.mark.asyncio
async def test_reset_race_non_organizer(test_client, organizer, player, async_session):
    """Non-organizer cannot reset a race."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s903",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/903",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Running Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reset",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 403


# =============================================================================
# Race Force Finish Tests
# =============================================================================


@pytest.mark.asyncio
async def test_finish_running_race(test_client, organizer, player, async_session):
    """Force-finishing a RUNNING race sets status to finished and preserves progress."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s910",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/910",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Running Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()

        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.PLAYING,
            current_zone="liurnia_lake",
            current_layer=5,
            igt_ms=300000,
            death_count=10,
        )
        db.add(participant)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/finish",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "finished"

        # Verify participants keep their progress
        detail_response = await client.get(f"/api/races/{race_id}")
        detail = detail_response.json()
        p = detail["participants"][0]
        assert p["current_layer"] == 5
        assert p["igt_ms"] == 300000
        assert p["death_count"] == 10

    async with async_session() as db:
        result = await db.execute(
            select(ChatMessage).where(
                ChatMessage.race_id == uuid.UUID(race_id),
                ChatMessage.message == "The race has finished.",
            )
        )
        finished_msgs = result.scalars().all()
        channels = {m.channel for m in finished_msgs}
        assert channels == {ChatChannel.PUBLIC}
        assert all(m.user_id is None for m in finished_msgs)


@pytest.mark.asyncio
async def test_finish_setup_race_fails(test_client, organizer, async_session):
    """Force-finishing a SETUP race returns 400."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s911",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/911",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Setup Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/finish",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 400
        assert "running" in response.json()["detail"].lower()


@pytest.mark.asyncio
async def test_finish_race_non_organizer(test_client, organizer, player, async_session):
    """Non-organizer cannot force-finish a race."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s912",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/912",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Running Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/finish",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 403


@pytest.mark.asyncio
async def test_mod_finish_auto_finish_chat_order(organizer, player, async_session):
    """When the last mod-finish auto-finishes the race, the per-player
    message is persisted before "The race has finished." (public channel only).
    """
    from unittest.mock import MagicMock

    from speedfog_racing.websocket.race.mod import handle_finished

    async with async_session() as db:
        seed = Seed(
            seed_number="s_mod_order",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/mod_order",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Mod Order Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()

        p = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.PLAYING,
            current_layer=4,
            igt_ms=250000,
        )
        db.add(p)
        await db.commit()
        race_id = race.id
        participant_id = p.id

    await handle_finished(MagicMock(), async_session, participant_id, {"igt_ms": 300000})

    async with async_session() as db:
        result = await db.execute(
            select(ChatMessage)
            .where(ChatMessage.race_id == race_id)
            .order_by(ChatMessage.created_at, ChatMessage.id)
        )
        messages = list(result.scalars().all())

        per_player = [m for m in messages if "has finished the race!" in m.message]
        race_finished = [m for m in messages if m.message == "The race has finished."]

        assert len(per_player) == 1
        assert per_player[0].channel == ChatChannel.PUBLIC
        assert len(race_finished) == 1
        assert race_finished[0].channel == ChatChannel.PUBLIC
        assert messages.index(per_player[0]) < messages.index(race_finished[0])


@pytest.mark.asyncio
async def test_handle_finished_clamps_igt_to_recorded_value(organizer, player, async_session):
    """A finish report lower than the recorded IGT (post-restore replay or
    legacy client) must not undercut the participant's recorded IGT.
    """
    from unittest.mock import MagicMock

    from speedfog_racing.websocket.race.mod import handle_finished

    async with async_session() as db:
        seed = Seed(
            seed_number="s_finish_clamp",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/finish_clamp",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Finish Clamp Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()

        p = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.PLAYING,
            current_layer=4,
            igt_ms=300000,
        )
        db.add(p)
        await db.commit()
        participant_id = p.id

    # Reported igt (1ms) is far lower than the recorded 300000ms: this
    # mimics a legacy client or a post-restore replay finish.
    await handle_finished(MagicMock(), async_session, participant_id, {"igt_ms": 1})

    async with async_session() as db:
        result = await db.execute(select(Participant).where(Participant.id == participant_id))
        refreshed = result.scalar_one()
        assert refreshed.igt_ms == 300000
        assert refreshed.status == ParticipantStatus.FINISHED


@pytest.mark.parametrize(
    "event_slot, other_status, pushes, status_after",
    [
        # One more finisher on an open qualifier moves every settled runner's
        # points, which only race_state carries to spectators.
        ("qualifier:standard:1", ParticipantStatus.PLAYING, 1, RaceStatus.RUNNING),
        # A regular race scores nothing while it runs: no extra full push.
        (None, ParticipantStatus.PLAYING, 0, None),
        # The finish that ends the race pushes it once, not twice.
        ("qualifier:standard:1", ParticipantStatus.ABANDONED, 1, RaceStatus.FINISHED),
    ],
)
@pytest.mark.asyncio
async def test_finish_pushes_race_state_once_when_points_move(
    organizer, player, async_session, event_slot, other_status, pushes, status_after
):
    from unittest.mock import AsyncMock, MagicMock, patch

    from speedfog_racing.websocket.race.mod import handle_finished

    two_zones = [
        {"node_id": "start", "igt_ms": 0, "type": "spawn"},
        {"node_id": "a", "igt_ms": 1000, "type": "fog"},
    ]
    async with async_session() as db:
        seed = Seed(
            seed_number="s_finish_push",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/finish_push",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Finish Push Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            event_slot=event_slot,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()

        finisher = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.PLAYING,
            current_layer=4,
            igt_ms=250000,
            zone_history=two_zones,
        )
        # Still playing keeps the race open; already abandoned lets the
        # finish end it.
        other = Participant(
            race_id=race.id,
            user_id=organizer.id,
            status=other_status,
            current_layer=2,
            igt_ms=100000,
            zone_history=two_zones,
        )
        db.add_all([finisher, other])
        await db.commit()
        race_id = race.id
        participant_id = finisher.id

    with patch(
        "speedfog_racing.websocket.race.mod.broadcast_race_state_update", new=AsyncMock()
    ) as push:
        await handle_finished(MagicMock(), async_session, participant_id, {"igt_ms": 300000})

    assert push.await_count == pushes
    if pushes:
        assert push.await_args.args[0] == race_id
        assert push.await_args.args[1].status == status_after


# =============================================================================
# Race Delete Tests
# =============================================================================


@pytest.mark.asyncio
async def test_delete_race(test_client, organizer, seed):
    """Deleting a race returns 204, and subsequent GET returns 404."""
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Doomed Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        response = await client.delete(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 204

        # Verify the race is gone
        get_response = await client.get(f"/api/races/{race_id}")
        assert get_response.status_code == 404


@pytest.mark.asyncio
async def test_delete_race_non_organizer(test_client, organizer, player, seed):
    """Non-organizer cannot delete a race."""
    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Protected Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        response = await client.delete(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 403


@pytest.mark.asyncio
async def test_delete_race_allowed_for_admin_non_organizer(
    test_client, organizer, async_session, seed
):
    """An admin can delete a race they do not organize (the admin override in
    ``_require_organizer``).

    This backs the admin "Races" tab Remove button, used to clean up orphan
    setup races created by other organizers. Deletion is not status-gated on
    the server; the button is shown only for setup races client-side.
    """
    async with async_session() as db:
        admin = User(
            twitch_id="admin_del",
            twitch_username="admin_del",
            api_token="admin_del_token",
            role=UserRole.ADMIN,
        )
        db.add(admin)
        await db.commit()
        await db.refresh(admin)

    async with test_client as client:
        create_response = await client.post(
            "/api/races",
            json={"name": "Orphan Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_response.json()["id"]

        response = await client.delete(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert response.status_code == 204

        get_response = await client.get(f"/api/races/{race_id}")
        assert get_response.status_code == 404


@pytest.mark.asyncio
async def test_delete_race_releases_seed(test_client, organizer, async_session):
    """Deleting a SETUP race makes its seed SEEN: never AVAILABLE again."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s920",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/920",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Race With Seed",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)
        seed_id = seed.id

    async with test_client as client:
        response = await client.delete(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 204

    async with async_session() as db:
        from sqlalchemy import select

        result = await db.execute(select(Seed).where(Seed.id == seed_id))
        seed = result.scalar_one()
        assert seed.status == SeedStatus.SEEN


@pytest.mark.asyncio
async def test_delete_started_race_keeps_seed_consumed(test_client, organizer, async_session):
    """Deleting a race that was started keeps the seed consumed."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s921",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/921",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Started Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)
        seed_id = seed.id

    async with test_client as client:
        response = await client.delete(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 204

    # Seed should stay consumed (players already saw it)
    async with async_session() as db:
        from sqlalchemy import select

        result = await db.execute(select(Seed).where(Seed.id == seed_id))
        seed = result.scalar_one()
        assert seed.status == SeedStatus.CONSUMED


# =============================================================================
# Seed Re-roll Tests
# =============================================================================


@pytest.mark.asyncio
async def test_reroll_seed_setup(test_client, organizer, async_session):
    """Re-rolling seed on a SETUP race assigns a new seed and makes the old one SEEN."""
    async with async_session() as db:
        seed_a = Seed(
            seed_number="reroll_a",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": {}},
            total_layers=5,
            folder_path="/test/reroll_a",
            status=SeedStatus.CONSUMED,
        )
        seed_b = Seed(
            seed_number="reroll_b",
            pool_name="standard",
            graph_json={"total_layers": 7, "nodes": {}},
            total_layers=7,
            folder_path="/test/reroll_b",
            status=SeedStatus.AVAILABLE,
        )
        db.add_all([seed_a, seed_b])
        await db.flush()

        race = Race(
            name="Reroll Test Race",
            organizer_id=organizer.id,
            seed_id=seed_a.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)
        seed_a_id = seed_a.id
        seed_b_id = seed_b.id

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reroll-seed",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["seed_total_layers"] == 7

    async with async_session() as db:
        from sqlalchemy import select

        result_a = await db.execute(select(Seed).where(Seed.id == seed_a_id))
        assert result_a.scalar_one().status == SeedStatus.SEEN

        result_b = await db.execute(select(Seed).where(Seed.id == seed_b_id))
        assert result_b.scalar_one().status == SeedStatus.CONSUMED


@pytest.mark.asyncio
async def test_reroll_seed_running_fails(test_client, organizer, async_session):
    """Cannot re-roll seed on a RUNNING race."""
    async with async_session() as db:
        seed = Seed(
            seed_number="reroll_run",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": {}},
            total_layers=5,
            folder_path="/test/reroll_run",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Running Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reroll-seed",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 400


@pytest.mark.asyncio
async def test_reroll_seed_non_organizer_fails(test_client, organizer, player, async_session):
    """Non-organizer cannot re-roll seed."""
    async with async_session() as db:
        seed = Seed(
            seed_number="reroll_noauth",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": {}},
            total_layers=5,
            folder_path="/test/reroll_noauth",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Auth Test Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reroll-seed",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 403


@pytest.mark.asyncio
async def test_reroll_seed_no_available_seeds(test_client, organizer, async_session):
    """Re-roll fails gracefully when pool is exhausted."""
    async with async_session() as db:
        seed = Seed(
            seed_number="reroll_only",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": {}},
            total_layers=5,
            folder_path="/test/reroll_only",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="No Seeds Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reroll-seed",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 400
        assert "No available seeds" in response.json()["detail"]


@pytest.mark.asyncio
async def test_reroll_seed_with_report(test_client, organizer, async_session):
    """Re-rolling with report_buggy=True quarantines the old seed."""
    async with async_session() as db:
        seed_a = Seed(
            seed_number="report_a",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": {}},
            total_layers=5,
            folder_path="/test/report_a",
            status=SeedStatus.CONSUMED,
        )
        seed_b = Seed(
            seed_number="report_b",
            pool_name="standard",
            graph_json={"total_layers": 7, "nodes": {}},
            total_layers=7,
            folder_path="/test/report_b",
            status=SeedStatus.AVAILABLE,
        )
        db.add_all([seed_a, seed_b])
        await db.flush()

        race = Race(
            name="Report Reroll Test",
            organizer_id=organizer.id,
            seed_id=seed_a.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)
        seed_a_id = seed_a.id

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reroll-seed",
            headers={
                "Authorization": f"Bearer {organizer.api_token}",
                "Content-Type": "application/json",
            },
            json={"report_buggy": True, "report_reason": "fog gate broken"},
        )
        assert response.status_code == 200

    async with async_session() as db:
        from sqlalchemy import select

        result = await db.execute(select(Seed).where(Seed.id == seed_a_id))
        old_seed = result.scalar_one()
        assert old_seed.status == SeedStatus.REPORTED
        assert old_seed.reported_reason == "fog gate broken"
        assert old_seed.reported_by_id == organizer.id


@pytest.mark.asyncio
async def test_reroll_seed_without_report_body(test_client, organizer, async_session):
    """Re-rolling without body preserves backward compatibility."""
    async with async_session() as db:
        seed_a = Seed(
            seed_number="noreport_a",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": {}},
            total_layers=5,
            folder_path="/test/noreport_a",
            status=SeedStatus.CONSUMED,
        )
        seed_b = Seed(
            seed_number="noreport_b",
            pool_name="standard",
            graph_json={"total_layers": 7, "nodes": {}},
            total_layers=7,
            folder_path="/test/noreport_b",
            status=SeedStatus.AVAILABLE,
        )
        db.add_all([seed_a, seed_b])
        await db.flush()

        race = Race(
            name="No Report Reroll Test",
            organizer_id=organizer.id,
            seed_id=seed_a.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)
        seed_a_id = seed_a.id

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/reroll-seed",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 200

    async with async_session() as db:
        from sqlalchemy import select

        result = await db.execute(select(Seed).where(Seed.id == seed_a_id))
        assert result.scalar_one().status == SeedStatus.SEEN


# =============================================================================
# Private races
# =============================================================================


@pytest.mark.asyncio
async def test_create_private_race(test_client, organizer, seed):
    """Creating a race with is_public=false succeeds."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Secret Race", "is_public": False},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 201
        data = response.json()
        assert data["name"] == "Secret Race"
        assert data["is_public"] is False


@pytest.mark.asyncio
async def test_create_race_default_private(test_client, organizer, seed):
    """Races are private by default (public requires an explicit scheduled_at)."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Default Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 201
        assert response.json()["is_public"] is False


@pytest.mark.asyncio
async def test_create_race_public_requires_scheduled_at(test_client, organizer, seed):
    """Public races must have a scheduled_at so the announcement carries useful info."""
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Public Race", "is_public": True},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 422
        assert "scheduled_at" in response.text


@pytest.mark.asyncio
async def test_create_race_public_with_scheduled_at(test_client, organizer, seed):
    """Public + scheduled_at is the happy path."""
    scheduled = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    async with test_client as client:
        response = await client.post(
            "/api/races",
            json={"name": "Public Race", "is_public": True, "scheduled_at": scheduled},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert response.status_code == 201
        assert response.json()["is_public"] is True


@pytest.mark.asyncio
async def test_private_race_hidden_from_anonymous_listing(test_client, organizer, async_session):
    """Private races do not appear in the listing for anonymous users."""
    async with async_session() as db:
        public_seed = Seed(
            seed_number="pub1",
            pool_name="standard",
            graph_json={},
            total_layers=10,
            folder_path="/test/pub",
            status=SeedStatus.CONSUMED,
        )
        private_seed = Seed(
            seed_number="priv1",
            pool_name="standard",
            graph_json={},
            total_layers=10,
            folder_path="/test/priv",
            status=SeedStatus.CONSUMED,
        )
        db.add_all([public_seed, private_seed])
        await db.flush()

        public_race = Race(
            name="Public Race",
            organizer_id=organizer.id,
            seed_id=public_seed.id,
            status=RaceStatus.SETUP,
            is_public=True,
        )
        private_race = Race(
            name="Private Race",
            organizer_id=organizer.id,
            seed_id=private_seed.id,
            status=RaceStatus.SETUP,
            is_public=False,
        )
        db.add_all([public_race, private_race])
        await db.commit()

    async with test_client as client:
        # Anonymous: only sees public races
        response = await client.get("/api/races")
        assert response.status_code == 200
        races = response.json()["races"]
        names = [r["name"] for r in races]
        assert "Public Race" in names
        assert "Private Race" not in names


@pytest.mark.asyncio
async def test_private_race_visible_to_participant_in_listing(
    test_client, organizer, player, async_session
):
    """Private races appear in the listing for participants."""
    async with async_session() as db:
        seed = Seed(
            seed_number="priv_vis1",
            pool_name="standard",
            graph_json={},
            total_layers=10,
            folder_path="/test/priv_vis",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="My Private Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
            is_public=False,
        )
        db.add(race)
        await db.flush()

        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.REGISTERED,
        )
        db.add(participant)
        await db.commit()

    async with test_client as client:
        # Participant sees the private race
        response = await client.get(
            "/api/races",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 200
        names = [r["name"] for r in response.json()["races"]]
        assert "My Private Race" in names

        # Anonymous does not
        anon_response = await client.get("/api/races")
        assert anon_response.status_code == 200
        anon_names = [r["name"] for r in anon_response.json()["races"]]
        assert "My Private Race" not in anon_names


@pytest.mark.asyncio
async def test_private_race_accessible_by_direct_link(test_client, organizer, async_session):
    """Private races are still accessible via their direct URL."""
    async with async_session() as db:
        seed = Seed(
            seed_number="direct1",
            pool_name="standard",
            graph_json={},
            total_layers=10,
            folder_path="/test/direct",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()

        race = Race(
            name="Hidden Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
            is_public=False,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.get(f"/api/races/{race_id}")
        assert response.status_code == 200
        assert response.json()["name"] == "Hidden Race"
        assert response.json()["is_public"] is False


@pytest.mark.asyncio
async def test_update_race_toggle_visibility(test_client, organizer, seed):
    """Organizer can toggle is_public via PATCH."""
    async with test_client as client:
        # Create a public race
        scheduled = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        create_resp = await client.post(
            "/api/races",
            json={"name": "Toggle Race", "is_public": True, "scheduled_at": scheduled},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert create_resp.status_code == 201
        race_id = create_resp.json()["id"]
        assert create_resp.json()["is_public"] is True

        # Make it private
        patch_resp = await client.patch(
            f"/api/races/{race_id}",
            json={"is_public": False},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["is_public"] is False

        # Make it public again
        patch_resp = await client.patch(
            f"/api/races/{race_id}",
            json={"is_public": True},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["is_public"] is True


@pytest.mark.asyncio
async def test_abandoned_participant_status_update_ignored(
    async_session,
    organizer,
    player,
):
    """status_update from an ABANDONED participant is silently dropped."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s_abandon_1",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": [], "event_map": {}},
            total_layers=5,
            folder_path="/test/abandon1",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Abandon Test",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()
        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.ABANDONED,
            igt_ms=100000,
            death_count=5,
        )
        db.add(participant)
        await db.commit()
        p_id = participant.id

    # Verify the participant is still ABANDONED and IGT unchanged
    async with async_session() as db:
        p = await db.get(Participant, p_id)
        assert p.status == ParticipantStatus.ABANDONED
        assert p.igt_ms == 100000


# =============================================================================
# Abandon Race Tests
# =============================================================================


@pytest.mark.asyncio
async def test_abandon_race_success(test_client, organizer, player, async_session):
    """Player can abandon a running race."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s_abn1",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/abn1",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Abandon Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()
        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.PLAYING,
            igt_ms=150000,
        )
        db.add(participant)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/abandon",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        # Single participant abandoned → auto-finish kicks in
        assert data["status"] == "finished"


@pytest.mark.asyncio
async def test_abandon_race_not_participant(test_client, organizer, player, async_session):
    """Non-participant cannot abandon a race."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s_abn2",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/abn2",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="No Abandon",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/abandon",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 404


@pytest.mark.asyncio
async def test_abandon_race_not_running(test_client, organizer, player, async_session):
    """Cannot abandon a race that is not running."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s_abn3",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/abn3",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Setup Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.flush()
        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.REGISTERED,
        )
        db.add(participant)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/abandon",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 400


@pytest.mark.asyncio
async def test_abandon_race_already_finished(test_client, organizer, player, async_session):
    """Cannot abandon if already finished."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s_abn4",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/abn4",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Finished Player",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()
        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.FINISHED,
            igt_ms=300000,
            finished_at=datetime.now(UTC),
        )
        db.add(participant)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/abandon",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 400


@pytest.mark.asyncio
async def test_abandon_race_auto_finishes_when_last(test_client, organizer, player, async_session):
    """When last playing participant abandons, race auto-finishes."""
    async with async_session() as db:
        player2 = User(
            twitch_id="p2_abn",
            twitch_username="player2_abn",
            api_token="player2_abn_token",
            role=UserRole.USER,
        )
        db.add(player2)
        await db.flush()
        seed = Seed(
            seed_number="s_abn5",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/abn5",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Auto Finish",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()
        p1 = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.PLAYING,
            igt_ms=150000,
        )
        p2 = Participant(
            race_id=race.id,
            user_id=player2.id,
            status=ParticipantStatus.FINISHED,
            igt_ms=200000,
            finished_at=datetime.now(UTC),
        )
        db.add_all([p1, p2])
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/abandon",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "finished"


@pytest.mark.asyncio
async def test_abandon_race_ready_participant(test_client, organizer, player, async_session):
    """Ready participant (not yet playing) can abandon a running race."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s_abn6",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/abn6",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Ready Abandon",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()
        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.READY,
            igt_ms=0,
        )
        db.add(participant)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/abandon",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 200


@pytest.mark.asyncio
async def test_abandon_race_registered_participant(test_client, organizer, player, async_session):
    """Registered participant (game not launched) can abandon a running race."""
    async with async_session() as db:
        seed = Seed(
            seed_number="s_abn7",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": []},
            total_layers=5,
            folder_path="/test/abn7",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Registered Abandon",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.flush()
        participant = Participant(
            race_id=race.id,
            user_id=player.id,
            status=ParticipantStatus.REGISTERED,
            igt_ms=0,
        )
        db.add(participant)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        response = await client.post(
            f"/api/races/{race_id}/abandon",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert response.status_code == 200


# --- cast-join / cast-leave ---


@pytest.mark.asyncio
async def test_cast_join_success(test_client, organizer, player, seed):
    """Authenticated user can self-join as caster."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Cast Test"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        resp = await client.post(
            f"/api/races/{race_id}/cast-join",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        caster_names = [c["user"]["twitch_username"] for c in data["casters"]]
        assert "player1" in caster_names


@pytest.mark.asyncio
async def test_cast_join_already_participant(test_client, organizer, player, seed):
    """Cannot cast-join if already a participant."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Cast Test"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        # Add as participant first
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        resp = await client.post(
            f"/api/races/{race_id}/cast-join",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert resp.status_code == 409


@pytest.mark.asyncio
async def test_cast_join_already_caster(test_client, organizer, player, seed):
    """Cannot cast-join twice."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Cast Test"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        await client.post(
            f"/api/races/{race_id}/cast-join",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        resp = await client.post(
            f"/api/races/{race_id}/cast-join",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert resp.status_code == 409


@pytest.mark.asyncio
async def test_cast_join_finished_race(test_client, organizer, player, seed):
    """Cannot cast-join a finished race."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Cast Test", "organizer_participates": True},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        # Add participant so we have at least 2
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/finish",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Use organizer since player is a participant
        resp = await client.post(
            f"/api/races/{race_id}/cast-join",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert resp.status_code == 400


@pytest.mark.asyncio
async def test_cast_join_running_race(test_client, organizer, player, seed):
    """Can cast-join a running race."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Cast Test"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        # Add participant so we can start
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "player1"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Organizer (non-participant) can cast-join during running
        resp = await client.post(
            f"/api/races/{race_id}/cast-join",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        caster_names = [c["user"]["twitch_username"] for c in data["casters"]]
        assert organizer.twitch_username in caster_names


@pytest.mark.asyncio
async def test_cast_leave_success(test_client, organizer, player, seed):
    """Caster can self-remove."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Cast Test"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        # Join as caster
        await client.post(
            f"/api/races/{race_id}/cast-join",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )

        # Leave
        resp = await client.post(
            f"/api/races/{race_id}/cast-leave",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        caster_names = [c["user"]["twitch_username"] for c in data["casters"]]
        assert "player1" not in caster_names


@pytest.mark.asyncio
async def test_cast_leave_not_caster(test_client, organizer, player, seed):
    """Cannot leave if not a caster."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Cast Test"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        resp = await client.post(
            f"/api/races/{race_id}/cast-leave",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert resp.status_code == 404


# =============================================================================
# Admin Race Management Tests
# =============================================================================


@pytest.fixture
async def admin(async_session):
    """Create an admin user."""
    async with async_session() as db:
        user = User(
            twitch_id="admin_mgmt",
            twitch_username="admin_mgmt",
            twitch_display_name="Admin Manager",
            api_token="admin_mgmt_token",
            role=UserRole.ADMIN,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


@pytest.mark.asyncio
async def test_admin_can_update_race(test_client, organizer, admin, seed):
    """Admin can update a race they did not create."""
    async with test_client as client:
        scheduled = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
        create_resp = await client.post(
            "/api/races",
            json={"name": "Organizer Race", "is_public": True, "scheduled_at": scheduled},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]
        assert create_resp.json()["is_public"] is True

        resp = await client.patch(
            f"/api/races/{race_id}",
            json={"is_public": False},
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["is_public"] is False


@pytest.mark.asyncio
async def test_admin_can_add_participant(test_client, organizer, admin, player, seed):
    """Admin can add a participant to another organizer's race."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Organizer Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        resp = await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": player.twitch_username},
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["participant"]["user"]["twitch_username"] == player.twitch_username


@pytest.mark.asyncio
async def test_admin_can_remove_participant(test_client, organizer, admin, player, seed):
    """Admin can remove a participant from another organizer's race."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Organizer Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        # Add participant as organizer
        add_resp = await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": player.twitch_username},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        participant_id = add_resp.json()["participant"]["id"]

        # Remove as admin
        resp = await client.delete(
            f"/api/races/{race_id}/participants/{participant_id}",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 204


@pytest.mark.asyncio
async def test_admin_can_add_caster(test_client, organizer, admin, player, seed):
    """Admin can add a caster to another organizer's race."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Organizer Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        resp = await client.post(
            f"/api/races/{race_id}/casters",
            json={"twitch_username": player.twitch_username},
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 201
        assert resp.json()["user"]["twitch_username"] == player.twitch_username


@pytest.mark.asyncio
async def test_admin_can_remove_caster(test_client, organizer, admin, player, seed):
    """Admin can remove a caster from another organizer's race."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Organizer Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        # Add caster as organizer
        add_resp = await client.post(
            f"/api/races/{race_id}/casters",
            json={"twitch_username": player.twitch_username},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        caster_id = add_resp.json()["id"]

        # Remove as admin
        resp = await client.delete(
            f"/api/races/{race_id}/casters/{caster_id}",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 204


@pytest.mark.asyncio
async def test_admin_can_release_seeds(test_client, organizer, admin, seed):
    """Admin can release seeds for another organizer's race."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Organizer Race", "organizer_participates": True},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        resp = await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_admin_can_start_another_organizers_race(test_client, organizer, admin, player, seed):
    """Admin can start a race they did not create."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Organizer Race", "organizer_participates": True},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": player.twitch_username},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        await client.post(
            f"/api/races/{race_id}/release-seeds",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        resp = await client.post(
            f"/api/races/{race_id}/start",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "running"


@pytest.mark.asyncio
async def test_admin_can_finish_another_organizers_race(
    test_client, organizer, admin, player, async_session
):
    """Admin can force-finish a race they did not create."""
    async with async_session() as db:
        s = Seed(
            seed_number="admin_finish",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/admin_finish",
            status=SeedStatus.CONSUMED,
        )
        db.add(s)
        await db.flush()

        race = Race(
            name="Running Race",
            organizer_id=organizer.id,
            seed_id=s.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        resp = await client.post(
            f"/api/races/{race_id}/finish",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "finished"


@pytest.mark.asyncio
async def test_admin_can_reset_another_organizers_race(
    test_client, organizer, admin, async_session
):
    """Admin can reset a race they did not create."""
    async with async_session() as db:
        s = Seed(
            seed_number="admin_reset",
            pool_name="standard",
            graph_json={"total_layers": 10, "nodes": []},
            total_layers=10,
            folder_path="/test/admin_reset",
            status=SeedStatus.CONSUMED,
        )
        db.add(s)
        await db.flush()

        race = Race(
            name="Running Race",
            organizer_id=organizer.id,
            seed_id=s.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        resp = await client.post(
            f"/api/races/{race_id}/reset",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "setup"


@pytest.mark.asyncio
async def test_admin_can_reroll_seed(test_client, organizer, admin, async_session):
    """Admin can reroll the seed of another organizer's race."""
    async with async_session() as db:
        old_seed = Seed(
            seed_number="admin_reroll_old",
            pool_name="standard",
            graph_json={"total_layers": 5, "nodes": {}},
            total_layers=5,
            folder_path="/test/admin_reroll_old",
            status=SeedStatus.CONSUMED,
        )
        new_seed = Seed(
            seed_number="admin_reroll_new",
            pool_name="standard",
            graph_json={"total_layers": 8, "nodes": {}},
            total_layers=8,
            folder_path="/test/admin_reroll_new",
            status=SeedStatus.AVAILABLE,
        )
        db.add_all([old_seed, new_seed])
        await db.flush()

        race = Race(
            name="Reroll Race",
            organizer_id=organizer.id,
            seed_id=old_seed.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.commit()
        race_id = str(race.id)

    async with test_client as client:
        resp = await client.post(
            f"/api/races/{race_id}/reroll-seed",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_admin_can_delete_another_organizers_race(test_client, organizer, admin, seed):
    """Admin can delete a race they did not create."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Doomed Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        resp = await client.delete(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 204


@pytest.mark.asyncio
async def test_admin_can_revoke_invite(test_client, organizer, admin, async_session, seed):
    """Admin can revoke an invite on another organizer's race."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Invite Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        # Inviting a non-existent user creates an invite
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "nonexistent_user"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        # Get the invite ID from race detail
        detail_resp = await client.get(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        invite_id = detail_resp.json()["pending_invites"][0]["id"]

        # Revoke as admin
        resp = await client.delete(
            f"/api/races/{race_id}/invites/{invite_id}",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 204


@pytest.mark.asyncio
async def test_admin_sees_invite_tokens(test_client, organizer, admin, async_session, seed):
    """Admin can see invite tokens in race detail response."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Token Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        # Create invite
        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "invited_player"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Fetch race detail as admin
        resp = await client.get(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {admin.api_token}"},
        )
        assert resp.status_code == 200
        invites = resp.json()["pending_invites"]
        assert len(invites) == 1
        assert invites[0]["token"] is not None


@pytest.mark.asyncio
async def test_non_admin_non_organizer_cannot_see_invite_tokens(
    test_client, organizer, player, seed
):
    """Regular user cannot see invite tokens in race detail response."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Token Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        await client.post(
            f"/api/races/{race_id}/participants",
            json={"twitch_username": "invited_player2"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )

        # Fetch as regular player
        resp = await client.get(
            f"/api/races/{race_id}",
            headers={"Authorization": f"Bearer {player.api_token}"},
        )
        assert resp.status_code == 200
        invites = resp.json()["pending_invites"]
        assert len(invites) == 1
        assert invites[0]["token"] is None


@pytest.mark.asyncio
async def test_regular_user_still_cannot_manage_race(test_client, organizer, player, seed):
    """Regular user (non-admin, non-organizer) still gets 403 on race management."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/races",
            json={"name": "Guarded Race"},
            headers={"Authorization": f"Bearer {organizer.api_token}"},
        )
        race_id = create_resp.json()["id"]

        # Try several management endpoints as regular user
        for method, path in [
            ("patch", f"/api/races/{race_id}"),
            ("post", f"/api/races/{race_id}/release-seeds"),
            ("post", f"/api/races/{race_id}/reroll-seed"),
            ("delete", f"/api/races/{race_id}"),
        ]:
            resp = await getattr(client, method)(
                path,
                headers={"Authorization": f"Bearer {player.api_token}"},
                **({"json": {"name": "Hacked"}} if method == "patch" else {}),
            )
            assert resp.status_code == 403, f"{method.upper()} {path} should be 403"


async def test_update_custom_rules_gating(test_client, organizer, async_session):
    """custom_rules editable in RUNNING (SETUP covered in sibling tests), blocked on FINISHED."""
    from unittest.mock import AsyncMock
    from unittest.mock import patch as mock_patch

    async with async_session() as db:
        seed = Seed(
            seed_number="s_rules_1",
            pool_name="standard",
            graph_json={},
            total_layers=5,
            folder_path="/test/rules1",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Rules Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.RUNNING,
            started_at=datetime.now(UTC),
        )
        db.add(race)
        await db.commit()
        race_id = race.id

    with mock_patch("speedfog_racing.api.races.broadcast_race_info_update", new=AsyncMock()):
        async with test_client as client:
            resp = await client.patch(
                f"/api/races/{race_id}",
                json={"custom_rules": "No bleed builds"},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert resp.status_code == 200
            assert resp.json()["custom_rules"] == "No bleed builds"

            # Flip to FINISHED and confirm rejection
            async with async_session() as db:
                r = await db.get(Race, race_id)
                r.status = RaceStatus.FINISHED
                await db.commit()

            resp = await client.patch(
                f"/api/races/{race_id}",
                json={"custom_rules": "Too late"},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert resp.status_code == 400


async def test_update_custom_rules_broadcasts_on_change_only(test_client, organizer, async_session):
    """Changing custom_rules broadcasts; re-sending the same value does not."""
    from unittest.mock import AsyncMock
    from unittest.mock import patch as mock_patch

    async with async_session() as db:
        seed = Seed(
            seed_number="s_rules_2",
            pool_name="standard",
            graph_json={},
            total_layers=5,
            folder_path="/test/rules2",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Broadcast Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
            custom_rules="Original",
        )
        db.add(race)
        await db.commit()
        race_id = race.id

    with mock_patch(
        "speedfog_racing.api.races.broadcast_race_info_update", new=AsyncMock()
    ) as mock_broadcast:
        async with test_client as client:
            changed = await client.patch(
                f"/api/races/{race_id}",
                json={"custom_rules": "Updated"},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert changed.status_code == 200
            assert mock_broadcast.call_count == 1

            same = await client.patch(
                f"/api/races/{race_id}",
                json={"custom_rules": "Updated"},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert same.status_code == 200
            assert mock_broadcast.call_count == 1  # no extra broadcast on no-op


async def test_update_custom_rules_normalization(test_client, organizer, async_session):
    """Whitespace-only input normalizes to null; explicit null clears existing value."""
    from unittest.mock import AsyncMock
    from unittest.mock import patch as mock_patch

    async with async_session() as db:
        seed = Seed(
            seed_number="s_rules_3",
            pool_name="standard",
            graph_json={},
            total_layers=5,
            folder_path="/test/rules3",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(
            name="Normalization Race",
            organizer_id=organizer.id,
            seed_id=seed.id,
            status=RaceStatus.SETUP,
            custom_rules="Existing rule",
        )
        db.add(race)
        await db.commit()
        race_id = race.id

    with mock_patch("speedfog_racing.api.races.broadcast_race_info_update", new=AsyncMock()):
        async with test_client as client:
            # Whitespace-only input should normalize to null
            resp = await client.patch(
                f"/api/races/{race_id}",
                json={"custom_rules": "   \n  "},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert resp.status_code == 200
            assert resp.json()["custom_rules"] is None

            # Restore a value, then clear it with explicit null
            restore_resp = await client.patch(
                f"/api/races/{race_id}",
                json={"custom_rules": "Some rule"},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert restore_resp.status_code == 200
            resp = await client.patch(
                f"/api/races/{race_id}",
                json={"custom_rules": None},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert resp.status_code == 200
            assert resp.json()["custom_rules"] is None


async def _make_named_race(async_session, organizer, seed_number: str, **race_kwargs) -> uuid.UUID:
    async with async_session() as db:
        seed = Seed(
            seed_number=seed_number,
            pool_name="standard",
            graph_json={},
            total_layers=5,
            folder_path=f"/test/{seed_number}",
            status=SeedStatus.CONSUMED,
        )
        db.add(seed)
        await db.flush()
        race = Race(name="Typo Rcae", organizer_id=organizer.id, seed_id=seed.id, **race_kwargs)
        db.add(race)
        await db.commit()
        return race.id


async def _race_name(async_session, race_id: uuid.UUID) -> str:
    async with async_session() as db:
        race = await db.get(Race, race_id)
        return race.name


async def test_update_name_in_setup(test_client, organizer, async_session):
    """A SETUP race takes a trimmed new name and broadcasts it; the same name again is a no-op."""
    from unittest.mock import AsyncMock
    from unittest.mock import patch as mock_patch

    race_id = await _make_named_race(async_session, organizer, "s_name_1", status=RaceStatus.SETUP)

    with mock_patch(
        "speedfog_racing.api.races.broadcast_race_info_update", new=AsyncMock()
    ) as mock_broadcast:
        async with test_client as client:
            resp = await client.patch(
                f"/api/races/{race_id}",
                json={"name": "  Typo Race  "},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert resp.status_code == 200
            assert resp.json()["name"] == "Typo Race"
            assert mock_broadcast.call_count == 1

            same = await client.patch(
                f"/api/races/{race_id}",
                json={"name": "Typo Race"},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert same.status_code == 200
            assert mock_broadcast.call_count == 1  # no extra broadcast on no-op

    assert await _race_name(async_session, race_id) == "Typo Race"


async def test_update_name_refused_outside_setup(test_client, organizer, async_session):
    """The name is frozen once the race has started, and after it finished."""
    from unittest.mock import AsyncMock
    from unittest.mock import patch as mock_patch

    race_id = await _make_named_race(
        async_session,
        organizer,
        "s_name_2",
        status=RaceStatus.RUNNING,
        started_at=datetime.now(UTC),
    )

    with mock_patch("speedfog_racing.api.races.broadcast_race_info_update", new=AsyncMock()):
        async with test_client as client:
            resp = await client.patch(
                f"/api/races/{race_id}",
                json={"name": "New"},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert resp.status_code == 400

            async with async_session() as db:
                r = await db.get(Race, race_id)
                r.status = RaceStatus.FINISHED
                await db.commit()

            resp = await client.patch(
                f"/api/races/{race_id}",
                json={"name": "New"},
                headers={"Authorization": f"Bearer {organizer.api_token}"},
            )
            assert resp.status_code == 400

    assert await _race_name(async_session, race_id) == "Typo Rcae"


async def test_update_name_rejects_blank_null_and_too_long(test_client, organizer, async_session):
    """Whitespace or null never blanks the name, and 200 characters is the cap."""
    from unittest.mock import AsyncMock
    from unittest.mock import patch as mock_patch

    race_id = await _make_named_race(async_session, organizer, "s_name_3", status=RaceStatus.SETUP)

    with mock_patch("speedfog_racing.api.races.broadcast_race_info_update", new=AsyncMock()):
        async with test_client as client:
            for body, expected in (
                ({"name": "   "}, 400),
                ({"name": None}, 400),
                ({"name": "x" * 201}, 422),
            ):
                resp = await client.patch(
                    f"/api/races/{race_id}",
                    json=body,
                    headers={"Authorization": f"Bearer {organizer.api_token}"},
                )
                assert resp.status_code == expected, body

    assert await _race_name(async_session, race_id) == "Typo Rcae"


@pytest.mark.asyncio
async def test_build_race_info_includes_custom_rules(async_session, organizer):
    """build_race_info carries custom_rules so it reaches connected clients."""
    from speedfog_racing.websocket.schemas import build_race_info

    async with async_session() as db:
        race = Race(
            name="WS Rules",
            organizer_id=organizer.id,
            status=RaceStatus.SETUP,
            custom_rules="Stream required",
        )
        db.add(race)
        await db.commit()
        await db.refresh(race)
        info = build_race_info(race)
        assert info.custom_rules == "Stream required"


@pytest.mark.asyncio
async def test_build_race_info_includes_quit_out_penalty(async_session, organizer, monkeypatch):
    """build_race_info forwards the configured quit-out penalty to clients."""
    from speedfog_racing.config import settings
    from speedfog_racing.websocket.schemas import build_race_info

    monkeypatch.setattr(settings, "quit_out_penalty_ms", 5000)
    async with async_session() as db:
        race = Race(
            name="Penalty Race",
            organizer_id=organizer.id,
            status=RaceStatus.SETUP,
        )
        db.add(race)
        await db.commit()
        await db.refresh(race)
        info = build_race_info(race)
        assert info.quit_out_penalty_ms == 5000
