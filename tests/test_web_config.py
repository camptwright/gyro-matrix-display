"""Web UI routes, against a throwaway config file (no LED hardware needed)."""

import json
import shutil
from pathlib import Path

import pytest

import web_config

TEMPLATE = Path(__file__).resolve().parent.parent / "config" / "config.template.json"


@pytest.fixture
def client(tmp_path, monkeypatch):
    config_file = tmp_path / "config.json"
    shutil.copy(TEMPLATE, config_file)
    monkeypatch.setattr(web_config, "CONFIG_FILE", str(config_file))
    monkeypatch.setattr(web_config, "display_controller", None)
    web_config.app.config["TESTING"] = True
    with web_config.app.test_client() as c:
        c.config_file = config_file
        yield c


def saved(client):
    return json.loads(client.config_file.read_text())


def test_healthz(client):
    assert client.get("/healthz").get_json() == {"status": "ok"}


def test_index_renders_saved_stocks(client):
    client.post("/htmx/stocks/add", data={"ticker": "msft"})
    page = client.get("/")
    assert page.status_code == 200
    assert b"MSFT" in page.data


def test_stock_add_and_remove_round_trip(client):
    client.post("/htmx/stocks/add", data={"ticker": " aapl "})
    client.post("/htmx/stocks/add", data={"ticker": "AAPL"})  # duplicate: ignored
    assert saved(client)["stocks"]["symbols"].count("AAPL") == 1

    idx = saved(client)["stocks"]["symbols"].index("AAPL")
    client.delete(f"/htmx/stocks/remove/{idx}")
    assert "AAPL" not in saved(client)["stocks"]["symbols"]


def test_remove_out_of_range_is_a_no_op(client):
    before = saved(client)
    assert client.delete("/htmx/stocks/remove/999").status_code == 200
    assert saved(client) == before


def test_ticker_markup_is_escaped(client):
    fragment = client.post("/htmx/stocks/add", data={"ticker": "<img src=x onerror=alert(1)>"}).data
    assert b"<IMG" not in fragment
    assert b"&lt;IMG" in fragment


def test_preview_without_display_is_503(client):
    assert client.get("/api/preview.png").status_code == 503


def test_api_config_returns_saved_config(client):
    assert client.get("/api/config").get_json()["stocks"] == saved(client)["stocks"]
