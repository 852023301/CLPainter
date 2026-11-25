"""Scope and availability at the actual HTTP/template boundaries."""

from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from CLPainter.web.backend.app.api.api_v1.endpoints.test_api import (
    _render_lightweight_charts_page as render_page,
)
from CLPainter.web.backend.app.db import models
from CLPainter.web.backend.tests.test_frontend_error_pages import (
    chart_errors as chart_errors_fixture,
)
from sqlalchemy.orm import Session

URL = "/api/v1/test_api/lightweight_charts_demo"


@pytest.fixture
def minute_chart(tmp_path, monkeypatch):
    yield from chart_errors_fixture.__wrapped__(tmp_path, monkeypatch)


@pytest.mark.parametrize("market,asset", [("cn", "fund"), ("cn", "index"), ("us", "stock"), ("hk", "stock")])
def test_30min_unsupported_chart_and_lazy_modules_are_rejected_before_loading(minute_chart, monkeypatch, market, asset):
    client, routes, _records, build, _fallback, _resources = minute_chart
    loader = Mock(side_effect=AssertionError("Unsupported combinations must not read cache files"))
    monkeypatch.setattr(routes, "load_chart_payload", loader)
    params = {"symbol": "000001SZ", "frequency": "30min", "market": market, "asset_class": asset}
    response = client.get(URL, params=params)
    assert response.status_code == 400 and "CN" in response.text
    assert response.headers["cache-control"] == "no-store"
    module = client.get("/api/v1/test_api/lightweight_charts_module", params={**params, "module": "macd"})
    assert module.status_code == 400
    build.assert_not_called()
    loader.assert_not_called()


def test_missing_cn_stock_minute_data_is_a_clear_404_not_a_server_failure(minute_chart):
    client, _routes, records, build, _fallback, _resources = minute_chart
    build.side_effect = FileNotFoundError("PRIVATE_MISSING_PATH")
    response = client.get(URL, params={"frequency": "30min", "market": "cn", "asset_class": "stock"})
    assert response.status_code == 404
    assert "30" in response.text and "PRIVATE_MISSING_PATH" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert not records


@pytest.mark.parametrize("asset,available", [("stock", True), ("fund", False), ("index", False)])
def test_frequency_buttons_honor_scope_even_if_a_legacy_cache_exists(minute_chart, monkeypatch, asset, available):
    _client, routes, *_ = minute_chart
    captured = {}

    class Template:
        def render(self, **payload):
            captured.update(payload)
            return "rendered"

    monkeypatch.setattr(routes.templates.env, "get_template", lambda *_: Template())
    render_page(
        {},
        "000001SZ",
        "freq=1day",
        (1,) * len(routes.SUPPORTED_CHART_FREQUENCIES),
        "market=cn",
        "asset_class=" + asset,
        "test",
        None,
        "{}",
        "version",
    )
    option = next(item for item in captured["frequency_options"] if item["value"] == "freq=30min")
    assert option["available"] is available
    assert captured["max_history_trading_days"] == 200


@pytest.mark.parametrize("endpoint", ["query", "presets"])
def test_screener_rejects_conflicting_minute_asset_filters(minute_chart, endpoint):
    client, *_ = minute_chart
    filters = {"frequency": "30min", "market": "cn", "asset_class": "fund"}
    payload = filters if endpoint == "query" else {"name": "invalid", "filters": filters}
    response = client.post("/api/v1/test_api/stock_screener/" + endpoint, json=payload)
    assert response.status_code == 422


def test_unlimited_minute_screener_excludes_unsupported_legacy_snapshots(minute_chart):
    client, routes, *_ = minute_chart
    with Session(routes.engine) as session:
        for asset, code in [("stock", "000001SZ"), ("fund", "510300SH"), ("index", "000001SH")]:
            item = models.Instrument(code=code, name=code, display_name=code, market="cn", asset_class=asset)
            session.add(item)
            session.flush()
            session.add(
                models.ClStateSnapshot(
                    instrument_id=item.id,
                    frequency="30min",
                    scope="bi",
                    relative_pivot_position=0,
                    relative_previous_pivot_position=0,
                )
            )
        session.commit()
    response = client.post("/api/v1/test_api/stock_screener/query", json={"frequency": "30min"})
    assert response.status_code == 200, response.text
    assert [item["code"] for item in response.json()["results"]] == ["000001SZ"]
    params = parse_qs(urlsplit(response.json()["results"][0]["url"]).query)
    assert params["frequency"] == ["30min"]


def test_frontend_minute_navigation_and_history_contract():
    import subprocess
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [
            "node",
            str(Path(__file__).with_name("frontend_30min_scope.js")),
            str(backend / "app/templates/lightweight_charts_demo.html"),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
