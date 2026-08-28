from app.browser_auth import BrowserAuthManager
from app.config import PROVIDERS
from pathlib import Path


def _manager():
    return BrowserAuthManager(PROVIDERS, profile_path=Path("data/browser-profile"))


def test_provider_for_url_matches_uuapi_net():
    m = _manager()
    result = m._provider_for_url("https://uuapi.net/api/v1/auth/me")
    assert result is not None and result.slug == "uuapi"


def test_provider_for_url_matches_yundu():
    m = _manager()
    result = m._provider_for_url("https://yundu.lol/api/v1/usage?page=1")
    assert result is not None and result.slug == "yundu"


def test_provider_for_url_matches_mytokk():
    m = _manager()
    result = m._provider_for_url("https://api.mytokk.com/api/v1/usage/dashboard/stats")
    assert result is not None and result.slug == "mytokk"


def test_provider_for_url_rejects_uuapi_io():
    """.io is not a configured provider domain; returns None so auth is not
    silently captured for an unconfigured host."""
    m = _manager()
    assert m._provider_for_url("https://uuapi.io/api/v1/auth/me") is None


def test_provider_for_url_rejects_unrelated_domain():
    m = _manager()
    assert m._provider_for_url("https://example.com/api/v1/auth/me") is None


def test_provider_for_url_rejects_dashboard_html_page():
    """Dashboard HTML pages (not API calls) should not be treated as API
    requests even though they share the base domain."""
    m = _manager()
    assert m._provider_for_url("https://uuapi.net/dashboard") is None
