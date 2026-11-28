"""API backend : fédération ancrée, diagnostic certifié, audit, provenance, registre coupé."""
import pytest

pytest.importorskip("httpx")
from fastapi.testclient import TestClient  # noqa: E402

from backend import api  # noqa: E402
from blockchain.local_ledger import LocalLedger  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FEDTRACE_STORAGE", str(tmp_path))
    led = LocalLedger(tmp_path / "ledger.jsonl")
    api._ctx.update(ledger=led, agent=None, clients={}, history=[], rounds=0)
    return TestClient(api.app), led


def test_parcours_complet(client):
    c, led = client
    assert c.get("/health").json()["ledger_reachable"]
    run = c.post("/rounds/run", json={"rounds": 2, "local_epochs": 1}).json()
    assert run["final_model_status"] == "anchored"
    assert c.get(f"/models/{run['final_model_hash']}/verify").json()["certified"]
    assert len(c.get("/rounds").json()["journal"]) == 1 + 2 * 4
    d = c.post("/diagnoses", json={"clinic_id": "clinic_C", "patient": 5}).json()
    assert d["anchor_status"] == "anchored"
    assert c.get(f"/diagnoses/{d['diagnosis_id']}/verify").json()["status"] == "intact"
    tree = c.get(f"/diagnoses/{d['diagnosis_id']}/provenance").json()
    assert [m["round_id"] for m in tree["models"]] == [2, 1, 0]
    assert c.get("/models/inconnu/verify").json()["certified"] is False

    led.online = False                                   # registre coupé : jamais « vérifié »
    assert c.get(f"/models/{run['final_model_hash']}/verify").status_code == 503
    assert c.post("/diagnoses", json={"clinic_id": "clinic_A"}).status_code == 503
    assert c.get(f"/diagnoses/{d['diagnosis_id']}/verify").status_code == 503
