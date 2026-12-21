"""Tests for ProfileStore, CLI parser, and FastAPI Web Dashboard."""

from urllib.parse import quote

from fastapi.testclient import TestClient

from dthienha.cli import build_parser
from dthienha.profile import BuildingCityConfig, BuildingPlan, Profile, ProfileStore, TechPlan
from dthienha.web.app import create_app


def test_profile_store_roundtrip(tmp_path):
    store = ProfileStore("quilia", "S1", base_dir=tmp_path)
    prof = Profile(username="quilia", server_id="S1")
    prof.building.cities["c1"] = BuildingCityConfig(
        enabled=True,
        plans=[BuildingPlan(type="court", copy=1, target_level=12)],
    )
    prof.research.plans = [TechPlan(subject="logging", target_level=8)]
    prof.thao_phat.camp_id = "raiders"
    prof.thao_phat.retreat_below = 20

    store.save(prof)
    loaded = store.load()
    assert loaded.building.cities["c1"].plans[0].target_level == 12
    assert loaded.research.plans[0].subject == "logging"
    assert loaded.thao_phat.camp_id == "raiders"
    assert loaded.thao_phat.retreat_below == 20


def test_cli_parser_subcommands():
    parser = build_parser()
    for cmd in ("inspect", "build", "research", "thao-phat", "run", "web"):
        args = parser.parse_args([cmd])
        assert args.command == cmd


def test_web_api_accounts_and_profile(tmp_path):
    app = create_app(base_dir=tmp_path)
    client = TestClient(app)

    assert client.get("/").status_code == 200
    cats = client.get("/api/catalogs").json()
    assert "court" in cats["buildings"]
    assert "logging" in cats["technologies"]
    assert "grass-bandits" in cats["campaigns"]

    res = client.post("/api/accounts", json={"username": "quilia", "server_id": "S1"})
    assert res.status_code == 200
    key = res.json()["account"]["key"]
    enc = quote(key, safe="")

    assert len(client.get("/api/accounts").json()["accounts"]) == 1

    prof = client.get(f"/api/accounts/{enc}/profile").json()["profile"]
    prof["research"]["plans"] = [{"subject": "farming", "target_level": 6, "enabled": True}]
    upd = client.put(f"/api/accounts/{enc}/profile", json=prof)
    assert upd.status_code == 200
    assert upd.json()["profile"]["research"]["plans"][0]["subject"] == "farming"

    assert client.get(f"/api/accounts/{enc}/logs").status_code == 200
    assert client.delete(f"/api/accounts/{enc}").status_code == 200
    assert client.get("/api/accounts").json()["accounts"] == []
