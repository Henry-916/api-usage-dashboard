import httpx
import pytest
import asyncio

from app.browser_auth import BrowserCredentials
from app.config import ProviderConfig
from app.provider import UsageProviderClient


class FakeCredentialSource:
    def __init__(self, authorization: str | None, refreshed: str | None = None, device_id: str | None = None):
        self.credentials = BrowserCredentials(authorization=authorization, device_id=device_id) if authorization else None
        self.refreshed = refreshed
        self.refresh_count = 0

    async def get_credentials(self, _: str): return self.credentials
    async def refresh_credentials(self, _: str, stale_authorization: str | None = None):
        self.refresh_count += 1
        if self.refreshed: self.credentials = BrowserCredentials(authorization=self.refreshed)
        return self.credentials


def config(*, device=False):
    return ProviderConfig(slug="test",name="Test",base_url="https://example.test/api/v1",dashboard_url="https://example.test/dashboard",currency_label="credits",cost_group="test-cost",requires_device_id=device)


def test_provider_config_has_no_secret_fields():
    cfg=config(); assert not hasattr(cfg,"bearer_token"); assert not hasattr(cfg,"token_env")


@pytest.mark.asyncio
async def test_snapshot_and_usage_parsing():
    auth=FakeCredentialSource("Bearer secret",device_id="device-123")
    def handler(request:httpx.Request)->httpx.Response:
        assert request.headers["Authorization"]=="Bearer secret"; assert request.headers["X-Device-ID"]=="device-123"
        if request.url.path.endswith("/auth/me"): return httpx.Response(200,json={"data":{"balance":12.5}})
        if request.url.path.endswith("/usage/dashboard/stats"): return httpx.Response(200,json={"data":{"today_actual_cost":1.25,"today_requests":7,"today_tokens":3210,"rpm":2,"tpm":1200}})
        if request.url.path.endswith("/usage"): return httpx.Response(200,json={"data":{"items":[{"id":1,"created_at":"2026-08-27T00:00:00+08:00","api_key":{"name":"coding"},"group":{"name":"XAI Grok-build"},"model":"gpt-test","reasoning_effort":"high","input_tokens":100,"output_tokens":20,"cache_read_tokens":30,"cache_creation_tokens":40,"actual_cost":0.01,"total_cost":0.02,"first_token_ms":450.5,"duration_ms":900}],"total":1}})
        return httpx.Response(404)
    client=UsageProviderClient(config(device=True),auth,transport=httpx.MockTransport(handler)); snapshot=await client.get_snapshot(); records=await client.get_recent_usage(limit=5); await client.close()
    assert snapshot.balance==12.5; assert snapshot.today_actual_cost==1.25; assert records[0].group=="XAI Grok-build"; assert records[0].reasoning_effort=="high"; assert records[0].cache_creation_tokens==40; assert records[0].actual_cost==0.01; assert records[0].first_token_ms==450.5; assert records[0].duration_ms==900


@pytest.mark.asyncio
async def test_models_contract_excludes_model_and_sets_requested_source():
    auth=FakeCredentialSource("Bearer secret")
    def handler(request:httpx.Request)->httpx.Response:
        params=request.url.params
        assert params["start_date"]=="2026-08-26"; assert params["end_date"]=="2026-08-27"; assert "model" not in params; assert params["group_id"]=="group-a"; assert params.get_list("timezone")==["Asia/Shanghai"]
        if request.url.path.endswith("/usage/dashboard/models"):
            assert params["model_source"]=="requested"
            return httpx.Response(200,json={"data":{"models":[{"model":"gpt-test","requests":"4","total_tokens":"1200","input_tokens":"700","output_tokens":"100","cache_creation_tokens":"50","cache_read_tokens":"350","actual_cost":"0.25","cost":"0.50"}]}})
        if request.url.path.endswith("/usage"):
            assert "model_source" not in params; assert params["page"]=="1"; assert params["page_size"]=="100"
            return httpx.Response(200,json={"data":{"items":[{"requested_model":"gpt-test","input_cost":"0.20","output_cost":"0.10","cache_creation_cost":"0.05","cache_read_cost":"0.15","total_cost":"0.50","actual_cost":"0.25"}],"total":1,"pages":1}})
        return httpx.Response(404)
    client=UsageProviderClient(config(),auth,transport=httpx.MockTransport(handler)); rows=await client.get_dashboard_models(start_date="2026-08-26",end_date="2026-08-27",filters={"model":"must-not-leak","model_source":"other","group_id":"group-a"}); await client.close()
    row=rows[0]; assert row.model=="gpt-test"; assert row.actual_cost==0.25
    assert (row.input_tokens,row.output_tokens,row.cache_creation_tokens,row.cache_read_tokens)==(700,100,50,350)
    assert row.input_actual_cost==0.10; assert row.output_actual_cost==0.05; assert row.cache_creation_actual_cost==0.025; assert row.cache_read_actual_cost==0.075


@pytest.mark.asyncio
async def test_model_breakdown_scan_is_capped_and_truncated_costs_stay_unknown():
    auth=FakeCredentialSource("Bearer secret")
    usage_calls=0
    def handler(request:httpx.Request)->httpx.Response:
        nonlocal usage_calls
        if request.url.path.endswith("/usage/dashboard/models"):
            return httpx.Response(200,json={"data":{"models":[{"model":"gpt-test","requests":600,"total_tokens":6000,"actual_cost":6,"cost":12}]}})
        if request.url.path.endswith("/usage"):
            usage_calls += 1
            items=[{"requested_model":"gpt-test","input_cost":1,"output_cost":1,"cache_creation_cost":0,"cache_read_cost":0,"total_cost":2,"actual_cost":1} for _ in range(100)]
            return httpx.Response(200,json={"data":{"items":items,"total":600,"pages":6}})
        return httpx.Response(404)
    client=UsageProviderClient(config(),auth,transport=httpx.MockTransport(handler)); rows=await client.get_dashboard_models(start_date="2026-08-26",end_date="2026-08-27"); await client.close()
    assert usage_calls==5
    row=rows[0]; assert row.input_actual_cost is None; assert row.output_actual_cost is None; assert row.cache_creation_actual_cost is None; assert row.cache_read_actual_cost is None


@pytest.mark.asyncio
async def test_trend_contract_sets_explicit_model_and_include_flags():
    auth=FakeCredentialSource("Bearer secret")
    def handler(request:httpx.Request)->httpx.Response:
        params=request.url.params; assert params["model"]=="gpt-test"; assert params["granularity"]=="hour"; assert params["include_trend"]=="true"; assert params["include_model_stats"]=="false"; assert params["include_group_stats"]=="false"; assert params["api_key_id"]=="key-1"; assert params.get_list("timezone")==["Asia/Shanghai"]
        return httpx.Response(200,json={"data":{"trend":[{"date":"2026-08-27 01:00","input_tokens":10,"output_tokens":2,"cache_creation_tokens":None,"cache_read_tokens":20,"actual_cost":None,"cost":"0.5"}]}})
    client=UsageProviderClient(config(),auth,transport=httpx.MockTransport(handler)); rows=await client.get_token_trend(start_date="2026-08-26",end_date="2026-08-27",granularity="hour",model="gpt-test",filters={"model":"wrong","granularity":"day","api_key_id":"key-1"}); await client.close()
    assert rows[0].cache_creation_tokens==0; assert rows[0].actual_cost is None; assert rows[0].standard_cost==0.5


@pytest.mark.asyncio
async def test_latest_usage_model_uses_range_and_one_row():
    auth=FakeCredentialSource("Bearer secret")
    def handler(request:httpx.Request)->httpx.Response:
        params=request.url.params; assert params["page_size"]=="1"; assert params["start_date"]=="2026-08-26"; assert params["end_date"]=="2026-08-27"; assert params["sort_by"]=="created_at"; assert params["sort_order"]=="desc"
        return httpx.Response(200,json={"data":{"items":[{"created_at":"2026-08-27T10:00:00+08:00","model":"gpt-newest"}]}})
    client=UsageProviderClient(config(),auth,transport=httpx.MockTransport(handler)); record=await client.get_latest_usage_model(start_date="2026-08-26",end_date="2026-08-27"); await client.close(); assert record is not None; assert record.model=="gpt-newest"


@pytest.mark.asyncio
async def test_401_refreshes_browser_credentials_and_retries_new_endpoint():
    auth=FakeCredentialSource("Bearer expired",refreshed="Bearer fresh")
    def handler(request:httpx.Request)->httpx.Response:
        if request.headers["Authorization"]=="Bearer expired": return httpx.Response(401,json={"detail":"expired"})
        return httpx.Response(200,json={"data":{"models":[]}})
    client=UsageProviderClient(config(),auth,transport=httpx.MockTransport(handler)); result=await client.get_dashboard_models(start_date="2026-08-26",end_date="2026-08-27"); await client.close(); assert result==[]; assert auth.refresh_count==1


@pytest.mark.asyncio
async def test_trend_http_concurrency_is_limited_process_wide():
    active = 0
    maximum = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        if active == 6:
            started.set()
        await release.wait()
        active -= 1
        return httpx.Response(200, json={"data": {"trend": []}})

    clients = [
        UsageProviderClient(config(), FakeCredentialSource("Bearer secret"), transport=httpx.MockTransport(handler))
        for _ in range(12)
    ]
    requests = [
        asyncio.create_task(client.get_token_trend(start_date="2026-08-26", end_date="2026-08-27", granularity="hour", model="gpt-test"))
        for client in clients
    ]
    await asyncio.wait_for(started.wait(), timeout=1)
    await asyncio.sleep(0)
    assert maximum == 6
    release.set()
    await asyncio.gather(*requests)
    await asyncio.gather(*(client.close() for client in clients))


@pytest.mark.asyncio
async def test_trend_http_permit_releases_after_failure():
    calls = 0

    async def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("upstream unavailable")
        return httpx.Response(200, json={"data": {"trend": []}})

    client = UsageProviderClient(
        config(), FakeCredentialSource("Bearer secret"), transport=httpx.MockTransport(handler)
    )
    with pytest.raises(httpx.ConnectError):
        await client.get_token_trend(start_date="2026-08-26", end_date="2026-08-27", granularity="hour", model="gpt-test")
    assert await client.get_token_trend(
        start_date="2026-08-26", end_date="2026-08-27", granularity="hour", model="gpt-test"
    ) == []
    assert calls == 2
    await client.close()


@pytest.mark.asyncio
async def test_missing_browser_credentials_is_snapshot_error():
    auth=FakeCredentialSource(None); client=UsageProviderClient(config(),auth,transport=httpx.MockTransport(lambda _:httpx.Response(500))); snapshot=await client.get_snapshot(); await client.close(); assert snapshot.error=="login required"
