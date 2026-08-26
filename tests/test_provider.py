import httpx
import pytest

from app.browser_auth import BrowserCredentials
from app.config import ProviderConfig
from app.provider import UsageProviderClient


class FakeCredentialSource:
    def __init__(self, authorization: str | None, refreshed: str | None = None, device_id: str | None = None):
        self.credentials = (
            BrowserCredentials(authorization=authorization, device_id=device_id)
            if authorization
            else None
        )
        self.refreshed = refreshed
        self.refresh_count = 0

    async def get_credentials(self, _: str):
        return self.credentials

    async def refresh_credentials(self, _: str, stale_authorization: str | None = None):
        self.refresh_count += 1
        if self.refreshed:
            self.credentials = BrowserCredentials(authorization=self.refreshed)
        return self.credentials


def test_provider_config_has_no_secret_fields():
    config = ProviderConfig(
        slug="test",
        name="Test",
        base_url="https://example.test/api/v1",
        dashboard_url="https://example.test/dashboard",
        currency_label="USD",
    )
    assert not hasattr(config, "bearer_token")
    assert not hasattr(config, "token_env")


@pytest.mark.asyncio
async def test_snapshot_and_usage_parsing():
    config = ProviderConfig(
        slug="test",
        name="Test",
        base_url="https://example.test/api/v1",
        dashboard_url="https://example.test/dashboard",
        currency_label="USD",
        requires_device_id=True,
    )
    auth = FakeCredentialSource("Bearer secret", device_id="device-123")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer secret"
        assert request.headers["X-Device-ID"] == "device-123"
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

    client = UsageProviderClient(config, auth, transport=httpx.MockTransport(handler))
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
async def test_401_refreshes_browser_credentials_and_retries():
    config = ProviderConfig(
        slug="test",
        name="Test",
        base_url="https://example.test/api/v1",
        dashboard_url="https://example.test/dashboard",
        currency_label="USD",
    )
    auth = FakeCredentialSource("Bearer expired", refreshed="Bearer fresh")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["Authorization"] == "Bearer expired":
            return httpx.Response(401, json={"detail": "expired"})
        return httpx.Response(200, json={"data": {"balance": 9.5}})

    client = UsageProviderClient(config, auth, transport=httpx.MockTransport(handler))
    result = await client._get("/auth/me")
    await client.close()

    assert result["balance"] == 9.5
    assert auth.refresh_count == 1


@pytest.mark.asyncio
async def test_missing_browser_credentials_is_snapshot_error():
    config = ProviderConfig(
        slug="test",
        name="Test",
        base_url="https://example.test/api/v1",
        dashboard_url="https://example.test/dashboard",
        currency_label="USD",
    )
    auth = FakeCredentialSource(None)

    client = UsageProviderClient(
        config,
        auth,
        transport=httpx.MockTransport(lambda _: httpx.Response(500)),
    )
    snapshot = await client.get_snapshot()
    await client.close()

    assert snapshot.error == "login required"
