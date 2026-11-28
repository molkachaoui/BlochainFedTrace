"""Tests des adaptateurs Flower (ignorés si flwr n'est pas installé)."""
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("torch")
pytest.importorskip("flwr")

from flwr.common import (Code, EvaluateRes, FitRes, Status, ndarrays_to_parameters,  # noqa: E402
                         parameters_to_ndarrays)

from federated_learning import model as m  # noqa: E402
from federated_learning.federated_server import build_clients, make_flower_strategy  # noqa: E402
from federated_learning.hospital_client import to_flower_client  # noqa: E402


@pytest.fixture(autouse=True)
def _stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("FEDTRACE_STORAGE", str(tmp_path))


def test_client_flower_fit_et_evaluate():
    client = build_clients("iid", local_epochs=1)[0]
    fl_client = to_flower_client(client)
    init = fl_client.get_parameters({})
    assert len(init) == len(m.PARAM_NAMES)
    arrays, n, metrics = fl_client.fit(init, {"round_id": 1})
    assert n == client.num_samples and metrics["clinic_id"] == "clinic_A"
    loss, n_test, ev = fl_client.evaluate(arrays, {})
    assert n_test == len(client.data.y_test) and 0.0 <= ev["accuracy"] <= 1.0


def test_strategie_flower_krum_et_hook():
    calls = []

    class Hook:
        def on_contributions(self, round_id, updates):
            calls.append(("contributions", sorted(updates)))

        def on_global_model(self, round_id, params, strategy, accepted, rejected, metrics):
            calls.append(("model", accepted, rejected))

    base = m.get_params(m.create_model())
    results = []
    for cid, shift in (("clinic_A", 0.0), ("clinic_B", 0.01), ("clinic_C", 50.0)):
        arrays = [a + shift for a in m.params_to_list(base)]
        res = FitRes(status=Status(code=Code.OK, message=""),
                     parameters=ndarrays_to_parameters(arrays),
                     num_examples=100, metrics={"clinic_id": cid})
        results.append((SimpleNamespace(cid=cid), res))

    strategy = make_flower_strategy("krum", hook=Hook())
    params, info = strategy.aggregate_fit(1, results, [])
    assert info["rejected"] == "clinic_C"
    assert calls == [("contributions", ["clinic_A", "clinic_B", "clinic_C"])]   # AVANT agrégation
    evals = [(SimpleNamespace(cid=c), EvaluateRes(status=Status(code=Code.OK, message=""), loss=0.4,
                                                  num_examples=50, metrics={"accuracy": 0.9, "f1": 0.8}))
             for c in ("clinic_A", "clinic_B", "clinic_C")]
    loss, metrics = strategy.aggregate_evaluate(1, evals, [])
    assert loss == 0.4 and metrics["accuracy"] == 0.9
    assert calls[1] == ("model", ["clinic_A", "clinic_B"], ["clinic_C"])   # ancré avec ses métriques
    agg = parameters_to_ndarrays(params)
    assert np.abs(agg[0] - m.params_to_list(base)[0]).max() < 0.1
