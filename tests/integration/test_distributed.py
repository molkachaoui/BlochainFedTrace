"""Fédération en processus distincts (§12) : 1 serveur Flower + 3 cliniques, registre local."""
import json

import pytest

pytest.importorskip("flwr")

from blockchain.local_ledger import LocalLedger  # noqa: E402
from common import paths  # noqa: E402
from federated_learning import distributed  # noqa: E402


def test_quatre_processus_ancres(tmp_path, monkeypatch):
    monkeypatch.setenv("FEDTRACE_STORAGE", str(tmp_path))
    monkeypatch.setenv("FEDTRACE_LEDGER", "local")
    summary = distributed.demo(rounds=1, malicious="clinic_C", attack="noise", timeout=300)
    assert len(set(summary["pids"].values())) == 4                  # 4 processus du système
    assert summary["status"] == "anchored" and summary["pending"] == 0
    assert summary["rounds"][0]["rejected"] == ["clinic_C"]
    ledger = LocalLedger(paths.ledger_path())
    model = ledger.get_model_provenance(summary["final_model_hash"])[0]
    assert len(model.rejected) == 1 and "accuracy" in model.metrics   # rejet + métriques ancrés
    kinds = [e["kind"] for e in summary["journal"]]
    assert kinds.count("contribution") == 3 and kinds.count("model") == 2
    assert json.loads((tmp_path / "distributed_summary.json").read_text(encoding="utf-8"))
