"""Dashboard embebido en Chatwoot: validación de admin por API + CSP frame-ancestors."""
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.requests import Request

from app.routers import dashboard as dashboard_mod
from app.routers.dashboard import (
    COOKIE_NAME,
    is_dashboard_embed,
    is_embedded_view,
    require_dashboard_auth,
    templates,
    verify_chatwoot_admin,
)


def _request(
    path: str = "/dashboard/overview",
    *,
    headers: dict | None = None,
    cookies: dict | None = None,
) -> Request:
    hdrs = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if cookies:
        cookie_header = "; ".join(f"{k}={v}" for k, v in cookies.items())
        hdrs.append((b"cookie", cookie_header.encode()))
    scope = {
        "type": "http",
        "method": "GET",
        "path": path,
        "headers": hdrs,
        "query_string": b"",
        "client": ("127.0.0.1", 12345),
        "scheme": "https",
        "server": ("test", 443),
    }
    return Request(scope)


@pytest.fixture
def embed_settings(monkeypatch):
    monkeypatch.setenv("ADMIN_API_TOKEN", "admin")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://x:x@localhost/x")
    monkeypatch.setenv(
        "DASHBOARD_EMBED_ORIGINS",
        "https://chatwoot.init.com.mx,https://chatwoot.giacerero.com",
    )
    monkeypatch.setenv("CHATWOOT_BASE_URL", "https://chatwoot.giacerero.com")
    monkeypatch.setenv("CHATWOOT_ACCOUNT_ID", "2")
    from app.core.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _mock_httpx_profile(monkeypatch, status_code: int, payload: dict | None = None):
    mock_resp = MagicMock()
    mock_resp.status_code = status_code
    mock_resp.json.return_value = payload if payload is not None else {}

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.get.return_value = mock_resp

    monkeypatch.setattr(dashboard_mod.httpx, "AsyncClient", lambda **kwargs: mock_client)
    return mock_client


def test_is_dashboard_embed_chatwoot_iframe(embed_settings):
    req = _request(
        headers={
            "Referer": "https://chatwoot.init.com.mx/app/accounts/2",
            "Sec-Fetch-Dest": "iframe",
        }
    )
    assert is_dashboard_embed(req) is True


def test_is_dashboard_embed_giacerero(embed_settings):
    req = _request(
        headers={
            "Referer": "https://chatwoot.giacerero.com/app/accounts/2/dashboard",
            "Sec-Fetch-Dest": "iframe",
        }
    )
    assert is_dashboard_embed(req) is True


def test_is_dashboard_embed_rejects_top_level(embed_settings):
    req = _request(
        headers={
            "Referer": "https://chatwoot.init.com.mx/app/accounts/2",
            "Sec-Fetch-Dest": "document",
        }
    )
    assert is_dashboard_embed(req) is False


def test_is_dashboard_embed_rejects_other_origin(embed_settings):
    req = _request(
        headers={
            "Referer": "https://evil.example/page",
            "Sec-Fetch-Dest": "iframe",
        }
    )
    assert is_dashboard_embed(req) is False


@pytest.mark.asyncio
async def test_require_auth_rejects_referer_only_embed_without_cookie(embed_settings):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        r = await client.get(
            "/dashboard/knowledge",
            headers={
                "Referer": "https://chatwoot.giacerero.com/",
                "Sec-Fetch-Dest": "iframe",
            },
            follow_redirects=False,
        )
    assert r.status_code == 303
    assert "/dashboard" in r.headers.get("location", "")


@pytest.mark.asyncio
async def test_require_auth_redirects_without_embed(embed_settings):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        r = await client.get("/dashboard/knowledge", follow_redirects=False)
    assert r.status_code == 303
    assert "/dashboard" in r.headers.get("location", "")


@pytest.mark.asyncio
async def test_verify_chatwoot_admin_checks_account_role(embed_settings, monkeypatch):
    mock_client = _mock_httpx_profile(
        monkeypatch,
        200,
        {
            "role": "administrator",
            "accounts": [
                {"id": 1, "role": "agent"},
                {"id": 2, "role": "administrator"},
            ],
        },
    )
    ok = await verify_chatwoot_admin(
        "https://chatwoot.giacerero.com",
        access_token="tok",
        client="cli",
        uid="admin@giacerero.com",
        account_id=2,
    )
    assert ok is True
    mock_client.get.assert_awaited_once()
    call_url = mock_client.get.call_args.args[0]
    assert call_url == "https://chatwoot.giacerero.com/api/v1/profile"

    # Admin solo en cuenta 1 (no en CHATWOOT_ACCOUNT_ID=2) -> rechazado
    _mock_httpx_profile(
        monkeypatch,
        200,
        {
            "role": "administrator",
            "accounts": [
                {"id": 1, "role": "administrator"},
                {"id": 2, "role": "agent"},
            ],
        },
    )
    assert (
        await verify_chatwoot_admin(
            "https://chatwoot.giacerero.com",
            access_token="tok",
            client="cli",
            uid="agent@giacerero.com",
            account_id=1,
        )
        is False
    )


@pytest.mark.asyncio
async def test_embed_auth_allows_chatwoot_admin(embed_settings, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    _mock_httpx_profile(
        monkeypatch,
        200,
        {"accounts": [{"id": 2, "role": "administrator"}]},
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        r = await client.post(
            "/dashboard/embed-auth",
            headers={
                "Origin": "https://chatwoot.giacerero.com",
                "Sec-Fetch-Dest": "iframe",
            },
            data={
                "access_token": "tok",
                "client": "cli",
                "uid": "admin@giacerero.com",
                "account_id": "2",
                "next": "/dashboard/overview",
            },
            follow_redirects=False,
        )
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard/overview"
    assert COOKIE_NAME in r.cookies
    csp = r.headers.get("content-security-policy", "")
    assert "frame-ancestors" in csp
    assert "https://chatwoot.giacerero.com" in csp


@pytest.mark.asyncio
async def test_embed_auth_rejects_chatwoot_agent(embed_settings, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    _mock_httpx_profile(
        monkeypatch,
        200,
        {"accounts": [{"id": 2, "role": "agent"}]},
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        r = await client.post(
            "/dashboard/embed-auth",
            headers={
                "Origin": "https://chatwoot.giacerero.com",
                "Sec-Fetch-Dest": "iframe",
            },
            data={
                "access_token": "tok",
                "client": "cli",
                "uid": "agent@giacerero.com",
                "account_id": "2",
            },
            follow_redirects=False,
        )
    assert r.status_code == 403
    assert r.cookies.get(COOKIE_NAME, "") == ""


@pytest.mark.asyncio
async def test_embed_auth_rejects_untrusted_origin_or_top_level(embed_settings, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    _mock_httpx_profile(
        monkeypatch,
        200,
        {"accounts": [{"id": 2, "role": "administrator"}]},
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        r_evil = await client.post(
            "/dashboard/embed-auth",
            headers={"Origin": "https://evil.example", "Sec-Fetch-Dest": "iframe"},
            data={"access_token": "tok", "client": "cli", "uid": "admin@giacerero.com"},
            follow_redirects=False,
        )
        r_top = await client.post(
            "/dashboard/embed-auth",
            headers={
                "Origin": "https://chatwoot.giacerero.com",
                "Sec-Fetch-Dest": "document",
            },
            data={"access_token": "tok", "client": "cli", "uid": "admin@giacerero.com"},
            follow_redirects=False,
        )
    assert r_evil.status_code == 403
    assert r_top.status_code == 403


@pytest.mark.asyncio
async def test_embed_auth_sanitizes_open_redirect(embed_settings, monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    _mock_httpx_profile(
        monkeypatch,
        200,
        {"accounts": [{"id": 2, "role": "administrator"}]},
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="https://test") as client:
        r = await client.post(
            "/dashboard/embed-auth",
            headers={
                "Origin": "https://chatwoot.giacerero.com",
                "Sec-Fetch-Dest": "iframe",
            },
            data={
                "access_token": "tok",
                "client": "cli",
                "uid": "admin@giacerero.com",
                "next": "https://evil.example/phish",
            },
            follow_redirects=False,
        )
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard/overview"


def test_is_embedded_view_detects_iframe_navigation(embed_settings):
    # Navegación interna dentro del iframe: Referer ya es el propio dashboard,
    # pero el navegador mantiene Sec-Fetch-Dest: iframe.
    req = _request(
        "/dashboard/leads",
        headers={
            "Referer": "https://leads.giacerero.com/dashboard/overview",
            "Sec-Fetch-Dest": "iframe",
        },
    )
    assert is_embedded_view(req) is True

    top_req = _request(
        "/dashboard/leads",
        headers={
            "Referer": "https://leads.giacerero.com/dashboard/overview",
            "Sec-Fetch-Dest": "document",
        },
    )
    assert is_embedded_view(top_req) is False


def test_base_template_hides_logout_when_embedded(embed_settings):
    embed_req = _request(
        "/dashboard/overview",
        headers={
            "Referer": "https://chatwoot.giacerero.com/app/accounts/2",
            "Sec-Fetch-Dest": "iframe",
        },
    )
    embed_html = templates.get_template("base.html").render(
        {"request": embed_req, "active_nav": "overview"}
    )
    assert "logout-modal" not in embed_html
    assert "/dashboard/logout" not in embed_html

    top_req = _request(
        "/dashboard/overview",
        headers={"Sec-Fetch-Dest": "document"},
    )
    top_html = templates.get_template("base.html").render(
        {"request": top_req, "active_nav": "overview"}
    )
    assert "logout-modal" in top_html
    assert "/dashboard/logout" in top_html
