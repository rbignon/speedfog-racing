"""Tests for user overlay settings API."""

import os

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ["SECRET_KEY"] = "test-secret-key"

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from speedfog_racing.database import Base, get_db
from speedfog_racing.main import app
from speedfog_racing.models import User, generate_token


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
async def user_with_token(async_session):
    """Create a user in the DB and return (user, token)."""
    async with async_session() as db:
        token = generate_token()
        user = User(
            twitch_id="twitch_settings",
            twitch_username="settingsuser",
            twitch_display_name="Settings User",
            api_token=token,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user, token


@pytest.fixture
def test_client(async_session):
    async def override_get_db():
        async with async_session() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    client = AsyncClient(transport=transport, base_url="http://test")
    yield client
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_update_overlay_settings(test_client, user_with_token):
    """PATCH /users/me/settings updates overlay_settings."""
    _, token = user_with_token
    async with test_client as client:
        response = await client.patch(
            "/api/users/me/settings",
            json={"font_size": 24.0},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["overlay_settings"]["font_size"] == 24.0


@pytest.mark.asyncio
async def test_the_relay_music_setting_is_saved_and_survives_another_update(
    test_client, user_with_token
):
    """A False value is kept (not read as unset), and merges both ways with other settings."""
    _, token = user_with_token
    headers = {"Authorization": f"Bearer {token}"}
    async with test_client as client:
        response = await client.patch(
            "/api/users/me/settings", json={"relay_boss_music": False}, headers=headers
        )
        assert response.status_code == 200
        assert response.json()["overlay_settings"] == {"relay_boss_music": False}
        response = await client.patch(
            "/api/users/me/settings", json={"font_size": 24.0}, headers=headers
        )
        assert response.json()["overlay_settings"] == {
            "relay_boss_music": False,
            "font_size": 24.0,
        }
        response = await client.patch(
            "/api/users/me/settings", json={"relay_boss_music": True}, headers=headers
        )
        assert response.json()["overlay_settings"] == {
            "relay_boss_music": True,
            "font_size": 24.0,
        }


@pytest.mark.asyncio
async def test_update_overlay_settings_validates_range(test_client, user_with_token):
    """PATCH /users/me/settings rejects out-of-range font_size."""
    _, token = user_with_token
    async with test_client as client:
        response = await client.patch(
            "/api/users/me/settings",
            json={"font_size": 200.0},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 422


@pytest.mark.asyncio
async def test_leaderboard_mode_sits_beside_font_size(test_client, user_with_token):
    """A string setting merges with the numeric one and reads back from /auth/me."""
    _, token = user_with_token
    async with test_client as client:
        await client.patch(
            "/api/users/me/settings",
            json={"font_size": 24.0},
            headers={"Authorization": f"Bearer {token}"},
        )
        response = await client.patch(
            "/api/users/me/settings",
            json={"leaderboard_mode": "top"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["overlay_settings"] == {
            "font_size": 24.0,
            "leaderboard_mode": "top",
        }
        response = await client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["overlay_settings"] == {
            "font_size": 24.0,
            "leaderboard_mode": "top",
        }


@pytest.mark.asyncio
async def test_update_overlay_settings_rejects_unknown_leaderboard_mode(
    test_client, user_with_token
):
    """PATCH /users/me/settings rejects a layout the mod does not know."""
    _, token = user_with_token
    async with test_client as client:
        response = await client.patch(
            "/api/users/me/settings",
            json={"leaderboard_mode": "compact"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 422


@pytest.mark.asyncio
async def test_update_overlay_settings_merges(test_client, user_with_token):
    """PATCH /users/me/settings merges with existing settings."""
    _, token = user_with_token
    async with test_client as client:
        # First set font_size
        await client.patch(
            "/api/users/me/settings",
            json={"font_size": 20.0},
            headers={"Authorization": f"Bearer {token}"},
        )
        # Then update again, should still have font_size
        response = await client.patch(
            "/api/users/me/settings",
            json={"font_size": 22.0},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["overlay_settings"]["font_size"] == 22.0


@pytest.mark.asyncio
async def test_update_overlay_settings_persists_after_change(test_client, user_with_token):
    """PATCH /users/me/settings persists updated value to DB (not just in-memory)."""
    _, token = user_with_token
    async with test_client as client:
        # First set
        await client.patch(
            "/api/users/me/settings",
            json={"font_size": 20.0},
            headers={"Authorization": f"Bearer {token}"},
        )
        # Second set (update existing)
        await client.patch(
            "/api/users/me/settings",
            json={"font_size": 22.0},
            headers={"Authorization": f"Bearer {token}"},
        )
        # Verify via GET that the DB actually has the new value
        response = await client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["overlay_settings"]["font_size"] == 22.0


@pytest.mark.asyncio
async def test_get_me_includes_overlay_settings(test_client, user_with_token):
    """/auth/me includes overlay_settings."""
    _, token = user_with_token
    async with test_client as client:
        await client.patch(
            "/api/users/me/settings",
            json={"font_size": 24.0},
            headers={"Authorization": f"Bearer {token}"},
        )
        response = await client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["overlay_settings"] == {"font_size": 24.0}


@pytest.mark.asyncio
async def test_get_me_overlay_settings_null_by_default(test_client, async_session):
    """/auth/me returns null overlay_settings for new users."""
    async with async_session() as db:
        token = generate_token()
        user = User(
            twitch_id="twitch_fresh",
            twitch_username="freshuser",
            twitch_display_name="Fresh User",
            api_token=token,
        )
        db.add(user)
        await db.commit()

    async with test_client as client:
        response = await client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["overlay_settings"] is None


@pytest.mark.asyncio
async def test_auth_me_returns_a_boolean_setting_as_a_boolean(test_client, user_with_token):
    """/auth/me must not narrow a stored boolean to a number (false read back as 0.0)."""
    _, token = user_with_token
    headers = {"Authorization": f"Bearer {token}"}
    async with test_client as client:
        await client.patch(
            "/api/users/me/settings",
            json={"relay_boss_music": False, "font_size": 24.0},
            headers=headers,
        )
        response = await client.get("/api/auth/me", headers=headers)
        settings = response.json()["overlay_settings"]
        assert settings["relay_boss_music"] is False
        assert settings["font_size"] == 24.0
        assert not isinstance(settings["font_size"], bool)
