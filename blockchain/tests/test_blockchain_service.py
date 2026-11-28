"""Tests de BlockchainService contre une fausse passerelle HTTP (sans Fabric).

La fausse passerelle imite les routes et codes d'erreur de
blockchain/gateway/server.js. Un test optionnel vise la vraie passerelle si
FEDTRACE_GATEWAY_URL est défini et qu'elle répond.
"""
import json
import os
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import pytest

from blockchain.blockchain_service import BlockchainService
from common.ledger_interface import DuplicateRecord, LedgerUnavailable
from common.schemas import ContributionRecord, DiagnosisRecord, GlobalModelRecord

CLINIC_MSP = {"clinic_A": "Org1MSP", "clinic_B": "Org2MSP", "clinic_C": "Org3MSP"}


class _FakeGateway(BaseHTTPRequestHandler):
    state: dict = {}

    def log_message(self, *args):
        pass

    def _send(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        kind = self.path.strip("/")
        rec = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        key = {"contribution": "update_hash", "model": "model_hash", "diagnosis": "diagnosis_id"}[kind]
        key = rec[key]
        if (kind, key) in self.state:
            return self._send(409, {"error": f"DUPLICATE: {kind} {key}"})
        if kind == "model" and rec["parent_model_hash"] and ("model", rec["parent_model_hash"]) not in self.state:
            return self._send(400, {"error": "INVALID: parent"})
        if kind == "diagnosis" and ("model", rec["model_hash"]) not in self.state:
            return self._send(400, {"error": "INVALID: modèle non certifié"})
        tx = uuid.uuid4().hex
        self.state[(kind, key)] = {"kind": kind, "key": key, "payload": rec, "tx_id": tx,
                                   "submitter_msp": CLINIC_MSP.get(rec.get("clinic_id"), "Org1MSP")}
        return self._send(200, {"tx_id": tx, "record_key": key})

    def do_GET(self):
        parts = [unquote(p) for p in self.path.strip("/").split("/")]
        if parts[0] == "health":
            return self._send(200, {"status": "ok"})
        if parts[0] == "model" and parts[2] == "exists":
            return self._send(200, {"exists": ("model", parts[1]) in self.state})
        if parts[0] == "diagnosis":
            block = self.state.get(("diagnosis", parts[1]))
            return self._send(200, block) if block else self._send(404, {"error": "absent"})
        if parts[0] == "provenance":
            chain, cur = [], parts[1]
            while cur and ("model", cur) in self.state:
                p = self.state[("model", cur)]["payload"]
                chain.append(p)
                cur = p["parent_model_hash"]
            return self._send(200, chain)
        if parts[0] == "history":
            return self._send(200, [b for (k, key), b in self.state.items() if key == parts[1]])
        return self._send(404, {"error": "route inconnue"})


@pytest.fixture
def ledger():
    _FakeGateway.state = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeGateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield BlockchainService(f"http://127.0.0.1:{server.server_port}")
    server.shutdown()


def model(h, parent, r):
    return GlobalModelRecord(round_id=r, model_hash=h, parent_model_hash=parent,
                             strategy="median", accepted=["clinic_A"], rejected=[],
                             metrics={"accuracy": 0.88})


def test_health(ledger):
    assert ledger.health()


def test_register_and_verify_model(ledger):
    receipt = ledger.register_global_model(model("m0", None, 0))
    assert receipt.record_key == "m0" and receipt.tx_id
    assert ledger.verify_model("m0")
    assert not ledger.verify_model("inconnu")


def test_duplicate_rejected(ledger):
    rec = ContributionRecord(round_id=1, clinic_id="clinic_A", update_hash="u1", num_samples=10)
    ledger.register_contribution(rec)
    with pytest.raises(DuplicateRecord):
        ledger.register_contribution(rec)


def test_parent_absent_refuse(ledger):
    with pytest.raises(ValueError):
        ledger.register_global_model(model("m1", "absent", 1))


def test_provenance_chain(ledger):
    ledger.register_global_model(model("m0", None, 0))
    ledger.register_global_model(model("m1", "m0", 1))
    ledger.register_global_model(model("m2", "m1", 2))
    chain = ledger.get_model_provenance("m2")
    assert [m.model_hash for m in chain] == ["m2", "m1", "m0"]
    assert chain[0].metrics["accuracy"] == 0.88


def test_diagnosis_and_history(ledger):
    with pytest.raises(ValueError):   # diagnostic sur un modèle non ancré : refusé
        ledger.register_diagnosis(DiagnosisRecord(
            diagnosis_id="d/0", model_hash="m0", explanation_hash="e1", clinic_id="clinic_B",
            case_pseudonym="cas-41", probability=0.5))
    ledger.register_global_model(model("m0", None, 0))
    rec = DiagnosisRecord(diagnosis_id="d/1", model_hash="m0", explanation_hash="e1",
                          clinic_id="clinic_B", case_pseudonym="cas-42", probability=0.91)
    ledger.register_diagnosis(rec)
    back = ledger.verify_diagnosis("d/1")
    assert back.probability == 0.91 and back.case_pseudonym == "cas-42"
    assert ledger.verify_diagnosis("absent") is None
    assert len(ledger.get_history("d/1")) == 1


def test_passerelle_injoignable():
    svc = BlockchainService("http://127.0.0.1:9", timeout=1)
    assert not svc.health()
    with pytest.raises(LedgerUnavailable):
        svc.verify_model("m0")


def test_factory_real(monkeypatch):
    from blockchain.factory import get_ledger
    monkeypatch.setenv("FEDTRACE_LEDGER", "real")
    monkeypatch.setenv("FEDTRACE_GATEWAY_URL", "http://127.0.0.1:9")
    assert isinstance(get_ledger(), BlockchainService)


@pytest.mark.skipif(not os.environ.get("FEDTRACE_GATEWAY_URL"), reason="vraie passerelle non configurée")
def test_vraie_passerelle_fabric():
    svc = BlockchainService()
    if not svc.health():
        pytest.skip("passerelle Fabric non démarrée")
    h = "test-" + uuid.uuid4().hex
    svc.register_global_model(model(h, None, 0))
    assert svc.verify_model(h)
    assert [m.model_hash for m in svc.get_model_provenance(h)] == [h]
