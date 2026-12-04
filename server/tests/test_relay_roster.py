"""The relay roster: each member's level data, for the cast's Teams scene."""

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from speedfog_racing.database import Base, get_db
from speedfog_racing.main import app
from speedfog_racing.models import (
    Participant,
    ParticipantStatus,
    PlayerTraitScores,
    Race,
    RaceStatus,
    RunMode,
    Seed,
    SeedStatus,
    TrainingSession,
    TrainingSessionStatus,
    User,
    UserRole,
)
from speedfog_racing.services.stats_service import MIN_RACES_FOR_TRAITS
from speedfog_racing.services.user_stats_service import count_played_runs
from tests.relay_fixtures import make_relay_race

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def ro_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def ro_session(ro_engine):
    return async_sessionmaker(ro_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
def ro_client(ro_session):
    async def override_get_db():
        async with ro_session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    yield client
    app.dependency_overrides.clear()


def _user(name: str, role: UserRole = UserRole.USER) -> User:
    return User(
        twitch_id=f"id_{name}",
        twitch_username=name,
        twitch_display_name=name.title(),
        api_token=f"token_{name}",
        role=role,
    )


def _seed(number: str, pool: str) -> Seed:
    return Seed(
        seed_number=number,
        pool_name=pool,
        graph_json={"nodes": [], "edges": [], "layers": []},
        total_layers=5,
        folder_path=f"/fake/{number}",
        status=SeedStatus.CONSUMED,
    )


async def _race_run(
    db: AsyncSession,
    organizer: User,
    user: User,
    seed: Seed,
    status: ParticipantStatus,
    igt_ms: int,
    **race_fields: object,
) -> None:
    race = Race(
        name="Race",
        organizer_id=organizer.id,
        seed_id=seed.id,
        status=RaceStatus.FINISHED,
        **race_fields,
    )
    db.add(race)
    await db.flush()
    db.add(Participant(race_id=race.id, user_id=user.id, status=status, igt_ms=igt_ms))
    await db.flush()


def _training(
    user: User, seed: Seed, status: TrainingSessionStatus, igt_ms: int
) -> TrainingSession:
    return TrainingSession(
        user_id=user.id, seed_id=seed.id, status=status, igt_ms=igt_ms, mode=RunMode.NORMAL
    )


@pytest.fixture
async def roster_race(ro_session):
    """Alpha: alice and bob; Beta: carol and dave. The race's pool is "standard"."""
    async with ro_session() as db:
        orga = _user("orga", UserRole.ORGANIZER)
        alice, bob, carol, dave = (_user(n) for n in ("alice", "bob", "carol", "dave"))
        db.add_all([orga, alice, bob, carol, dave])
        std = _seed("std_1", "standard")
        sprint = _seed("spr_1", "sprint")
        training = _seed("tr_std_1", "training_standard")
        db.add_all([std, sprint, training])
        await db.flush()

        # alice: two finished races and one finished training run in the pool,
        # plus a Speedrun race that stays out (not blind play).
        await _race_run(db, orga, alice, std, ParticipantStatus.FINISHED, 300_000)
        await _race_run(db, orga, alice, std, ParticipantStatus.FINISHED, 250_000)
        await _race_run(
            db, orga, alice, std, ParticipantStatus.FINISHED, 100_000, mode=RunMode.SPEEDRUN
        )
        db.add(_training(alice, training, TrainingSessionStatus.FINISHED, 200_000))
        # A trait computed while alice had fewer races than the floor.
        db.add(PlayerTraitScores(user_id=alice.id, rusher=4, dominant_trait="rusher"))
        # bob: one abandoned run in the pool, one abandoned with no IGT.
        await _race_run(db, orga, bob, std, ParticipantStatus.ABANDONED, 90_000)
        await _race_run(db, orga, bob, std, ParticipantStatus.ABANDONED, 0)
        # carol: training only, on a training seed of the pool and on the pool.
        db.add(_training(carol, training, TrainingSessionStatus.FINISHED, 400_000))
        db.add(_training(carol, std, TrainingSessionStatus.FINISHED, 450_000))
        # dave: enough finished races elsewhere for a trait.
        for i in range(MIN_RACES_FOR_TRAITS):
            await _race_run(db, orga, dave, sprint, ParticipantStatus.FINISHED, 500_000 + i)
        db.add(
            PlayerTraitScores(
                user_id=dave.id,
                explorer=7,
                dominant_trait="explorer",
                dominant_description="Top 10% among 40 players",
            )
        )
        await db.commit()
        race = await make_relay_race(db, orga, team_size=2, teams=[[alice, bob], [carol, dave]])
        return race, {u.twitch_username: u for u in (alice, bob, carol, dave)}


def _by_name(body: dict) -> dict[str, dict]:
    return {m["user"]["twitch_username"]: m for m in body["members"]}


async def test_pool_best_merges_races_and_training(ro_client, roster_race):
    race, _ = roster_race
    resp = await ro_client.get(f"/api/races/{race.id}/relay-roster")
    assert resp.status_code == 200
    body = resp.json()
    assert body["pool_name"] == "standard"
    members = _by_name(body)
    assert members["alice"]["pool_best_ms"] == 200_000
    assert members["alice"]["pool_runs"] == 3
    # An abandoned run counts as a run, never as a best.
    assert members["bob"]["pool_best_ms"] is None
    assert members["bob"]["pool_runs"] == 1
    # Training alone gives the training best, both training seeds counted.
    assert members["carol"]["pool_best_ms"] == 400_000
    assert members["carol"]["pool_runs"] == 2
    assert members["dave"]["pool_best_ms"] is None
    assert members["dave"]["pool_runs"] == 0


async def test_trait_needs_the_race_floor(ro_client, roster_race):
    race, _ = roster_race
    members = _by_name((await ro_client.get(f"/api/races/{race.id}/relay-roster")).json())
    assert members["alice"]["trait"] is None
    assert members["dave"]["trait"] == "explorer"
    assert members["dave"]["trait_description"] == "Top 10% among 40 players"


async def test_members_carry_their_team_and_race_count(ro_client, ro_session, roster_race):
    race, users = roster_race
    members = _by_name((await ro_client.get(f"/api/races/{race.id}/relay-roster")).json())
    teams = {t.name: str(t.id) for t in race.relay_teams}
    assert members["alice"]["relay_team_id"] == teams["Team 1"]
    assert members["dave"]["relay_team_id"] == teams["Team 2"]
    by_participant = {str(p.id): p.user_id for p in race.participants}
    for name, member in members.items():
        assert by_participant[member["participant_id"]] == users[name].id
        async with ro_session() as db:
            counts = await count_played_runs(db, users[name].id)
        assert member["race_count"] == counts.race_count
    assert members["alice"]["race_count"] == 3
    assert members["carol"]["race_count"] == 0


async def test_unknown_or_solo_race_is_404(ro_client, ro_session):
    async with ro_session() as db:
        orga = _user("orga2", UserRole.ORGANIZER)
        db.add(orga)
        seed = _seed("solo_1", "standard")
        db.add(seed)
        await db.flush()
        solo = Race(name="Solo", organizer_id=orga.id, seed_id=seed.id)
        db.add(solo)
        await db.commit()
        solo_id = solo.id
    assert (await ro_client.get(f"/api/races/{solo_id}/relay-roster")).status_code == 404
    unknown = "00000000-0000-4000-8000-000000000000"
    assert (await ro_client.get(f"/api/races/{unknown}/relay-roster")).status_code == 404


async def test_query_count_does_not_grow_with_the_field(ro_client, ro_session):
    async with ro_session() as db:
        orga = _user("orga3", UserRole.ORGANIZER)
        players = [_user(f"p{i}") for i in range(8)]
        db.add_all([orga, *players])
        await db.commit()
        small = await make_relay_race(db, orga, team_size=1, teams=[[players[0]], [players[1]]])
        big = await make_relay_race(
            db, orga, team_size=2, teams=[players[2:4], players[4:6], players[6:8]]
        )

    async def selects(race_id: object) -> int:
        statements: list[str] = []

        def capture(conn, cursor, statement, parameters, context, executemany):  # type: ignore[no-untyped-def]
            statements.append(statement)

        engine = ro_session.kw["bind"].sync_engine
        event.listen(engine, "before_cursor_execute", capture)
        try:
            resp = await ro_client.get(f"/api/races/{race_id}/relay-roster")
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert resp.status_code == 200
        return len([s for s in statements if s.lstrip().startswith("SELECT")])

    assert await selects(small.id) == await selects(big.id)
