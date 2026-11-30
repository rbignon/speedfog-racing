"""Tests for training mode."""

import asyncio
import io
import tempfile
import time
import uuid
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import speedfog_racing.database as db_module
import speedfog_racing.main as main_module
from speedfog_racing.config import settings
from speedfog_racing.database import Base, get_db
from speedfog_racing.main import app
from speedfog_racing.models import (
    PhantomSkinUnlock,
    RunMode,
    Seed,
    SeedStatus,
    TrainingSession,
    TrainingSessionStatus,
    User,
    UserRole,
    generate_token,
)
from speedfog_racing.services.seed_service import _load_pool_config_from_disk
from speedfog_racing.services.training_service import (
    create_training_session,
    get_played_seed_counts,
    get_pool_play_progress,
    get_training_seed,
)


@pytest.fixture(scope="function")
def async_session(tmp_path):
    """Set up a fresh async database for training tests.

    Patches the database module so API routes and WS handlers use the same DB.
    Yields an async_sessionmaker.
    """
    test_engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path}/training.db",
        echo=False,
        poolclass=NullPool,
    )
    test_session_maker = async_sessionmaker(
        test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    # Create tables
    asyncio.run(_create_tables(test_engine))

    # Patch modules
    original_engine = db_module.engine
    original_session_maker = db_module.async_session_maker

    db_module.engine = test_engine
    db_module.async_session_maker = test_session_maker
    main_module.async_session_maker = test_session_maker

    try:
        yield test_session_maker
    finally:
        db_module.engine = original_engine
        db_module.async_session_maker = original_session_maker
        main_module.async_session_maker = original_session_maker

        asyncio.run(test_engine.dispose())


async def _create_tables(engine):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


@pytest.fixture
def sample_graph_json():
    """Minimal graph_json for training tests."""
    return {
        "version": "4.0",
        "total_layers": 10,
        "total_nodes": 20,
        "total_paths": 3,
        "start_node": "limgrave_start",
        "final_boss": "erdtree_boss",
        "event_map": {
            "1040292800": "limgrave_start",
            "1040292801": "stormveil_01",
            "1040292802": "liurnia_01",
        },
        "finish_event": 1040292899,
        "nodes": {
            "limgrave_start": {"type": "start", "layer": 0, "tier": 1, "name": "Limgrave Start"},
            "stormveil_01": {"layer": 1, "tier": 2, "name": "Stormveil"},
            "liurnia_01": {"layer": 2, "tier": 3, "name": "Liurnia"},
        },
        "edges": [
            {"from": "limgrave_start", "to": "stormveil_01"},
            {"from": "stormveil_01", "to": "liurnia_01"},
        ],
    }


@pytest.fixture
async def training_user(async_session):
    """A regular user for training."""
    async with async_session() as db:
        user = User(
            twitch_id="train_user_1",
            twitch_username="trainer",
            api_token=generate_token(),
            role=UserRole.USER,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


TRAINING_POOL_CONFIG = {
    "name": "Standard",
    "type": "training",
    "estimated_duration": "~1h",
    "description": "Training pool",
}


@pytest.fixture
async def training_pool(async_session):
    """A Pool row backing the ``training_standard`` pool used in other fixtures."""
    from speedfog_racing.models import Pool

    async with async_session() as db:
        pool = Pool(name="training_standard", enabled=True, config=TRAINING_POOL_CONFIG)
        db.add(pool)
        await db.commit()
        await db.refresh(pool)
        return pool


@pytest.fixture
async def training_seed(async_session, sample_graph_json, training_pool):
    """A seed in a training pool."""
    async with async_session() as db:
        seed = Seed(
            seed_number="train_001",
            pool_name="training_standard",
            graph_json=sample_graph_json,
            total_layers=10,
            folder_path="/tmp/seed_train_001.zip",
            status=SeedStatus.AVAILABLE,
        )
        db.add(seed)
        await db.commit()
        await db.refresh(seed)
        return seed


@pytest.fixture
def training_zip_path():
    """A real on-disk seed zip for streaming the training pack."""
    with tempfile.TemporaryDirectory() as tmpdir:
        zip_path = Path(tmpdir) / "seed_train_zip.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("speedfog_train/lib/speedfog_racing.dll", "mock dll")
            zf.writestr("speedfog_train/launch_speedfog.bat", "@echo off")
        yield zip_path


@pytest.fixture
async def active_training_session(
    async_session, training_user, training_pool, sample_graph_json, training_zip_path
):
    """An ACTIVE training session whose seed points at a real zip on disk."""
    async with async_session() as db:
        seed = Seed(
            seed_number="train_zip",
            pool_name="training_standard",
            graph_json=sample_graph_json,
            total_layers=10,
            folder_path=str(training_zip_path),
            status=SeedStatus.AVAILABLE,
        )
        db.add(seed)
        await db.flush()
        session = TrainingSession(
            user_id=training_user.id,
            seed_id=seed.id,
            status=TrainingSessionStatus.ACTIVE,
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)
        return session


@pytest.fixture
async def other_training_user(async_session):
    """A second user who does not own the training session."""
    async with async_session() as db:
        user = User(
            twitch_id="train_user_2",
            twitch_username="trainer2",
            api_token=generate_token(),
            role=UserRole.USER,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user


# =============================================================================
# Task 1: Model tests
# =============================================================================


@pytest.mark.asyncio
async def test_create_training_session(async_session, training_user, training_seed):
    """TrainingSession can be created and persisted."""
    async with async_session() as db:
        session = TrainingSession(
            user_id=training_user.id,
            seed_id=training_seed.id,
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)

        assert session.id is not None
        assert session.status == TrainingSessionStatus.ACTIVE
        assert session.mod_token is not None
        assert len(session.mod_token) > 20
        assert session.igt_ms == 0
        assert session.death_count == 0
        assert session.zone_history is None
        assert session.finished_at is None


@pytest.mark.asyncio
async def test_training_session_seed_stays_available(async_session, training_user, training_seed):
    """Creating a training session does NOT consume the seed."""
    async with async_session() as db:
        session = TrainingSession(
            user_id=training_user.id,
            seed_id=training_seed.id,
        )
        db.add(session)
        await db.commit()

        # Reload seed
        result = await db.execute(select(Seed).where(Seed.id == training_seed.id))
        seed = result.scalar_one()
        assert seed.status == SeedStatus.AVAILABLE


# =============================================================================
# Task 3: Pool type filtering tests
# =============================================================================


def test_pool_config_includes_type(tmp_path, monkeypatch):
    """get_pool_config reads the type field from config.toml."""
    pool_dir = tmp_path / "training_standard"
    pool_dir.mkdir()
    (pool_dir / "config.toml").write_text(
        '[display]\ntype = "training"\nestimated_duration = "~1h"\n'
    )
    monkeypatch.setattr(
        "speedfog_racing.services.seed_service.settings",
        type("S", (), {"seeds_pool_dir": str(tmp_path)})(),
    )
    config = _load_pool_config_from_disk("training_standard")
    assert config is not None
    assert config["type"] == "training"


def test_pool_config_starting_items_and_care_package(tmp_path, monkeypatch):
    """get_pool_config builds starting_items with new fields and care_package_items."""
    pool_dir = tmp_path / "test_pool"
    pool_dir.mkdir()
    (pool_dir / "config.toml").write_text(
        '[display]\nestimated_duration = "~1h"\n'
        "[starting_items]\n"
        "academy_key = true\n"
        "gaolupperlevelkey = true\n"
        "gaollowerlevelkey = true\n"
        "lantern = true\n"
        "talisman_pouches = 3\n"
        "golden_seeds = 7\n"
        "sacred_tears = 4\n"
        "starting_runes = 100000\n"
        "larval_tears = 3\n"
        "[care_package]\n"
        "enabled = true\n"
        "weapon_upgrade = 12\n"
        "weapons = 5\n"
        "shields = 2\n"
        "catalysts = 2\n"
        "talismans = 4\n"
        "sorceries = 5\n"
        "incantations = 5\n"
        "head_armor = 2\n"
        "body_armor = 2\n"
        "arm_armor = 2\n"
        "leg_armor = 2\n"
        "crystal_tears = 5\n"
        "ashes_of_war = 3\n"
    )
    monkeypatch.setattr(
        "speedfog_racing.services.seed_service.settings",
        type("S", (), {"seeds_pool_dir": str(tmp_path)})(),
    )
    config = _load_pool_config_from_disk("test_pool")
    assert config is not None

    su = config["starting_upgrades"]
    assert "3 Talisman Pouches" in su
    assert "7 Golden Seeds" in su
    assert "4 Sacred Tears" in su
    assert "3 Larval Tears" in su

    si = config["starting_items"]
    assert "Lantern" in si
    assert "Academy Key" not in si  # anti-softlock keys excluded
    assert "Lamenter's Gaol Keys" in si  # except the gaol pair, which opens a dungeon

    assert config["starting_runes"] == 100000

    cp = config["care_package_items"]
    assert "5 Weapons" in cp
    assert "2 Shields" in cp
    assert "2 Catalysts" in cp
    assert "4 Talismans" in cp
    assert "5 Sorceries" in cp
    assert "5 Incantations" in cp
    assert "5 Crystal Tears" in cp
    assert "3 Ashes of War" in cp
    assert "8 Armor pieces" in cp
    assert config["weapon_upgrade"] == 12


def test_pool_config_singular_items(tmp_path, monkeypatch):
    """Singular forms for talisman pouch and larval tear when count is 1."""
    pool_dir = tmp_path / "test_pool"
    pool_dir.mkdir()
    (pool_dir / "config.toml").write_text(
        '[display]\nestimated_duration = "~30min"\n'
        "[starting_items]\n"
        "talisman_pouches = 1\n"
        "larval_tears = 1\n"
    )
    monkeypatch.setattr(
        "speedfog_racing.services.seed_service.settings",
        type("S", (), {"seeds_pool_dir": str(tmp_path)})(),
    )
    config = _load_pool_config_from_disk("test_pool")
    assert config is not None
    su = config["starting_upgrades"]
    assert "1 Talisman Pouch" in su
    assert "1 Larval Tear" in su


def test_pool_config_single_gaol_key(tmp_path, monkeypatch):
    """A pool granting only one gaol key names that key instead of the pair."""
    pool_dir = tmp_path / "test_pool"
    pool_dir.mkdir()
    (pool_dir / "config.toml").write_text(
        "[starting_items]\ngaolupperlevelkey = true\ngaollowerlevelkey = false\n"
    )
    monkeypatch.setattr(
        "speedfog_racing.services.seed_service.settings",
        type("S", (), {"seeds_pool_dir": str(tmp_path)})(),
    )
    config = _load_pool_config_from_disk("test_pool")
    assert config is not None
    assert config["starting_items"] == ["Lamenter's Gaol Upper Level Key"]


def test_pool_config_defaults_to_race(tmp_path, monkeypatch):
    """Pools without type field default to 'race'."""
    pool_dir = tmp_path / "standard"
    pool_dir.mkdir()
    (pool_dir / "config.toml").write_text('[display]\nestimated_duration = "~1h"\n')
    monkeypatch.setattr(
        "speedfog_racing.services.seed_service.settings",
        type("S", (), {"seeds_pool_dir": str(tmp_path)})(),
    )
    config = _load_pool_config_from_disk("standard")
    assert config is not None
    assert config["type"] == "race"


# =============================================================================
# Task 4: Training service tests
# =============================================================================


@pytest.mark.asyncio
async def test_get_training_seed_excludes_played(async_session, training_user, training_seed):
    """get_training_seed skips seeds already played by the user."""
    async with async_session() as db:
        # First pick should work
        seed = await get_training_seed(db, "training_standard", training_user.id)
        assert seed is not None
        assert seed.id == training_seed.id

        # Create a session for this seed
        session = TrainingSession(
            user_id=training_user.id,
            seed_id=training_seed.id,
        )
        db.add(session)
        await db.commit()

    async with async_session() as db:
        # Second pick should return None (only seed is already played)
        seed = await get_training_seed(db, "training_standard", training_user.id, allow_reset=False)
        assert seed is None


@pytest.mark.asyncio
async def test_get_training_seed_resets_when_exhausted(async_session, training_user, training_seed):
    """When all seeds are played, reset and pick from all."""
    async with async_session() as db:
        session = TrainingSession(
            user_id=training_user.id,
            seed_id=training_seed.id,
        )
        db.add(session)
        await db.commit()

    async with async_session() as db:
        seed = await get_training_seed(db, "training_standard", training_user.id, allow_reset=True)
        assert seed is not None
        assert seed.id == training_seed.id


@pytest.mark.asyncio
async def test_create_training_session_service(async_session, training_user, training_seed):
    """create_training_session creates a session and returns it with seed loaded."""
    async with async_session() as db:
        session = await create_training_session(db, training_user.id, "training_standard")
        assert session.status == TrainingSessionStatus.ACTIVE
        assert session.seed_id == training_seed.id
        assert session.user_id == training_user.id


@pytest.mark.asyncio
async def test_get_played_seed_counts_empty(async_session, training_user):
    """No sessions → empty counts."""
    async with async_session() as db:
        counts = await get_played_seed_counts(db, training_user.id)
        assert counts == {}


@pytest.mark.asyncio
async def test_get_played_seed_counts_one_pool(async_session, training_user, training_seed):
    """One session → count 1 for that pool."""
    async with async_session() as db:
        db.add(TrainingSession(user_id=training_user.id, seed_id=training_seed.id))
        await db.commit()

    async with async_session() as db:
        counts = await get_played_seed_counts(db, training_user.id)
        assert counts == {"training_standard": 1}


@pytest.mark.asyncio
async def test_get_played_seed_counts_distinct(async_session, training_user, training_seed):
    """Two sessions on same seed → still count 1."""
    async with async_session() as db:
        db.add(TrainingSession(user_id=training_user.id, seed_id=training_seed.id))
        db.add(TrainingSession(user_id=training_user.id, seed_id=training_seed.id))
        await db.commit()

    async with async_session() as db:
        counts = await get_played_seed_counts(db, training_user.id)
        assert counts == {"training_standard": 1}


@pytest.mark.asyncio
async def test_get_played_seed_counts_excludes_discarded(
    async_session, training_user, training_seed
):
    """Discarded seeds are excluded from the played count."""
    # Play the seed
    async with async_session() as db:
        db.add(TrainingSession(user_id=training_user.id, seed_id=training_seed.id))
        await db.commit()

    # Verify it's counted
    async with async_session() as db:
        counts = await get_played_seed_counts(db, training_user.id)
        assert counts == {"training_standard": 1}

    # Discard the seed
    async with async_session() as db:
        from sqlalchemy import update

        await db.execute(
            update(Seed).where(Seed.id == training_seed.id).values(status=SeedStatus.DISCARDED)
        )
        await db.commit()

    # Verify it's no longer counted
    async with async_session() as db:
        counts = await get_played_seed_counts(db, training_user.id)
        assert counts == {}


@pytest.mark.asyncio
async def test_get_played_seed_counts_multiple_pools(
    async_session, training_user, sample_graph_json
):
    """Seeds across multiple pools are counted separately."""
    async with async_session() as db:
        seed_a = Seed(
            seed_number="a_001",
            pool_name="training_standard",
            graph_json=sample_graph_json,
            total_layers=10,
            folder_path="/tmp/a.zip",
            status=SeedStatus.AVAILABLE,
        )
        seed_b = Seed(
            seed_number="b_001",
            pool_name="training_sprint",
            graph_json=sample_graph_json,
            total_layers=5,
            folder_path="/tmp/b.zip",
            status=SeedStatus.AVAILABLE,
        )
        db.add_all([seed_a, seed_b])
        await db.flush()
        db.add(TrainingSession(user_id=training_user.id, seed_id=seed_a.id))
        db.add(TrainingSession(user_id=training_user.id, seed_id=seed_b.id))
        await db.commit()

    async with async_session() as db:
        counts = await get_played_seed_counts(db, training_user.id)
        assert counts == {"training_standard": 1, "training_sprint": 1}


@pytest.mark.asyncio
async def test_get_pool_play_progress(async_session, sample_graph_json):
    """Per pool: the furthest users' distinct played seeds, ties, and who ran out."""
    async with async_session() as db:

        def seed(number: str, pool: str, status: SeedStatus = SeedStatus.AVAILABLE) -> Seed:
            return Seed(
                seed_number=number,
                pool_name=pool,
                graph_json=sample_graph_json,
                total_layers=10,
                folder_path=f"/tmp/{number}.zip",
                status=status,
            )

        def user(name: str, display_name: str | None = None) -> User:
            return User(
                twitch_id=f"id_{name}",
                twitch_username=name,
                twitch_display_name=display_name,
                api_token=generate_token(),
                role=UserRole.USER,
            )

        s1, s2 = seed("s1", "training_standard"), seed("s2", "training_standard")
        s3 = seed("s3", "training_standard", SeedStatus.DISCARDED)
        t1, t2 = seed("t1", "training_sprint"), seed("t2", "training_sprint")
        alice, bob, carol = user("alice", "Alice"), user("bob"), user("carol")
        # "Erin" sorts after "dave" only case-insensitively
        dave, erin = user("dave"), user("erin", "Erin")
        db.add_all([s1, s2, s3, t1, t2, alice, bob, carol, dave, erin])
        await db.flush()
        for player, played in [
            # alice replays s1: still 2 distinct seeds, i.e. every available one
            (alice, s1),
            (alice, s2),
            (alice, s1),
            # bob's discarded seed no longer counts toward the pool
            (bob, s1),
            (bob, s3),
            (carol, s2),
            (dave, t1),
            (erin, t2),
        ]:
            db.add(TrainingSession(user_id=player.id, seed_id=played.id))
        await db.commit()

    async with async_session() as db:
        progress = await get_pool_play_progress(db)

    assert set(progress) == {"training_standard", "training_sprint"}
    standard = progress["training_standard"]
    assert standard.max_played == 2
    assert standard.top_players == ("Alice",)
    assert standard.exhausted_users == 1
    sprint = progress["training_sprint"]
    assert sprint.max_played == 1
    assert sprint.top_players == ("dave", "Erin")
    assert sprint.exhausted_users == 0


# =============================================================================
# Task 6: API endpoint tests
# =============================================================================


@pytest.fixture
def test_client(async_session):
    """Create test client with async database override.

    Relies on the ``training_pool`` fixture to seed the Pool row the
    training endpoint looks up via get_pool.
    """
    from httpx import ASGITransport, AsyncClient

    from speedfog_racing.rate_limit import limiter

    async def override_get_db():
        async with async_session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    # Disable rate limiting in tests to avoid 429 across test functions
    limiter.enabled = False

    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")

    yield client

    app.dependency_overrides.clear()
    limiter.enabled = True


@pytest.mark.asyncio
async def test_create_training_session_api(test_client, training_user, training_seed):
    """POST /api/training creates a session."""
    async with test_client as client:
        resp = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "active"
        assert data["pool_name"] == "training_standard"
        assert data["seed_total_layers"] == 10


@pytest.mark.asyncio
async def test_create_training_session_api_rejects_disabled_pool(
    test_client, training_user, training_pool, training_seed, async_session
):
    """POST /api/training returns 400 when the pool is disabled."""
    async with async_session() as db:
        training_pool.enabled = False
        await db.merge(training_pool)
        await db.commit()

    async with test_client as client:
        resp = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert resp.status_code == 400
        assert "not available" in resp.json()["detail"].lower()


@pytest.mark.asyncio
async def test_create_training_session_api_conflict(test_client, training_user, training_seed):
    """POST /api/training returns 409 if user already has an active session."""
    async with test_client as client:
        headers = {"Authorization": f"Bearer {training_user.api_token}"}
        resp1 = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers=headers,
        )
        assert resp1.status_code == 201

        resp2 = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers=headers,
        )
        assert resp2.status_code == 409
        assert "active training session" in resp2.json()["detail"].lower()


@pytest.mark.asyncio
async def test_create_training_session_api_after_abandon(test_client, training_user, training_seed):
    """POST /api/training succeeds after abandoning the active session."""
    async with test_client as client:
        headers = {"Authorization": f"Bearer {training_user.api_token}"}
        resp1 = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers=headers,
        )
        assert resp1.status_code == 201
        session_id = resp1.json()["id"]

        # Abandon it
        resp_abandon = await client.post(
            f"/api/training/{session_id}/abandon",
            headers=headers,
        )
        assert resp_abandon.status_code == 200

        # Now creating a new one should work
        resp2 = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers=headers,
        )
        assert resp2.status_code == 201


@pytest.mark.asyncio
async def test_list_training_sessions_api(test_client, training_user, training_seed):
    """GET /api/training lists user's sessions."""
    async with test_client as client:
        # Create a session first
        await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )

        resp = await client.get(
            "/api/training",
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 1
        assert data[0]["status"] == "active"
        assert data[0]["pool_display_name"] == "Standard"


async def _add_relay_block(async_session, seed_id) -> None:
    """Give the seed the block a build with the relay plugin writes."""
    async with async_session() as db:
        seed = await db.get(Seed, seed_id)
        seed.graph_json = {
            **seed.graph_json,
            "relay": {"lock_flag": 1050290500, "loot": {"10000800": {"runes": 13000}}},
        }
        await db.commit()


@pytest.mark.asyncio
async def test_training_detail_graph_leaves_the_relay_block_out(
    test_client, training_user, training_seed, async_session
):
    await _add_relay_block(async_session, training_seed.id)
    async with test_client as client:
        create_resp = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        resp = await client.get(
            f"/api/training/{create_resp.json()['id']}",
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )

    graph = resp.json()["graph_json"]
    assert graph["nodes"] and "relay" not in graph


@pytest.mark.asyncio
async def test_get_training_session_detail_api(test_client, training_user, training_seed):
    """GET /api/training/{id} returns detail with graph_json."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        session_id = create_resp.json()["id"]

        resp = await client.get(
            f"/api/training/{session_id}",
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["graph_json"] is not None
        assert data["seed_total_layers"] == 10


@pytest.mark.asyncio
async def test_abandon_training_session_no_progress_is_cancelled(
    test_client, training_user, training_seed
):
    """POST /api/training/{id}/abandon → CANCELLED when no progress recorded."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        session_id = create_resp.json()["id"]

        resp = await client.post(
            f"/api/training/{session_id}/abandon",
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "cancelled"
        assert resp.json()["finished_at"] is not None


@pytest.mark.asyncio
async def test_abandon_training_session_with_progress_is_abandoned(
    test_client, training_user, training_seed, async_session
):
    """POST /api/training/{id}/abandon → ABANDONED when progress exists."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        session_id = create_resp.json()["id"]

        # Simulate progress by writing directly to DB
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == uuid.UUID(session_id))
            )
            session = result.scalar_one()
            session.zone_history = [{"node_id": "limgrave_start", "igt_ms": 0}]
            session.igt_ms = 5000
            await db.commit()

        resp = await client.post(
            f"/api/training/{session_id}/abandon",
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "abandoned"
        assert resp.json()["finished_at"] is not None


# =============================================================================
# Task 2: Pool stats with played_by_user
# =============================================================================


@pytest.fixture
def pool_test_client(async_session):
    """Test client wired against the real pools table (Pool rows are seeded
    by the ``training_pool`` fixture where needed)."""
    from httpx import ASGITransport, AsyncClient

    async def override_get_db():
        async with async_session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db

    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")

    yield client

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_pools_played_by_user_authenticated(
    pool_test_client, training_user, training_seed, async_session
):
    """GET /api/pools?type=training returns played_by_user when authenticated."""
    # Create a training session for the user
    async with async_session() as db:
        db.add(TrainingSession(user_id=training_user.id, seed_id=training_seed.id))
        await db.commit()

    async with pool_test_client as client:
        resp = await client.get(
            "/api/pools?type=training",
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "training_standard" in data
        assert data["training_standard"]["played_by_user"] == 1


@pytest.mark.asyncio
async def test_pools_played_by_user_unauthenticated(pool_test_client, training_seed):
    """GET /api/pools?type=training returns played_by_user=null when not authenticated."""
    async with pool_test_client as client:
        resp = await client.get("/api/pools?type=training")
        assert resp.status_code == 200
        data = resp.json()
        assert "training_standard" in data
        assert data["training_standard"]["played_by_user"] is None


# =============================================================================
# Task 14: WebSocket integration tests
# =============================================================================


@pytest.fixture
def training_ws_client(async_session):
    """Sync test client for WebSocket testing."""
    from starlette.testclient import TestClient

    from speedfog_racing.websocket.training.manager import training_manager

    training_manager.rooms.clear()
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    training_manager.rooms.clear()


@pytest.fixture
def training_session_data(async_session, training_user, training_seed):
    """Create a training session and return its data (sync-safe)."""

    async def _setup():
        async with async_session() as db:
            session = await create_training_session(db, training_user.id, "training_standard")
            await db.commit()
            await db.refresh(session)
            return {
                "session_id": str(session.id),
                "mod_token": session.mod_token,
                "user_id": str(training_user.id),
                "api_token": training_user.api_token,
            }

    return asyncio.run(_setup())


def test_training_mod_refuses_banned_user(
    training_ws_client, training_session_data, async_session, training_user
):
    async def ban() -> None:
        async with async_session() as db:
            user = await db.get(User, training_user.id)
            user.banned_at = datetime.now(UTC)
            user.ban_reason = "x"
            await db.commit()

    asyncio.run(ban())
    sid = training_session_data["session_id"]
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": training_session_data["mod_token"]})
        resp = ws.receive_json()
    assert resp["type"] == "auth_error"
    assert resp["message"] == "Your account is banned"


def test_training_mod_websocket_auth(training_ws_client, training_session_data):
    """Training mod WS: auth → auth_ok with seed info."""
    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()
        assert auth_ok["type"] == "auth_ok"
        assert auth_ok["race"]["name"]  # pool display name, e.g. "Standard"
        assert "seed" in auth_ok
        assert auth_ok["seed"]["event_ids"] is not None
        # No race items in a solo session: `{}`, which a 1.12 mod also parses.
        assert auth_ok["seed"]["race_item_catalog"] == {}

        # Should immediately receive race_start
        start = ws.receive_json()
        assert start["type"] == "race_start"


def test_training_auth_ok_carries_livesplit_fields(
    training_ws_client, training_session_data, async_session
):
    """auth_ok names the seed and its flag depths, and lists the first arrival
    per layer (a revisit adds nothing)."""

    async def seed_history() -> None:
        async with async_session() as db:
            session = await db.get(TrainingSession, uuid.UUID(training_session_data["session_id"]))
            session.zone_history = [
                {"node_id": "limgrave_start", "igt_ms": 0, "type": "spawn"},
                {"node_id": "stormveil_01", "igt_ms": 5000, "type": "fog"},
                {"node_id": "limgrave_start", "igt_ms": 7000, "type": "backtrack"},
                {"node_id": "stormveil_01", "igt_ms": 9000, "type": "fog"},
            ]
            await db.commit()

    asyncio.run(seed_history())
    sid = training_session_data["session_id"]
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": training_session_data["mod_token"]})
        auth_ok = ws.receive_json()

    assert auth_ok["seed"]["flag_layers"] == {
        "1040292800": 0,
        "1040292801": 1,
        "1040292802": 2,
    }
    assert auth_ok["seed"]["seed_number"] == "train_001"
    assert auth_ok["seed"]["category"] == "training_standard"
    assert auth_ok["participants"][0]["layer_entry_igts"] == {"0": 0, "1": 5000}


def test_training_auth_ok_forwards_quit_out_penalty(
    training_ws_client, training_session_data, monkeypatch
):
    """Training auth_ok carries the configured quit-out penalty, not the schema default."""
    from speedfog_racing.config import settings

    monkeypatch.setattr(settings, "quit_out_penalty_ms", 5000)
    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()
        assert auth_ok["type"] == "auth_ok"
        assert auth_ok["race"]["quit_out_penalty_ms"] == 5000


@pytest.mark.parametrize(
    ("mode", "ranked", "name"),
    [
        (RunMode.NORMAL, False, "Standard"),
        (RunMode.SPEEDRUN, True, "Standard - Random Seed"),
        (RunMode.SET_SEED, True, "Standard - Set Seed"),
    ],
)
def test_training_auth_ok_tells_the_mod_whether_the_run_is_ranked(
    training_ws_client, training_session_data, async_session, mode, ranked, name
):
    """The mod reads debug flags in a solo session only when auth_ok says it is
    ranked, and names a ranked run after the board it counts on."""

    async def set_mode() -> None:
        async with async_session() as db:
            session = await db.get(TrainingSession, uuid.UUID(training_session_data["session_id"]))
            session.mode = mode
            await db.commit()

    asyncio.run(set_mode())
    sid = training_session_data["session_id"]
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json(
            {
                "type": "auth",
                "mod_token": training_session_data["mod_token"],
                "protocol_version": "1.9",
            }
        )
        auth_ok = ws.receive_json()
        assert auth_ok["type"] == "auth_ok"
        assert auth_ok["race"]["ranked"] is ranked
        assert auth_ok["race"]["name"] == name


def _set_session_mode(async_session, session_id: str, mode: RunMode) -> None:
    async def run() -> None:
        async with async_session() as db:
            session = await db.get(TrainingSession, uuid.UUID(session_id))
            session.mode = mode
            await db.commit()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("mode", "protocol", "accepted"),
    [
        (RunMode.SPEEDRUN, "1.8", False),
        (RunMode.SET_SEED, "1.8", False),
        (RunMode.SPEEDRUN, None, False),
        (RunMode.SET_SEED, None, False),
        (RunMode.SPEEDRUN, "1.9", True),
        (RunMode.SET_SEED, "1.10", True),
        (RunMode.NORMAL, "1.8", True),
        (RunMode.NORMAL, None, True),
    ],
)
def test_ranked_solo_refuses_a_mod_without_solo_cheat_detection(
    training_ws_client, training_session_data, async_session, mode, protocol, accepted
):
    """A ranked solo run needs protocol 1.9 (the mod reads debug flags in a
    ranked solo session); the refusal sends the player back to the run's
    pack, which carries the current mod. Practice runs take any 1.x mod."""
    _set_session_mode(async_session, training_session_data["session_id"], mode)
    auth: dict[str, str] = {"type": "auth", "mod_token": training_session_data["mod_token"]}
    if protocol is not None:
        auth["protocol_version"] = protocol
    sid = training_session_data["session_id"]
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json(auth)
        resp = ws.receive_json()
    if accepted:
        assert resp["type"] == "auth_ok"
    else:
        assert resp["type"] == "auth_error"
        assert "pack again" in resp["message"]


def test_ranked_solo_finish_counts_once_the_final_zone_is_reached(
    training_ws_client, training_session_data, async_session
):
    """A ranked run's finish flag is dropped until a fog gate put the final
    zone in its history (this graph has no final_boss node: the highest
    layer, liurnia_01, is the final zone). The entry recorded by an
    event_flag is seen by the finish flag that follows it."""
    sid = training_session_data["session_id"]
    _set_session_mode(async_session, sid, RunMode.SPEEDRUN)
    stormveil, liurnia, finish = 1040292801, 1040292802, 1040292899

    with (
        patch("speedfog_racing.websocket.training.mod.schedule_speedrun_record_check") as check,
        training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws,
    ):
        ws.send_json(
            {
                "type": "auth",
                "mod_token": training_session_data["mod_token"],
                "protocol_version": "1.9",
            }
        )
        assert ws.receive_json()["type"] == "auth_ok"
        assert ws.receive_json()["type"] == "race_start"
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        assert ws.receive_json()["type"] == "leaderboard_update"
        ws.send_json({"type": "event_flag", "flag_id": stormveil, "igt_ms": 3000})
        assert ws.receive_json()["type"] == "leaderboard_update"
        assert ws.receive_json()["type"] == "zone_update"

        # Boss kill reported before the final zone: acked, then dropped, and the
        # runner is told.
        ws.send_json({"type": "event_flag", "flag_id": finish, "igt_ms": 4000, "message_id": 1})
        assert ws.receive_json() == {"type": "event_flag_ack", "message_id": 1}
        dropped = ws.receive_json()
        assert dropped["type"] == "error" and "Finish not counted" in dropped["message"]
        ws.send_json({"type": "event_flag", "flag_id": liurnia, "igt_ms": 5000})
        update = ws.receive_json()
        assert update["type"] == "leaderboard_update"
        assert update["participants"][0]["status"] == "playing"
        assert ws.receive_json()["type"] == "zone_update"

        ws.send_json({"type": "event_flag", "flag_id": finish, "igt_ms": 6000, "message_id": 2})
        assert ws.receive_json() == {"type": "event_flag_ack", "message_id": 2}
        assert ws.receive_json()["participants"][0]["status"] == "finished"
        change = ws.receive_json()
        assert (change["type"], change["status"]) == ("race_status_change", "finished")

    check.assert_called_once_with(session_id=uuid.UUID(sid))


@pytest.mark.parametrize(
    ("mode", "revealed"),
    [(RunMode.SET_SEED, True), (RunMode.SPEEDRUN, False), (RunMode.NORMAL, False)],
)
def test_solo_zone_update_reveals_exits_only_on_set_seed(
    training_ws_client, training_session_data, training_seed, async_session, mode, revealed
):
    """A Set Seed run names an exit's destination before it is visited; the
    other modes keep it hidden."""
    sid = training_session_data["session_id"]
    _set_session_mode(async_session, sid, mode)

    async def add_exit() -> None:
        async with async_session() as db:
            seed = await db.get(Seed, training_seed.id)
            graph = dict(seed.graph_json)
            nodes = dict(graph["nodes"])
            nodes["stormveil_01"] = {
                **nodes["stormveil_01"],
                "exits": [{"text": "Main gate", "fog_id": 1, "to": "liurnia_01"}],
            }
            nodes["liurnia_01"] = {**nodes["liurnia_01"], "display_name": "Liurnia"}
            graph["nodes"] = nodes
            seed.graph_json = graph
            await db.commit()

    asyncio.run(add_exit())

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json(
            {
                "type": "auth",
                "mod_token": training_session_data["mod_token"],
                "protocol_version": "1.9",
            }
        )
        assert ws.receive_json()["type"] == "auth_ok"
        assert ws.receive_json()["type"] == "race_start"
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        assert ws.receive_json()["type"] == "leaderboard_update"
        ws.send_json({"type": "event_flag", "flag_id": 1040292801, "igt_ms": 3000})
        assert ws.receive_json()["type"] == "leaderboard_update"
        zu = ws.receive_json()

    assert zu["type"] == "zone_update"
    assert [(ex["to_name"], ex["discovered"]) for ex in zu["exits"]] == [
        ("Liurnia", True) if revealed else ("???", False)
    ]


def test_training_auth_ok_expands_random_phantom_skin(
    training_ws_client, training_session_data, training_seed, async_session
):
    """A solo runner equipped with "random" gets a real skin, same on reconnect."""
    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]
    user_id = uuid.UUID(training_session_data["user_id"])

    async def equip_random():
        async with async_session() as db:
            await db.execute(
                update(User).where(User.id == user_id).values(equipped_phantom_skin_id="random")
            )
            db.add(PhantomSkinUnlock(user_id=user_id, skin_id="gold-aura"))
            db.add(PhantomSkinUnlock(user_id=user_id, skin_id="cyan-aura"))
            seed = await db.get(Seed, training_seed.id)
            graph = dict(seed.graph_json)
            graph["phantom_skins"] = {
                "gold-aura": {"speffects": [1450700]},
                "cyan-aura": {"speffects": [1450701]},
            }
            seed.graph_json = graph
            await db.commit()

    asyncio.run(equip_random())

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()
        drawn = auth_ok["phantom_skin"]
    assert drawn in {"gold-aura", "cyan-aura"}

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        assert ws.receive_json()["phantom_skin"] == drawn


def test_training_mod_version_stored_on_connection(training_ws_client, training_session_data):
    """The mod version sent at auth is kept on the training connection."""
    from speedfog_racing.websocket.training.manager import training_manager

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json(
            {
                "type": "auth",
                "mod_token": token,
                "protocol_version": "1.0",
                "mod_version": "1.17.0",
            }
        )
        auth_ok = ws.receive_json()
        assert auth_ok["type"] == "auth_ok"
        # Older minor is accepted silently: no update notice is ever sent.
        assert auth_ok.get("latest_mod_version") is None

        # auth_ok is sent before connect_mod registers the connection, so the
        # server thread may still be registering when we get here; poll briefly.
        session_uuid = uuid.UUID(str(sid))
        deadline = time.time() + 2
        while time.time() < deadline:
            if training_manager.get_mod_version(session_uuid) == "1.17.0":
                break
            time.sleep(0.01)
        assert training_manager.get_mod_version(session_uuid) == "1.17.0"


def test_training_mod_duplicate_connection_replaces_old(training_ws_client, training_session_data):
    """A second training mod connection replaces the first.

    The server closes the old socket with code 4000 and accepts the new one,
    so a player whose previous connection went ghost is not stuck waiting
    for a heartbeat timeout.
    """
    from starlette.websockets import WebSocketDisconnect

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws1:
        ws1.send_json({"type": "auth", "mod_token": token})
        auth_ok_1 = ws1.receive_json()
        assert auth_ok_1["type"] == "auth_ok"
        assert ws1.receive_json()["type"] == "race_start"

        # Second connection with same token: accepted, first is closed.
        with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws2:
            ws2.send_json({"type": "auth", "mod_token": token})
            auth_ok_2 = ws2.receive_json()
            assert auth_ok_2["type"] == "auth_ok"

            # First connection should now be closed by the server
            with pytest.raises(WebSocketDisconnect) as exc_info:
                for _ in range(10):
                    ws1.receive_json()
            assert exc_info.value.code == 4000


def test_training_mod_auth_ok_includes_spawn_items(async_session):
    """Training mod WS: auth_ok includes spawn_items for type-4 (gem) care package items."""
    from starlette.testclient import TestClient

    from speedfog_racing.websocket.training.manager import training_manager

    # Graph with care_package including type-4 gems and other types
    graph_json = {
        "version": "4.0",
        "total_layers": 3,
        "total_nodes": 2,
        "total_paths": 1,
        "start_node": "start",
        "final_boss": "boss",
        "event_map": {"1040292800": "start"},
        "finish_event": 1040292899,
        "nodes": {"start": {"type": "start", "layer": 0, "tier": 1, "name": "Start"}},
        "edges": [],
        "care_package": [
            {"type": 0, "id": 1030012, "name": "Misericorde +12"},
            {"type": 3, "id": 4390, "name": "Magic Glintblade"},
            {"type": 4, "id": 11400, "name": "Unsheathe"},
            {"type": 4, "id": 65000, "name": "Barbaric Roar"},
            {"type": 4, "id": 0, "name": "Placeholder"},  # id=0 should be skipped
        ],
    }

    async def _setup():
        async with async_session() as db:
            user = User(
                twitch_id="spawn_test_user",
                twitch_username="spawn_tester",
                api_token=generate_token(),
                role=UserRole.USER,
            )
            db.add(user)
            await db.commit()
            await db.refresh(user)

            seed = Seed(
                seed_number="spawn_test_001",
                pool_name="training_standard",
                graph_json=graph_json,
                total_layers=3,
                folder_path="/tmp/fake_seed",
            )
            db.add(seed)
            await db.commit()

            session = await create_training_session(db, user.id, "training_standard")
            await db.commit()
            await db.refresh(session)
            return str(session.id), session.mod_token

    sid, token = asyncio.run(_setup())

    training_manager.rooms.clear()
    with TestClient(app, raise_server_exceptions=False) as client:
        with client.websocket_connect(f"/ws/training/{sid}") as ws:
            ws.send_json({"type": "auth", "mod_token": token})
            auth_ok = ws.receive_json()
            assert auth_ok["type"] == "auth_ok"

            spawn_items = auth_ok["seed"]["spawn_items"]
            # Should include the two valid type-4 items (id=0 excluded)
            assert len(spawn_items) == 2
            ids = {item["id"] for item in spawn_items}
            assert ids == {11400, 65000}
    training_manager.rooms.clear()


def test_training_mod_websocket_status_update(
    training_ws_client, training_session_data, async_session
):
    """Training mod WS: status_update persists IGT and deaths."""
    import uuid as _uuid

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        ws.send_json({"type": "status_update", "igt_ms": 5000, "death_count": 2})
        msg = ws.receive_json()  # leaderboard_update
        assert msg["type"] == "leaderboard_update"
        msg = ws.receive_json()  # death_counts
        assert msg["type"] == "death_counts"
        assert msg["counts"]  # non-empty (2 deaths attributed)

    # Verify persisted in DB
    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            assert s.igt_ms == 5000
            assert s.death_count == 2

    asyncio.run(_check())


def test_training_status_update_reuses_the_graph_decoded_at_auth(
    training_ws_client, training_session_data
):
    """The 1 Hz status_update never re-reads the seed graph (~120 KB of JSON).

    The leaderboard row it broadcasts is still derived from the graph: the
    tier of the current zone comes from the copy decoded at auth.
    """
    from sqlalchemy import event

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]
    statements: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
        statements.append(statement)

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        event.listen(db_module.engine.sync_engine, "before_cursor_execute", capture)
        try:
            ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
            assert ws.receive_json()["type"] == "leaderboard_update"
            ws.send_json({"type": "status_update", "igt_ms": 2000, "death_count": 0})
            heartbeat = ws.receive_json()
        finally:
            event.remove(db_module.engine.sync_engine, "before_cursor_execute", capture)

    assert heartbeat["type"] == "leaderboard_update"
    row = heartbeat["participants"][0]
    assert row["igt_ms"] == 2000
    assert row["current_zone"] == "limgrave_start"
    assert row["current_layer_tier"] == 1
    assert statements, "no SQL captured"
    assert not [s for s in statements if "graph_json" in s or "pools" in s]


def test_training_mod_websocket_event_flag(
    training_ws_client, training_session_data, async_session
):
    """Training mod WS: event_flag updates progress and triggers zone_update."""
    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        # Initialize zone_history via status_update (required before event_flag)
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

        # Get a valid event flag from the seed's event_map
        event_ids = auth_ok["seed"]["event_ids"]
        assert len(event_ids) > 0

        # Send first event flag (should be a zone transition)
        ws.send_json({"type": "event_flag", "flag_id": event_ids[0], "igt_ms": 3000})

        # Should receive leaderboard_update (broadcast to all including mod)
        msg = ws.receive_json()
        assert msg["type"] == "leaderboard_update"
        assert len(msg["participants"]) == 1
        p = msg["participants"][0]
        assert p["igt_ms"] == 3000
        assert p["current_layer"] >= 0

        # Then zone_update
        msg = ws.receive_json()
        assert msg["type"] == "zone_update"
        assert "node_id" in msg


def test_training_zone_history_includes_start_node(
    training_ws_client, training_session_data, async_session
):
    """Training mod WS: zone_history includes start node after first status_update."""
    import uuid as _uuid

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        # First status_update should record start node in zone_history
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        msg = ws.receive_json()
        assert msg["type"] == "leaderboard_update"

        # Send event_flag for the second event (first gate after start node)
        event_ids = auth_ok["seed"]["event_ids"]
        ws.send_json({"type": "event_flag", "flag_id": event_ids[1], "igt_ms": 5000})
        msg = ws.receive_json()
        assert msg["type"] == "leaderboard_update"
        ws.receive_json()  # zone_update (unicast after first visit)

    # zone_history is omitted from leaderboard_update broadcasts, so verify in DB
    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            assert s.zone_history is not None
            assert len(s.zone_history) == 2
            assert s.zone_history[0]["igt_ms"] == 0
            assert s.zone_history[0]["node_id"]  # non-empty
            assert s.zone_history[1]["node_id"] != s.zone_history[0]["node_id"]

    asyncio.run(_check())


def test_training_per_zone_death_tracking(training_ws_client, training_session_data, async_session):
    """Training mod WS: deaths are attributed to the zone_history entry matching current_zone."""
    import time
    import uuid as _uuid

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        event_ids = auth_ok["seed"]["event_ids"]

        # First status_update: initialises start node
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        msg = ws.receive_json()
        assert msg["type"] == "leaderboard_update"

        # Die twice in start zone
        ws.send_json({"type": "status_update", "igt_ms": 5000, "death_count": 2})
        msg = ws.receive_json()  # consume leaderboard_update
        assert msg["type"] == "leaderboard_update"
        msg = ws.receive_json()  # consume death_counts
        assert msg["type"] == "death_counts"

        # Discover next zone via event_flag (event_ids[0] maps to start_node,
        # so use event_ids[1] which maps to stormveil_01)
        ws.send_json({"type": "event_flag", "flag_id": event_ids[1], "igt_ms": 10000})
        msg = ws.receive_json()
        assert msg["type"] == "leaderboard_update"
        ws.receive_json()  # consume zone_update

        # Die three more times in second zone
        ws.send_json({"type": "status_update", "igt_ms": 15000, "death_count": 5})
        time.sleep(0.3)

    # Verify zone_history deaths in DB
    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            assert s.death_count == 5
            assert len(s.zone_history) == 2

            # First entry is the spawn (igt_ms=0), second is the event_flag at 10000.
            start_entry = s.zone_history[0]
            second_entry = s.zone_history[1]
            assert start_entry["igt_ms"] == 0
            assert second_entry["igt_ms"] == 10000
            assert start_entry["node_id"] != second_entry["node_id"]
            assert start_entry["deaths"] == 2
            assert second_entry["deaths"] == 3

    asyncio.run(_check())


def test_training_per_zone_death_tracking_start_node(
    training_ws_client, training_session_data, async_session
):
    """Training: deaths on first status_update (with start_node init) are correctly attributed."""
    import time
    import uuid as _uuid

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        # First status_update with deaths > 0 (start_node init + death attribution)
        ws.send_json({"type": "status_update", "igt_ms": 3000, "death_count": 4})
        time.sleep(0.3)

    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            assert s.death_count == 4
            assert len(s.zone_history) == 1
            assert s.zone_history[0]["deaths"] == 4

    asyncio.run(_check())


def test_training_zone_query_fast_travel(training_ws_client, async_session):
    """Training mod WS: zone_query resolves grace → node and sends zone_update."""

    # Need a graph with `zones` arrays so resolve_grace_to_node can match
    # grace entity 10002950 → zone_id "stormveil_godrick" (from graces.json)
    graph_json = {
        "version": "4.0",
        "total_layers": 3,
        "total_nodes": 2,
        "total_paths": 1,
        "start_node": "chapel_start",
        "final_boss": "godrick_boss",
        "event_map": {"1040292800": "godrick_node"},
        "finish_event": 1040292899,
        "nodes": {
            "chapel_start": {
                "type": "start",
                "layer": 0,
                "tier": 1,
                "name": "Chapel Start",
                "display_name": "Chapel of Anticipation",
                "zones": ["chapel_start"],
            },
            "godrick_node": {
                "layer": 1,
                "tier": 5,
                "name": "Godrick",
                "display_name": "Godrick the Grafted",
                "zones": ["stormveil_godrick"],
            },
        },
        "edges": [{"from": "chapel_start", "to": "godrick_node"}],
    }

    async def _setup():
        async with async_session() as db:
            user = User(
                twitch_id="zq_train_user",
                twitch_username="zq_trainer",
                api_token=generate_token(),
                role=UserRole.USER,
            )
            seed = Seed(
                seed_number="zq_train_001",
                pool_name="training_standard",
                graph_json=graph_json,
                total_layers=3,
                folder_path="/tmp/zq_seed.zip",
                status=SeedStatus.AVAILABLE,
            )
            db.add_all([user, seed])
            await db.commit()
            await db.refresh(user)
            await db.refresh(seed)

            ts = TrainingSession(user_id=user.id, seed_id=seed.id)
            db.add(ts)
            await db.commit()
            await db.refresh(ts)
            return str(ts.id), ts.mod_token

    sid, token = asyncio.run(_setup())

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()
        assert auth_ok["type"] == "auth_ok"
        ws.receive_json()  # race_start

        # Initialize zone_history via status_update (required before event_flag)
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

        # Discover godrick_node via event_flag first (so it's in progress)
        ws.send_json({"type": "event_flag", "flag_id": 1040292800, "igt_ms": 5000})
        lb = ws.receive_json()
        assert lb["type"] == "leaderboard_update"
        zu = ws.receive_json()
        assert zu["type"] == "zone_update"
        assert zu["node_id"] == "godrick_node"

        # Now simulate fast travel to Godrick grace (entity 10002950)
        # This should resolve via graces.json → zone_id "stormveil_godrick" → "godrick_node"
        ws.send_json({"type": "zone_query", "grace_entity_id": 10002950})
        zu2 = ws.receive_json()
        assert zu2["type"] == "zone_update"
        assert zu2["node_id"] == "godrick_node"
        assert zu2["display_name"] == "Godrick the Grafted"
        assert zu2["tier"] == 5


def test_training_zone_query_same_zone_does_not_backtrack(training_ws_client, async_session):
    """Zone_query to the current zone does not record a backtrack entry."""
    import uuid as _uuid

    # Graph with two zones: chapel_start and godrick_node
    # grace 10002950 → zone_id "stormveil_godrick" → godrick_node
    graph_json = {
        "version": "4.0",
        "total_layers": 3,
        "total_nodes": 2,
        "total_paths": 1,
        "start_node": "chapel_start",
        "final_boss": "godrick_boss",
        "event_map": {"1040292800": "godrick_node"},
        "finish_event": 1040292899,
        "nodes": {
            "chapel_start": {
                "type": "start",
                "layer": 0,
                "tier": 1,
                "display_name": "Chapel of Anticipation",
                "zones": ["chapel_start"],
            },
            "godrick_node": {
                "layer": 1,
                "tier": 5,
                "display_name": "Godrick the Grafted",
                "zones": ["stormveil_godrick"],
            },
        },
        "edges": [{"from": "chapel_start", "to": "godrick_node"}],
    }

    async def _setup():
        async with async_session() as db:
            user = User(
                twitch_id="bt_train_user",
                twitch_username="bt_trainer",
                api_token=generate_token(),
                role=UserRole.USER,
            )
            seed = Seed(
                seed_number="bt_train_001",
                pool_name="training_standard",
                graph_json=graph_json,
                total_layers=3,
                folder_path="/tmp/bt_seed.zip",
                status=SeedStatus.AVAILABLE,
            )
            db.add_all([user, seed])
            await db.commit()
            await db.refresh(user)
            await db.refresh(seed)
            ts = TrainingSession(user_id=user.id, seed_id=seed.id)
            db.add(ts)
            await db.commit()
            await db.refresh(ts)
            return str(ts.id), ts.mod_token

    sid, token = asyncio.run(_setup())

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        # Init start node
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

        # Discover godrick_node via event_flag
        ws.send_json({"type": "event_flag", "flag_id": 1040292800, "igt_ms": 5000})
        ws.receive_json()  # leaderboard_update
        ws.receive_json()  # zone_update

        import time

        time.sleep(0.1)

    # Verify: 2 entries (spawn + fog), current_zone = godrick_node
    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            assert len(s.zone_history) == 2
            assert s.zone_history[0]["type"] == "spawn"
            assert s.zone_history[1]["type"] == "fog"
            assert s.zone_history[1]["node_id"] == "godrick_node"
            assert s.current_zone == "godrick_node"

    asyncio.run(_check())

    # Reconnect and send zone_query for the same zone → no backtrack
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start
        ws.receive_json()  # zone_update

        ws.send_json({"type": "zone_query", "grace_entity_id": 10002950, "igt_ms": 8000})
        zu = ws.receive_json()
        assert zu["type"] == "zone_update"
        assert zu["node_id"] == "godrick_node"
        import time

        time.sleep(0.1)

    # Still 2 entries (same zone, no backtrack recorded)
    async def _check_no_backtrack():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            assert len(s.zone_history) == 2

    asyncio.run(_check_no_backtrack())


def test_training_zone_query_quit_out_resumes_current_zone(training_ws_client, async_session):
    """A quit_out zone_query short-circuits straight to current_zone: no
    resolver heuristics, and no duplicate zone_history entry."""
    graph_json = {
        "version": "4.0",
        "total_layers": 3,
        "total_nodes": 2,
        "total_paths": 1,
        "start_node": "chapel_start",
        "final_boss": "godrick_boss",
        "event_map": {"1040292800": "godrick_node"},
        "finish_event": 1040292899,
        "nodes": {
            "chapel_start": {
                "type": "start",
                "layer": 0,
                "tier": 1,
                "display_name": "Chapel of Anticipation",
                "zones": ["chapel_start"],
            },
            "godrick_node": {
                "layer": 1,
                "tier": 5,
                "display_name": "Godrick the Grafted",
                "zones": ["stormveil_godrick"],
            },
        },
        "edges": [{"from": "chapel_start", "to": "godrick_node"}],
    }

    async def _setup():
        async with async_session() as db:
            user = User(
                twitch_id="qo_train_user",
                twitch_username="qo_trainer",
                api_token=generate_token(),
                role=UserRole.USER,
            )
            seed = Seed(
                seed_number="qo_train_001",
                pool_name="training_standard",
                graph_json=graph_json,
                total_layers=3,
                folder_path="/tmp/qo_seed.zip",
                status=SeedStatus.AVAILABLE,
            )
            db.add_all([user, seed])
            await db.commit()
            await db.refresh(user)
            await db.refresh(seed)
            ts = TrainingSession(user_id=user.id, seed_id=seed.id)
            db.add(ts)
            await db.commit()
            await db.refresh(ts)
            return str(ts.id), ts.mod_token

    sid, token = asyncio.run(_setup())

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

        # Reach godrick_node via event_flag: current_zone=godrick_node,
        # zone_history has 2 entries (spawn + fog).
        ws.send_json({"type": "event_flag", "flag_id": 1040292800, "igt_ms": 5000})
        ws.receive_json()  # leaderboard_update
        zu1 = ws.receive_json()  # zone_update
        assert zu1["node_id"] == "godrick_node"

        # Quit-out reload: map_id is deliberately ambiguous/unrelated so a
        # correct answer proves the short-circuit (not the resolver)
        # produced it.
        ws.send_json(
            {
                "type": "zone_query",
                "quit_out": True,
                "map_id": "m99_99_99_99",
            }
        )
        zu2 = ws.receive_json()
        assert zu2["type"] == "zone_update"
        assert zu2["node_id"] == "godrick_node"

        time.sleep(0.1)

    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == uuid.UUID(sid))
            )
            s = result.scalar_one()
            # No duplicate history entry: the quit-out resumed the same
            # zone, so no backtrack was recorded.
            assert len(s.zone_history) == 2
            assert s.current_zone == "godrick_node"

    asyncio.run(_check())


def test_training_zone_query_quit_out_stale_zone_falls_through_to_resolver(
    training_ws_client, async_session
):
    """A quit_out zone_query whose current_zone no longer exists in the graph
    (e.g. after a seed reroll) must fall through to the resolver instead of
    silently dropping the reply."""
    graph_json = {
        "version": "4.0",
        "total_layers": 3,
        "total_nodes": 2,
        "total_paths": 1,
        "start_node": "chapel_start",
        "final_boss": "godrick_boss",
        "event_map": {"1040292800": "godrick_node"},
        "finish_event": 1040292899,
        "nodes": {
            "chapel_start": {
                "type": "start",
                "layer": 0,
                "tier": 1,
                "display_name": "Chapel of Anticipation",
                "zones": ["chapel_start"],
            },
            "godrick_node": {
                "layer": 1,
                "tier": 5,
                "display_name": "Godrick the Grafted",
                "zones": ["stormveil_godrick"],
            },
        },
        "edges": [{"from": "chapel_start", "to": "godrick_node"}],
    }

    async def _setup():
        async with async_session() as db:
            user = User(
                twitch_id="stale_train_user",
                twitch_username="stale_trainer",
                api_token=generate_token(),
                role=UserRole.USER,
            )
            seed = Seed(
                seed_number="stale_train_001",
                pool_name="training_standard",
                graph_json=graph_json,
                total_layers=3,
                folder_path="/tmp/stale_seed.zip",
                status=SeedStatus.AVAILABLE,
            )
            db.add_all([user, seed])
            await db.commit()
            await db.refresh(user)
            await db.refresh(seed)
            ts = TrainingSession(user_id=user.id, seed_id=seed.id)
            db.add(ts)
            await db.commit()
            await db.refresh(ts)
            return str(ts.id), ts.mod_token

    sid, token = asyncio.run(_setup())

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

        ws.send_json({"type": "event_flag", "flag_id": 1040292800, "igt_ms": 5000})
        ws.receive_json()  # leaderboard_update
        ws.receive_json()  # zone_update

        time.sleep(0.1)

    # Simulate a seed reroll edge case: current_zone points at a node that
    # no longer exists in the graph. zone_history still ends on the valid
    # godrick_node, so reconnect's own zone_update resend is unaffected.
    async def _corrupt():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == uuid.UUID(sid))
            )
            s = result.scalar_one()
            s.current_zone = "removed_node"
            await db.commit()

    asyncio.run(_corrupt())

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start
        ws.receive_json()  # zone_update (resent from zone_history, unaffected)

        # Quit-out with a valid grace so the resolver (not the stale
        # current_zone) must answer.
        ws.send_json(
            {
                "type": "zone_query",
                "quit_out": True,
                "grace_entity_id": 10002950,
            }
        )
        zu = ws.receive_json()
        assert zu["type"] == "zone_update"
        assert zu["node_id"] == "godrick_node"

        time.sleep(0.1)


def test_training_event_flag_revisit_appends_to_zone_history(
    training_ws_client, training_session_data, async_session
):
    """Firing the same event_flag twice appends a second fog entry (revisit)."""
    import uuid as _uuid

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()
        ws.receive_json()  # race_start

        event_ids = auth_ok["seed"]["event_ids"]
        finish_event = auth_ok["seed"].get("finish_event")
        # Only use fog gate events (exclude finish_event which would end the session)
        fog_event_ids = [e for e in event_ids if e != finish_event]

        # Init start node
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update
        # Discover first zone
        ws.send_json({"type": "event_flag", "flag_id": fog_event_ids[1], "igt_ms": 5000})
        lb = ws.receive_json()
        assert lb["type"] == "leaderboard_update"
        ws.receive_json()  # zone_update

        # Discover second zone (if available)
        if len(fog_event_ids) > 2:
            ws.send_json({"type": "event_flag", "flag_id": fog_event_ids[2], "igt_ms": 10000})
            ws.receive_json()  # leaderboard_update
            ws.receive_json()  # zone_update

        # Re-traverse first zone's fog gate (revisit)
        ws.send_json({"type": "event_flag", "flag_id": fog_event_ids[1], "igt_ms": 15000})
        lb2 = ws.receive_json()
        assert lb2["type"] == "leaderboard_update"
        ws.receive_json()  # zone_update

        import time

        time.sleep(0.1)

    # Verify: the first discovered node appears twice in zone_history (re-traversal).
    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            # first_node_id is the node visited at igt_ms=5000 (first event_flag)
            first_node_id = next(e["node_id"] for e in s.zone_history if e.get("igt_ms") == 5000)
            entries_for_node = [e for e in s.zone_history if e.get("node_id") == first_node_id]
            assert len(entries_for_node) == 2
            assert entries_for_node[0]["igt_ms"] == 5000
            assert entries_for_node[1]["igt_ms"] == 15000
            assert all(e["type"] == "fog" for e in entries_for_node)

    asyncio.run(_check())


def test_training_deaths_attributed_to_last_visit_after_backtrack(
    training_ws_client, training_session_data, async_session
):
    """Deaths go to the most recent zone_history entry (reversed iteration)."""
    import uuid as _uuid

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()
        ws.receive_json()  # race_start

        event_ids = auth_ok["seed"]["event_ids"]
        finish_event = auth_ok["seed"].get("finish_event")
        fog_event_ids = [e for e in event_ids if e != finish_event]

        # Init start node
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

        # Discover zone A
        ws.send_json({"type": "event_flag", "flag_id": fog_event_ids[1], "igt_ms": 5000})
        lb = ws.receive_json()
        assert lb["type"] == "leaderboard_update"
        ws.receive_json()  # zone_update

        # Discover zone B
        ws.send_json({"type": "event_flag", "flag_id": fog_event_ids[2], "igt_ms": 8000})
        ws.receive_json()  # leaderboard_update
        ws.receive_json()  # zone_update

        # Re-traverse zone A fog gate (revisit → second entry for zone_a_id)
        ws.send_json({"type": "event_flag", "flag_id": fog_event_ids[1], "igt_ms": 10000})
        ws.receive_json()  # leaderboard_update
        ws.receive_json()  # zone_update

        # Die twice, should go to the SECOND entry for zone_a_id (the revisit)
        ws.send_json({"type": "status_update", "igt_ms": 12000, "death_count": 2})
        ws.receive_json()  # leaderboard_update
        ws.receive_json()  # death_counts

    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            # zone_a_id is the node visited at igt_ms=5000 (first event_flag)
            zone_a_id = next(e["node_id"] for e in s.zone_history if e.get("igt_ms") == 5000)
            entries_for_a = [e for e in s.zone_history if e.get("node_id") == zone_a_id]
            assert len(entries_for_a) == 2
            # First entry (discovery) should have NO deaths
            assert entries_for_a[0].get("deaths", 0) == 0
            # Second entry (revisit) should have the 2 deaths
            assert entries_for_a[1]["deaths"] == 2

    asyncio.run(_check())


def test_training_auth_ok_reconnect_has_tier(training_ws_client, async_session):
    """Training auth_ok includes correct current_layer and current_layer_tier on reconnect."""
    graph_json = {
        "version": "4.0",
        "total_layers": 3,
        "total_nodes": 2,
        "total_paths": 1,
        "event_map": {"1040292800": "stormveil_01"},
        "finish_event": 1040292899,
        "nodes": {
            "limgrave_start": {
                "type": "start",
                "layer": 0,
                "tier": 1,
                "original_tier": 5,
                "display_name": "Limgrave",
                "zones": ["limgrave"],
            },
            "stormveil_01": {
                "layer": 1,
                "tier": 2,
                "original_tier": 8,
                "display_name": "Stormveil Castle",
                "zones": ["stormveil"],
            },
        },
        "edges": [{"from": "limgrave_start", "to": "stormveil_01"}],
    }

    async def _setup():
        async with async_session() as db:
            user = User(
                twitch_id="reconnect_user",
                twitch_username="reconnector",
                api_token=generate_token(),
                role=UserRole.USER,
            )
            seed = Seed(
                seed_number="reconnect_001",
                pool_name="training_standard",
                graph_json=graph_json,
                total_layers=3,
                folder_path="/tmp/reconnect_seed.zip",
                status=SeedStatus.AVAILABLE,
            )
            db.add_all([user, seed])
            await db.commit()
            await db.refresh(user)
            await db.refresh(seed)

            ts = TrainingSession(user_id=user.id, seed_id=seed.id)
            db.add(ts)
            await db.commit()
            await db.refresh(ts)
            return str(ts.id), ts.mod_token

    sid, token = asyncio.run(_setup())

    # First connection: advance to stormveil_01
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()
        assert auth_ok["type"] == "auth_ok"
        ws.receive_json()  # race_start

        # Initialize zone_history via status_update (required before event_flag)
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

        # Trigger event flag to advance
        ws.send_json({"type": "event_flag", "flag_id": 1040292800, "igt_ms": 5000})
        ws.receive_json()  # leaderboard_update
        ws.receive_json()  # zone_update

    # Second connection (reconnect): auth_ok should have correct tier
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()
        assert auth_ok["type"] == "auth_ok"

        p = auth_ok["participants"][0]
        assert p["current_layer"] == 1, f"Expected layer 1, got {p['current_layer']}"
        assert p["current_layer_tier"] == 2, f"Expected tier 2, got {p['current_layer_tier']}"

        # Drain remaining messages to avoid test fragility
        ws.receive_json()  # race_start
        ws.receive_json()  # zone_update (reconnect with progress sends to stormveil_01)


def test_training_mod_websocket_invalid_token(training_ws_client, training_session_data):
    """Training mod WS: invalid token returns auth_error."""
    sid = training_session_data["session_id"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": "invalid_token_xyz"})
        response = ws.receive_json()
        assert response["type"] == "auth_error"


# =============================================================================
# Task 2: Anonymous training spectator WebSocket tests
# =============================================================================


def test_training_spectator_anonymous(training_ws_client, training_session_data):
    """Training spectator WS: anonymous connection receives initial state."""
    sid = training_session_data["session_id"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as ws:
        # Send auth without token (anonymous)
        ws.send_json({"type": "auth"})
        msg = ws.receive_json()
        assert msg["type"] == "race_state"
        assert msg["seed"] is not None
        assert len(msg["participants"]) == 1


def test_training_spectator_is_sent_no_relay_block(
    training_ws_client, training_session_data, training_seed, async_session
):
    asyncio.run(_add_relay_block(async_session, training_seed.id))
    sid = training_session_data["session_id"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as ws:
        ws.send_json({"type": "auth"})
        graph = ws.receive_json()["seed"]["graph_json"]

    assert graph["nodes"] and "relay" not in graph


def test_training_spectator_owner(training_ws_client, training_session_data):
    """Training spectator WS: owner with valid token receives initial state."""
    sid = training_session_data["session_id"]
    token = training_session_data["api_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as ws:
        ws.send_json({"type": "auth", "token": token})
        msg = ws.receive_json()
        assert msg["type"] == "race_state"
        assert msg["seed"] is not None


def test_training_spectator_names_a_ranked_run_like_the_mod(
    training_ws_client, training_session_data, async_session
):
    """Spectators get the ranked run's name the mod shows, not the bare pool."""
    sid = training_session_data["session_id"]
    _set_session_mode(async_session, sid, RunMode.SET_SEED)

    with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as ws:
        ws.send_json({"type": "auth"})
        msg = ws.receive_json()
        assert msg["type"] == "race_state"
        assert msg["race"]["name"] == "Standard - Set Seed"


# =============================================================================
# Task 4: Fresh save IGT gate for training sessions
# =============================================================================


def test_training_stale_save_rejected(training_ws_client, training_session_data):
    """Training status_update with high IGT on first init should be rejected."""
    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        # Send status_update with stale IGT (2 minutes, above MAX_FRESH_IGT_MS)
        ws.send_json({"type": "status_update", "igt_ms": 120_000, "death_count": 0})
        resp = ws.receive_json()
        assert resp["type"] == "error"
        assert "New Game" in resp["message"]


def test_training_stale_save_self_heals(training_ws_client, training_session_data):
    """After stale rejection, a fresh save (low IGT) should succeed in training."""
    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        # Stale save rejected
        ws.send_json({"type": "status_update", "igt_ms": 120_000, "death_count": 0})
        resp = ws.receive_json()
        assert resp["type"] == "error"

        # Player starts New Game, IGT resets
        ws.send_json({"type": "status_update", "igt_ms": 500, "death_count": 0})
        resp = ws.receive_json()
        assert resp["type"] == "leaderboard_update"
        # zone_history is intentionally omitted from leaderboard_update
        # broadcasts (delivered separately via zone_history snapshots). The
        # spawn entry is verified directly in the session's DB state.
        assert resp["participants"][0]["zone_history"] is None


# =============================================================================
# Set Seed reset: the installed pack plays a fresh attempt
# =============================================================================


def test_a_set_seed_reset_replays_the_run_on_the_same_pack(
    training_ws_client, training_session_data, async_session
):
    """The reset drops the mod with 1000, which it reconnects after; the pack's
    token authenticates again and the server waits for a New Game: the old
    save is refused until a new character's IGT comes in."""
    from concurrent.futures import ThreadPoolExecutor

    from starlette.websockets import WebSocketDisconnect

    sid = training_session_data["session_id"]
    _set_session_mode(async_session, sid, RunMode.SET_SEED)
    auth = {
        "type": "auth",
        "mod_token": training_session_data["mod_token"],
        "protocol_version": "1.9",
    }
    headers = {"Authorization": f"Bearer {training_session_data['api_token']}"}

    with ThreadPoolExecutor(max_workers=1) as pool:
        with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
            ws.send_json(auth)
            first = ws.receive_json()
            assert first["type"] == "auth_ok"
            assert ws.receive_json()["type"] == "race_start"
            ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
            assert ws.receive_json()["type"] == "leaderboard_update"

            # The reset waits for the mod's handler, which ends once the mod
            # answers the close: post it aside and play the mod here.
            pending = pool.submit(
                training_ws_client.post, f"/api/training/{sid}/reset", headers=headers
            )
            with pytest.raises(WebSocketDisconnect) as closed:
                for _ in range(10):
                    ws.receive_json()
            assert closed.value.code == 1000
        response = pending.result(timeout=5)
        assert response.status_code == 200, response.text

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json(auth)
        second = ws.receive_json()
        assert second["type"] == "auth_ok"
        # A new attempt: the mod drops the flags it saved during the old one.
        assert (first["race"]["attempt_id"], second["race"]["attempt_id"]) == ("0", "1")
        assert ws.receive_json()["type"] == "race_start"
        # Still on the save of the attempt the reset dropped.
        ws.send_json({"type": "status_update", "igt_ms": 120_000, "death_count": 3})
        refused = ws.receive_json()
        assert (refused["type"], refused["code"], refused["message"]) == (
            "error",
            "fresh_save_required",
            "Please start a New Game",
        )
        # The new character.
        ws.send_json({"type": "status_update", "igt_ms": 500, "death_count": 0})
        accepted = ws.receive_json()
        assert accepted["type"] == "leaderboard_update"
        assert accepted["participants"][0]["igt_ms"] == 500

    async def _check() -> None:
        async with async_session() as db:
            session = await db.get(TrainingSession, uuid.UUID(sid))
            assert session is not None
            assert session.status == TrainingSessionStatus.ACTIVE
            assert (session.igt_ms, session.death_count) == (500, 0)
            assert session.zone_history == [
                {"node_id": "limgrave_start", "igt_ms": 0, "type": "spawn"}
            ]

    asyncio.run(_check())


def test_a_set_seed_reset_clears_the_run_for_its_spectators(
    training_ws_client, training_session_data, async_session
):
    """The run's page empties at once: the progress back to zero, then an
    empty zone history (a client keeps the one it holds when a
    leaderboard_update carries none)."""
    sid = training_session_data["session_id"]

    async def _played() -> None:
        async with async_session() as db:
            session = await db.get(TrainingSession, uuid.UUID(sid))
            assert session is not None
            session.mode = RunMode.SET_SEED
            session.igt_ms = 90_000
            session.death_count = 4
            session.zone_history = [
                {"node_id": "limgrave_start", "igt_ms": 0, "type": "spawn"},
                {"node_id": "stormveil_01", "igt_ms": 60_000},
            ]
            session.current_zone = "stormveil_01"
            await db.commit()

    asyncio.run(_played())

    with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as spectator:
        spectator.send_json({"type": "auth"})
        assert spectator.receive_json()["participants"][0]["current_layer"] == 1

        response = training_ws_client.post(
            f"/api/training/{sid}/reset",
            headers={"Authorization": f"Bearer {training_session_data['api_token']}"},
        )
        assert response.status_code == 200, response.text

        board = spectator.receive_json()
        assert board["type"] == "leaderboard_update"
        runner = board["participants"][0]
        assert (
            runner["igt_ms"],
            runner["death_count"],
            runner["current_zone"],
            runner["current_layer"],
        ) == (0, 0, None, 0)
        history = spectator.receive_json()
        assert (history["type"], history["participant_id"], history["history"]) == (
            "zone_history",
            sid,
            [],
        )


def test_training_status_update_rejected_when_session_inactive(
    training_ws_client, training_session_data, async_session
):
    """status_update rejected when training session is inactive with code session_inactive."""
    import asyncio
    import uuid as _uuid

    from sqlalchemy import select

    from speedfog_racing.models import TrainingSession, TrainingSessionStatus

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    # Keep connection open to avoid auth re-checking session status
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        # Initialize with a status_update
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

        # Now mark the session as finished in the DB while keeping connection open
        async def finish_session():
            async with async_session() as session:
                result = await session.execute(
                    select(TrainingSession).where(TrainingSession.id == _uuid.UUID(str(sid)))
                )
                ts = result.scalar_one()
                ts.status = TrainingSessionStatus.FINISHED
                await session.commit()

        asyncio.run(finish_session())

        # Send status_update while session is now inactive (should be rejected)
        ws.send_json({"type": "status_update", "igt_ms": 5000, "death_count": 0})
        resp = ws.receive_json()
        assert resp["type"] == "error"
        assert "not active" in resp["message"].lower()
        assert resp["code"] == "session_inactive"


def test_training_resumed_session_not_blocked(
    training_ws_client, training_session_data, async_session
):
    """A resumed training session (existing zone_history) should NOT be blocked by IGT gate."""
    import uuid as _uuid

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    # First connection: initialize zone_history normally
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

    # Verify zone_history was initialized
    async def check_history():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            return s.zone_history

    history = asyncio.run(check_history())
    assert history is not None and len(history) >= 1

    # Reconnect with high IGT (simulating resume after long play)
    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start
        ws.receive_json()  # zone_update (reconnect sends last zone)

        # High IGT should be accepted (zone_history already exists)
        ws.send_json({"type": "status_update", "igt_ms": 120_000, "death_count": 0})
        resp = ws.receive_json()
        assert resp["type"] == "leaderboard_update"  # NOT error


def test_training_event_flag_before_status_update_dropped(
    training_ws_client, training_session_data, async_session
):
    """event_flag arriving before first status_update should be silently dropped.

    Reproduces bug: loading a stale save triggers persisted event flags
    before the fresh save gate in status_update can reject them. This
    corrupts zone_history and bypasses the IGT gate.
    """
    import time
    import uuid as _uuid

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        auth_ok = ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        event_ids = auth_ok["seed"]["event_ids"]
        finish_event = auth_ok["seed"].get("finish_event")
        fog_event_ids = [e for e in event_ids if e != finish_event]

        # Simulate stale save: event_flag arrives BEFORE any status_update
        # (mod detected a persisted flag from a previous session)
        ws.send_json({"type": "event_flag", "flag_id": fog_event_ids[0], "igt_ms": 60_000})

        # Give server time to process (should be dropped silently)
        time.sleep(0.3)

        # Now send a valid fresh status_update
        ws.send_json({"type": "status_update", "igt_ms": 500, "death_count": 0})
        resp = ws.receive_json()
        assert resp["type"] == "leaderboard_update"
        # zone_history is not carried in leaderboard_update broadcasts;
        # it's verified via DB state below.

    # Double-check in DB
    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
            )
            s = result.scalar_one()
            assert len(s.zone_history) == 1
            assert s.zone_history[0]["type"] == "spawn"

    asyncio.run(_check())


def test_training_spectator_receives_zone_history(training_ws_client, training_session_data):
    """Training spectator receives zone_history snapshots for spawn, event_flag, deaths."""
    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as ws_spec:
        ws_spec.send_json({"type": "auth"})
        race_state = ws_spec.receive_json()
        assert race_state["type"] == "race_state"
        # Initial state carries the full zone_history (empty at this point).
        initial_participant = race_state["participants"][0]
        assert "zone_history" in initial_participant

        with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws_mod:
            ws_mod.send_json({"type": "auth", "mod_token": token})
            auth_ok = ws_mod.receive_json()
            ws_mod.receive_json()  # race_start

            # mod connection broadcasts leaderboard_update to spectators
            ws_spec.receive_json()  # leaderboard_update (mod_connected=True)

            # Spawn: first status_update initializes zone_history with a spawn entry.
            ws_mod.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
            ws_mod.receive_json()  # leaderboard_update echoed to mod

            # Spectator sees leaderboard_update then zone_history (spawn only).
            lb = ws_spec.receive_json()
            assert lb["type"] == "leaderboard_update"
            assert lb["participants"][0]["zone_history"] is None  # stripped
            spawn_msg = ws_spec.receive_json()
            assert spawn_msg["type"] == "zone_history"
            assert spawn_msg["participant_id"] == sid
            assert len(spawn_msg["history"]) == 1
            assert spawn_msg["history"][0]["type"] == "spawn"
            assert spawn_msg["history"][0]["igt_ms"] == 0

            # Fog gate traversal: event_flag appends a fog entry. The next
            # snapshot carries both spawn and fog entries.
            event_ids = auth_ok["seed"]["event_ids"]
            ws_mod.send_json({"type": "event_flag", "flag_id": event_ids[1], "igt_ms": 5000})
            ws_mod.receive_json()  # leaderboard_update echoed to mod
            ws_mod.receive_json()  # zone_update unicast to mod

            lb2 = ws_spec.receive_json()
            assert lb2["type"] == "leaderboard_update"
            fog_msg = ws_spec.receive_json()
            assert fog_msg["type"] == "zone_history"
            assert fog_msg["participant_id"] == sid
            assert len(fog_msg["history"]) == 2
            assert fog_msg["history"][0]["type"] == "spawn"
            assert fog_msg["history"][1]["type"] == "fog"
            assert fog_msg["history"][1]["igt_ms"] == 5000
            fog_node_id = fog_msg["history"][1]["node_id"]

            # Death attribution: status_update with death_count delta bumps
            # the current_zone entry's deaths count.
            ws_mod.send_json({"type": "status_update", "igt_ms": 8000, "death_count": 2})
            ws_mod.receive_json()  # leaderboard_update echoed to mod
            ws_mod.receive_json()  # death_counts unicast to mod

            lb3 = ws_spec.receive_json()
            assert lb3["type"] == "leaderboard_update"
            death_msg = ws_spec.receive_json()
            assert death_msg["type"] == "zone_history"
            assert death_msg["participant_id"] == sid
            assert len(death_msg["history"]) == 2
            assert death_msg["history"][1]["node_id"] == fog_node_id
            assert death_msg["history"][1]["igt_ms"] == 5000
            assert death_msg["history"][1]["deaths"] == 2
            assert death_msg["history"][1]["type"] == "fog"


def test_training_spectator_anonymous_invalid_session(training_ws_client, training_session_data):
    """Training spectator WS: anonymous connection to non-existent session closes."""
    import uuid as _uuid

    fake_sid = str(_uuid.uuid4())

    with training_ws_client.websocket_connect(f"/ws/training/{fake_sid}/spectate") as ws:
        ws.send_json({"type": "auth"})
        # Should close with error code
        try:
            ws.receive_json()
            assert False, "Should have disconnected"
        except Exception:
            pass


def test_training_multiple_spectators_coexist(training_ws_client, training_session_data):
    """Two spectators connect to same session without evicting each other."""
    sid = training_session_data["session_id"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as ws1:
        ws1.send_json({"type": "auth"})
        msg1 = ws1.receive_json()
        assert msg1["type"] == "race_state"

        with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as ws2:
            ws2.send_json({"type": "auth"})
            msg2 = ws2.receive_json()
            assert msg2["type"] == "race_state"

            # First spectator is still alive, connect mod to trigger a broadcast
            with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws_mod:
                ws_mod.send_json(
                    {
                        "type": "auth",
                        "mod_token": training_session_data["mod_token"],
                    }
                )
                ws_mod.receive_json()  # auth_ok
                ws_mod.receive_json()  # race_start

                # Mod connection triggers a leaderboard_update to spectators
                lb1 = ws1.receive_json()
                assert lb1["type"] == "leaderboard_update"

                lb2 = ws2.receive_json()
                assert lb2["type"] == "leaderboard_update"


def test_training_spectator_invalid_token_falls_back_anonymous(
    training_ws_client, training_session_data
):
    """Training spectator WS: invalid token falls back to anonymous access."""
    sid = training_session_data["session_id"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as ws:
        ws.send_json({"type": "auth", "token": "totally-bogus-token"})
        msg = ws.receive_json()
        assert msg["type"] == "race_state"
        assert msg["seed"] is not None


# =============================================================================
# Public read access tests
# =============================================================================


@pytest.mark.asyncio
async def test_get_training_session_anonymous(test_client, training_user, training_seed):
    """GET /api/training/{id} works without auth (public read-only)."""
    async with test_client as client:
        # Create session as authenticated user
        create_resp = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        session_id = create_resp.json()["id"]

        # Fetch without auth, should succeed
        resp = await client.get(f"/api/training/{session_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["graph_json"] is not None
        assert data["user"]["twitch_username"] == "trainer"


@pytest.mark.asyncio
async def test_get_training_session_anonymous_not_found(test_client, training_user):
    """GET /api/training/{id} returns 404 for non-existent session (even anon)."""
    import uuid

    async with test_client as client:
        resp = await client.get(f"/api/training/{uuid.uuid4()}")
        assert resp.status_code == 404


@pytest.mark.asyncio
async def test_abandon_training_session_requires_auth(test_client, training_user, training_seed):
    """POST /api/training/{id}/abandon still requires auth."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        session_id = create_resp.json()["id"]

        # Abandon without auth, should fail
        resp = await client.post(f"/api/training/{session_id}/abandon")
        assert resp.status_code == 401


@pytest.mark.asyncio
async def test_download_pack_requires_auth(test_client, training_user, training_seed):
    """GET /api/training/{id}/pack still requires auth."""
    async with test_client as client:
        create_resp = await client.post(
            "/api/training",
            json={"pool_name": "training_standard"},
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        session_id = create_resp.json()["id"]

        resp = await client.get(f"/api/training/{session_id}/pack")
        assert resp.status_code == 401


@pytest.mark.asyncio
async def test_training_pack_ticket_download_flow(
    test_client, training_user, active_training_session
):
    """Mint a training ticket then download the zip with ?t= (no auth header)."""
    session_id = active_training_session.id
    async with test_client as client:
        ticket_resp = await client.get(
            f"/api/training/{session_id}/pack-ticket",
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert ticket_resp.status_code == 200
        ticket = ticket_resp.json()["ticket"]

        dl = await client.get(f"/api/training/{session_id}/pack?t={ticket}")
        assert dl.status_code == 200
        assert dl.headers["content-type"] == "application/zip"
        disposition = dl.headers["content-disposition"]
        assert 'filename="speedfog_training_trainer_train_zip.zip"' in disposition
        with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
            assert zf.read("speedfog_train/lib/speedfog_racing.dll") == b"test mod dll"


@pytest.mark.asyncio
async def test_training_pack_ticket_503_without_mod_dll(
    test_client, training_user, active_training_session, tmp_path, monkeypatch
):
    """No DLL on the server: the training ticket fails with a mod message."""
    monkeypatch.setattr(settings, "mod_dll_path", str(tmp_path / "absent.dll"))
    session_id = active_training_session.id
    async with test_client as client:
        ticket_resp = await client.get(
            f"/api/training/{session_id}/pack-ticket",
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert ticket_resp.status_code == 503
        assert "mod" in ticket_resp.json()["detail"]


@pytest.mark.asyncio
async def test_training_pack_ticket_rejects_non_owner(
    test_client, other_training_user, active_training_session
):
    """A non-owner cannot mint a ticket (403)."""
    session_id = active_training_session.id
    async with test_client as client:
        resp = await client.get(
            f"/api/training/{session_id}/pack-ticket",
            headers={"Authorization": f"Bearer {other_training_user.api_token}"},
        )
        assert resp.status_code == 403


@pytest.mark.asyncio
async def test_training_pack_ticket_gone_when_zip_missing(
    test_client, training_user, active_training_session, training_zip_path
):
    """Minting a ticket after the seed zip was cleaned up returns 410."""
    session_id = active_training_session.id
    training_zip_path.unlink()
    async with test_client as client:
        resp = await client.get(
            f"/api/training/{session_id}/pack-ticket",
            headers={"Authorization": f"Bearer {training_user.api_token}"},
        )
        assert resp.status_code == 410
        assert "no longer available" in resp.json()["detail"]


@pytest.mark.asyncio
async def test_training_pack_rejects_bad_ticket(test_client, active_training_session):
    """A malformed ?t= ticket is rejected with 403."""
    session_id = active_training_session.id
    async with test_client as client:
        dl = await client.get(f"/api/training/{session_id}/pack?t=not-a-real-ticket")
        assert dl.status_code == 403


# =============================================================================
# Ghost replay endpoint
# =============================================================================


@pytest.mark.asyncio
async def test_ghost_endpoint_returns_finished_sessions(
    async_session, training_user, training_seed, monkeypatch
):
    """GET /api/training/{id}/ghosts returns zone_history of other finished sessions."""

    # Create the "current" session (finished)
    async with async_session() as db:
        current = TrainingSession(
            user_id=training_user.id,
            seed_id=training_seed.id,
            status=TrainingSessionStatus.FINISHED,
            igt_ms=300000,
            death_count=5,
            zone_history=[
                {"node_id": "limgrave_start", "igt_ms": 0, "deaths": 0},
                {"node_id": "stormveil_01", "igt_ms": 150000, "deaths": 5},
            ],
        )
        db.add(current)
        await db.commit()
        await db.refresh(current)
        current_id = current.id

    # Create a second user with two finished sessions on same seed
    async with async_session() as db:
        ghost_user = User(
            twitch_id="ghost_user_1",
            twitch_username="ghostrunner",
            api_token=generate_token(),
            role=UserRole.USER,
        )
        db.add(ghost_user)
        await db.commit()
        await db.refresh(ghost_user)

        ghost1 = TrainingSession(
            user_id=ghost_user.id,
            seed_id=training_seed.id,
            status=TrainingSessionStatus.FINISHED,
            igt_ms=250000,
            death_count=3,
            zone_history=[
                {"node_id": "limgrave_start", "igt_ms": 0, "deaths": 1},
                {"node_id": "stormveil_01", "igt_ms": 120000, "deaths": 2},
            ],
        )
        # Also create an ACTIVE session, should NOT appear in ghosts
        ghost2_active = TrainingSession(
            user_id=ghost_user.id,
            seed_id=training_seed.id,
            status=TrainingSessionStatus.ACTIVE,
            igt_ms=50000,
            zone_history=[{"node_id": "limgrave_start", "igt_ms": 0}],
        )
        db.add_all([ghost1, ghost2_active])
        await db.commit()

    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.get(f"/api/training/{current_id}/ghosts")

    assert resp.status_code == 200
    ghosts = resp.json()
    assert len(ghosts) == 1  # Only the finished ghost, not the active one, not self
    assert ghosts[0]["igt_ms"] == 250000
    assert ghosts[0]["death_count"] == 3
    assert len(ghosts[0]["zone_history"]) == 2


@pytest.mark.asyncio
async def test_ghost_endpoint_excludes_self(
    async_session, training_user, training_seed, monkeypatch
):
    """The current session should not appear in its own ghost list."""

    async with async_session() as db:
        session = TrainingSession(
            user_id=training_user.id,
            seed_id=training_seed.id,
            status=TrainingSessionStatus.FINISHED,
            igt_ms=300000,
            zone_history=[{"node_id": "limgrave_start", "igt_ms": 0}],
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)
        session_id = session.id

    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.get(f"/api/training/{session_id}/ghosts")

    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.asyncio
async def test_ghost_endpoint_404_for_missing_session(async_session, monkeypatch):
    """Returns 404 for non-existent session."""

    import uuid

    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        resp = await ac.get(f"/api/training/{uuid.uuid4()}/ghosts")

    assert resp.status_code == 404


def test_training_mod_auth_ok_includes_items_spawned_flag(async_session):
    """Training mod WS: auth_ok includes items_spawned_flag from graph_json."""
    from starlette.testclient import TestClient

    from speedfog_racing.websocket.training.manager import training_manager

    graph_json = {
        "version": "4.0",
        "total_layers": 3,
        "total_nodes": 2,
        "total_paths": 1,
        "start_node": "start",
        "final_boss": "boss",
        "event_map": {"1040292800": "start"},
        "finish_event": 1040292899,
        "nodes": {"start": {"type": "start", "layer": 0, "tier": 1, "name": "Start"}},
        "edges": [],
        "items_spawned_flag": 1050290000,
    }

    async def _setup():
        async with async_session() as db:
            user = User(
                twitch_id="items_spawned_test_user",
                twitch_username="items_spawned_tester",
                api_token=generate_token(),
                role=UserRole.USER,
            )
            db.add(user)
            await db.commit()
            await db.refresh(user)

            seed = Seed(
                seed_number="items_spawned_test_001",
                pool_name="training_standard",
                graph_json=graph_json,
                total_layers=3,
                folder_path="/tmp/fake_seed",
            )
            db.add(seed)
            await db.commit()

            session = await create_training_session(db, user.id, "training_standard")
            await db.commit()
            await db.refresh(session)
            return str(session.id), session.mod_token

    sid, token = asyncio.run(_setup())

    training_manager.rooms.clear()
    with TestClient(app, raise_server_exceptions=False) as client:
        with client.websocket_connect(f"/ws/training/{sid}") as ws:
            ws.send_json({"type": "auth", "mod_token": token})
            auth_ok = ws.receive_json()
            assert auth_ok["type"] == "auth_ok"
            assert auth_ok["seed"]["items_spawned_flag"] == 1050290000
    training_manager.rooms.clear()


# ---------------------------------------------------------------------------
# Discord notification dedup on reconnect / server restart
# ---------------------------------------------------------------------------


def test_discord_notified_at_set_on_first_connect(
    training_ws_client, training_session_data, async_session
):
    """First WS connection sets discord_notified_at in DB."""
    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]

    with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws:
        ws.send_json({"type": "auth", "mod_token": token})
        ws.receive_json()  # auth_ok
        ws.receive_json()  # race_start

        # Send a message so the server enters the message loop, which means
        # all pre-loop code (including the discord_notified_at UPDATE) has run.
        ws.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
        ws.receive_json()  # leaderboard_update

    async def _check():
        async with async_session() as db:
            result = await db.execute(
                select(TrainingSession).where(TrainingSession.id == uuid.UUID(sid))
            )
            s = result.scalar_one()
            assert s.discord_notified_at is not None

    asyncio.run(_check())


def test_discord_notification_skipped_on_reconnect(async_session, training_user, training_seed):
    """Reconnect (discord_notified_at already set) must not fire notification."""
    from starlette.testclient import TestClient

    from speedfog_racing.websocket.training.manager import training_manager

    # Create session with discord_notified_at already set (simulates restart)
    async def _setup():
        async with async_session() as db:
            session = await create_training_session(db, training_user.id, "training_standard")
            session.discord_notified_at = datetime.now(UTC)
            await db.commit()
            await db.refresh(session)
            return str(session.id), session.mod_token

    sid, token = asyncio.run(_setup())

    training_manager.rooms.clear()
    with (
        TestClient(app, raise_server_exceptions=False) as client,
        patch(
            "speedfog_racing.websocket.training.mod.send_training_live_notification"
        ) as mock_notify,
    ):
        with client.websocket_connect(f"/ws/training/{sid}") as ws:
            ws.send_json({"type": "auth", "mod_token": token})
            ws.receive_json()  # auth_ok
            ws.receive_json()  # race_start

        mock_notify.assert_not_called()
    training_manager.rooms.clear()


def test_training_boss_kill_lands_on_the_nodes_latest_visit(
    training_ws_client, training_session_data, async_session
):
    """A boss defeat flag stamps the kill on the node's latest visit and the
    spectator gets the zone_history snapshot carrying it."""
    import copy
    import uuid as _uuid

    sid = training_session_data["session_id"]
    token = training_session_data["mod_token"]
    boss_flag = 10000800

    async def _patch_graph() -> tuple[int, str]:
        async with async_session() as db:
            seed = (await db.execute(select(Seed))).scalars().one()
            graph = copy.deepcopy(seed.graph_json)
            fog_flag, node_id = next(
                (int(f), n)
                for f, n in graph["event_map"].items()
                if int(f) != graph["finish_event"]
            )
            graph["nodes"][node_id]["type"] = "boss_arena"
            graph["nodes"][node_id]["defeat_flag"] = boss_flag
            seed.graph_json = graph
            await db.commit()
            return fog_flag, node_id

    fog_flag, node_id = asyncio.run(_patch_graph())

    with training_ws_client.websocket_connect(f"/ws/training/{sid}/spectate") as ws_spec:
        ws_spec.send_json({"type": "auth"})
        ws_spec.receive_json()  # race_state
        with training_ws_client.websocket_connect(f"/ws/training/{sid}") as ws_mod:
            ws_mod.send_json({"type": "auth", "mod_token": token})
            auth_ok = ws_mod.receive_json()
            assert auth_ok["type"] == "auth_ok"
            # The mod watches only the flags its seed names.
            assert auth_ok["seed"]["boss_flags"] == [boss_flag]
            ws_mod.receive_json()  # race_start
            ws_spec.receive_json()  # leaderboard_update (mod_connected)

            ws_mod.send_json({"type": "status_update", "igt_ms": 1000, "death_count": 0})
            ws_mod.send_json({"type": "event_flag", "flag_id": fog_flag, "igt_ms": 5000})
            ws_mod.send_json(
                {"type": "event_flag", "flag_id": boss_flag, "igt_ms": 9000, "message_id": 4}
            )
            ack = ws_mod.receive_json()
            while ack["type"] != "event_flag_ack":
                ack = ws_mod.receive_json()
            assert ack["message_id"] == 4

            snapshot = ws_spec.receive_json()
            while not (
                snapshot["type"] == "zone_history"
                and any("boss_kill_igt_ms" in e for e in snapshot["history"])
            ):
                snapshot = ws_spec.receive_json()
            assert snapshot["history"][-1]["node_id"] == node_id
            assert snapshot["history"][-1]["boss_kill_igt_ms"] == 9000
            assert len(snapshot["history"]) == 2

    async def _check():
        async with async_session() as db:
            s = (
                await db.execute(
                    select(TrainingSession).where(TrainingSession.id == _uuid.UUID(sid))
                )
            ).scalar_one()
            assert s.igt_ms == 9000

    asyncio.run(_check())
