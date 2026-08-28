from datetime import datetime,timezone
import pytest
import app.service as service_module
from app.config import ProviderConfig
from app.db import SnapshotStore
from app.models import AccountSnapshot,ModelUsageStat,UsageRecord
from app.service import AnalyticsUnavailable,DashboardService,build_analytics_range


class FakeAuthManager:
    def status(self): return []


class FakeClient:
    def __init__(self,*,models=None,trend=None,latest=None,usage=None,error=None): self.models=models or []; self.trend=trend or []; self.latest=latest; self.usage=usage or []; self.error=error
    async def close(self): return None
    async def get_dashboard_models(self,**kwargs):
        if self.error: raise RuntimeError(self.error)
        return self.models
    async def get_token_trend(self,**kwargs):
        if self.error: raise RuntimeError(self.error)
        return self.trend
    async def get_latest_usage_model(self,**kwargs):
        if self.error: raise RuntimeError(self.error)
        return self.latest
    async def get_recent_usage(self,**kwargs):
        if self.error: raise RuntimeError(self.error)
        return self.usage


def cfg(slug): return ProviderConfig(slug=slug,name=slug,base_url=f"https://{slug}.test/api/v1",dashboard_url=f"https://{slug}.test/dashboard",currency_label="credits",cost_group=slug)
def make_snapshot(provider): return AccountSnapshot(provider=provider,provider_name=provider,currency_label="credits",collected_at=datetime.now(timezone.utc).isoformat())
def model(provider,name,tokens): return ModelUsageStat(provider=provider,provider_name=provider,model=name,requests=1,total_tokens=tokens,actual_cost=1.0,standard_cost=2.0,cost_group=provider,currency_label="credits")
def latest(provider,model_name,created_at,group=None): return UsageRecord(provider=provider,provider_name=provider,id=1,created_at=created_at,api_key_name=None,model=model_name,reasoning_effort=None,endpoint=None,request_type=None,billing_mode=None,input_tokens=None,output_tokens=None,cache_read_tokens=None,cache_creation_tokens=None,actual_cost=None,total_cost=None,first_token_ms=None,duration_ms=None,group=group)


@pytest.mark.asyncio
async def test_recent_usage_merges_orders_limits_and_injects_cost_groups(tmp_path):
    providers=(cfg("uuapi"),cfg("yundu"),cfg("mytokk")); clients={
        "uuapi":FakeClient(usage=[latest("uuapi","alpha","2026-08-27T08:00:00+08:00","XAI Grok-build")]),
        "yundu":FakeClient(usage=[latest("yundu","beta","2026-08-27T09:00:00+08:00")]),
        "mytokk":FakeClient(usage=[latest("mytokk","gamma","2026-08-27T07:00:00+08:00")]),
    }; service=DashboardService(SnapshotStore(tmp_path/"usage.db"),FakeAuthManager(),clients=clients,providers=providers)
    response=await service.recent_usage(limit=2); await service.close()
    rows=response["items"]; assert response["partial"] is False
    assert [row["provider"] for row in rows]==["yundu","uuapi"]
    assert rows[1]["group"]=="XAI Grok-build"
    assert [row["cost_group"] for row in rows]==["yundu","uuapi"]


@pytest.mark.asyncio
async def test_recent_usage_partial_failure_preserves_successes_and_reports_partial(tmp_path):
    providers=(cfg("uuapi"),cfg("yundu"),cfg("mytokk")); clients={
        "uuapi":FakeClient(usage=[latest("uuapi","alpha","2026-08-27T08:00:00+08:00")]),
        "yundu":FakeClient(error="login required"),
        "mytokk":FakeClient(usage=[latest("mytokk","gamma","2026-08-27T07:00:00+08:00")]),
    }; service=DashboardService(SnapshotStore(tmp_path/"usage.db"),FakeAuthManager(),clients=clients,providers=providers)
    response=await service.recent_usage(limit=10); await service.close()
    assert response["partial"] is True
    assert [row["provider"] for row in response["items"]]==["uuapi","mytokk"]
    status={item["slug"]:item for item in response["providers"]}; assert status["yundu"]=={"slug":"yundu","ok":False,"error":"login required"}
    assert status["uuapi"]["ok"] is True and status["mytokk"]["ok"] is True


@pytest.mark.asyncio
async def test_recent_usage_all_providers_failed_raises_analytics_unavailable(tmp_path):
    providers=(cfg("uuapi"),cfg("yundu"),cfg("mytokk")); service=DashboardService(SnapshotStore(tmp_path/"usage.db"),FakeAuthManager(),clients={item.slug:FakeClient(error="boom") for item in providers},providers=providers)
    with pytest.raises(AnalyticsUnavailable) as exc: await service.recent_usage(limit=5)
    await service.close(); assert exc.value.payload["items"]==[]; assert exc.value.payload["partial"] is True
    assert all(not item["ok"] for item in exc.value.payload["providers"])


@pytest.mark.asyncio
async def test_dashboard_orders_existing_snapshots_by_configured_provider_order(tmp_path):
    providers=(cfg("uuapi"),cfg("yundu"),cfg("mytokk")); store=SnapshotStore(tmp_path/"usage.db"); await store.init(); await store.save_many([make_snapshot("mytokk"),make_snapshot("uuapi"),make_snapshot("yundu")]); service=DashboardService(store,FakeAuthManager(),clients={item.slug:FakeClient() for item in providers},providers=providers); rows=await service.dashboard(); await service.close(); assert [row["provider"] for row in rows]==["uuapi","yundu","mytokk"]


@pytest.mark.asyncio
async def test_dashboard_injects_cost_group_for_cached_snapshots(tmp_path):
    providers=(cfg("uuapi"),cfg("yundu")); store=SnapshotStore(tmp_path/"usage.db"); await store.init(); await store.save_many([make_snapshot("uuapi"),make_snapshot("yundu")])
    service=DashboardService(store,FakeAuthManager(),clients={item.slug:FakeClient() for item in providers},providers=providers)
    rows=await service.dashboard(); await service.close()
    groups={row["provider"]:row["cost_group"] for row in rows}
    assert groups=={"uuapi":"uuapi","yundu":"yundu"}
    assert all("cost_group" in row for row in rows)


@pytest.mark.asyncio
async def test_models_partial_result_preserves_provider_errors_and_uses_latest_model(tmp_path,monkeypatch):
    monkeypatch.setattr(service_module,"DEFAULT_TREND_MODEL",None); providers=(cfg("uuapi"),cfg("yundu"),cfg("mytokk")); clients={"uuapi":FakeClient(models=[model("uuapi","alpha",100)],latest=latest("uuapi","alpha","2026-08-27T08:00:00+08:00")),"yundu":FakeClient(error="login required"),"mytokk":FakeClient(models=[model("mytokk","beta",500)],latest=latest("mytokk","beta","2026-08-27T09:00:00+08:00"))}; service=DashboardService(SnapshotStore(tmp_path/"usage.db"),FakeAuthManager(),clients=clients,providers=providers); response=await service.analytics_models(); await service.close(); assert response["partial"] is True; assert response["recommended_model"]=="beta"; assert {item["model"] for item in response["items"]}=={"alpha","beta"}; status={item["slug"]:item for item in response["providers"]}; assert status["yundu"]=={"slug":"yundu","ok":False,"error":"login required"}


@pytest.mark.asyncio
async def test_models_range_is_today_and_trend_range_spans_two_days(tmp_path):
    providers=(cfg("uuapi"),); clients={"uuapi":FakeClient(models=[model("uuapi","alpha",100)],trend=[])}; service=DashboardService(SnapshotStore(tmp_path/"usage.db"),FakeAuthManager(),clients=clients,providers=providers)
    models_resp=await service.analytics_models(); trend_resp=await service.analytics_token_trend(model="alpha"); await service.close()
    m_start=datetime.fromisoformat(models_resp["range"]["start_date"]).date(); m_end=datetime.fromisoformat(models_resp["range"]["end_date"]).date(); assert m_start==m_end
    t_start=datetime.fromisoformat(trend_resp["range"]["start_date"]).date(); t_end=datetime.fromisoformat(trend_resp["range"]["end_date"]).date(); assert (t_end-t_start).days==1


@pytest.mark.asyncio
async def test_all_providers_failed_is_not_empty_success(tmp_path):
    providers=(cfg("uuapi"),cfg("yundu"),cfg("mytokk")); service=DashboardService(SnapshotStore(tmp_path/"usage.db"),FakeAuthManager(),clients={item.slug:FakeClient(error="boom") for item in providers},providers=providers)
    with pytest.raises(AnalyticsUnavailable) as exc: await service.analytics_models()
    await service.close(); assert exc.value.payload["items"]==[]; assert exc.value.payload["partial"] is True; assert all(not item["ok"] for item in exc.value.payload["providers"])


@pytest.mark.asyncio
async def test_empty_trend_is_success_but_one_provider_failure_is_partial(tmp_path):
    providers=(cfg("uuapi"),cfg("yundu"),cfg("mytokk")); clients={"uuapi":FakeClient(trend=[]),"yundu":FakeClient(error="bad schema"),"mytokk":FakeClient(trend=[])}; service=DashboardService(SnapshotStore(tmp_path/"usage.db"),FakeAuthManager(),clients=clients,providers=providers); response=await service.analytics_token_trend(model="gpt-x"); await service.close(); assert response["items"]==[]; assert response["partial"] is True; assert response["model"]=="gpt-x"


def test_build_analytics_range_uses_requested_timezone_and_rejects_invalid():
    result=build_analytics_range("UTC"); assert result["timezone"]=="UTC"; assert result["granularity"]=="hour"; start=datetime.fromisoformat(result["start_date"]).date(); end=datetime.fromisoformat(result["end_date"]).date(); assert (end-start).days==1
    today=build_analytics_range("UTC",days=0); assert today["timezone"]=="UTC"; assert today["granularity"]=="hour"; assert today["start_date"]==today["end_date"]
    with pytest.raises(ValueError): build_analytics_range("Mars/Olympus")
