import httpx
import pytest

from app.config import ProviderConfig
from app.provider import UsageProviderClient


@pytest.mark.asyncio
async def test_snapshot_and_usage_parsing(monkeypatch):
    monkeypatch.setenv("TEST_TOKEN", "secret")
    config = ProviderConfig(
        slug="test",
        name="Test",
        base_url="https://example.test/api/v1",
        token_env="TEST_TOKEN",
        currency_label="USD",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        if request.url.path.endswith("/auth/me"):
            return httpx.Response(200, json={"data": {"balance": 12.5}})
        if request.url.path.endswith("/usage/dashboard/stats"):
            return httpx.Response(200, json={"data": {
                "today_actual_cost": 1.25,
                "today_requests": 7,
                "today_tokens": 3210,
                "rpm": 2,
                "tpm": 1200,
            }})
        if request.url.path.endswith("/usage"):
            return httpx.Response(200, json={"data": {"items": [{
                "id": 1,
                "created_at": "2026-08-27T00:00:00+08:00",
                "api_key": {"name": "coding"},
                "model": "gpt-test",
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_tokens": 30,
                "actual_cost": 0.01,
                "duration_ms": 900,
            }], "total": 1}})
        return httpx.Response(404)

    client = UsageProviderClient(config, transport=httpx.MockTransport(handler))
    snapshot = await client.get_snapshot()
    records = await client.get_recent_usage(limit=5)
    await client.close()

    assert snapshot.balance == 12.5
    assert snapshot.today_actual_cost == 1.25
    assert snapshot.today_requests == 7
    assert len(records) == 1
    assert records[0].model == "gpt-test"
    assert records[0].api_key_name == "coding"


@pytest.mark.asyncio
async def test_auth_expiry_is_returned_as_snapshot_error(monkeypatch):
    monkeypatch.setenv("TEST_TOKEN", "expired")
    config = ProviderConfig(
        slug="test",
        name="Test",
        base_url="https://example.test/api/v1",
        token_env="TEST_TOKEN",
        currency_label="USD",
    )

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": "expired"})

    client = UsageProviderClient(config, transport=httpx.MockTransport(handler))
    snapshot = await client.get_snapshot()
    await client.close()

    assert snapshot.error == "authentication expired (401)"
