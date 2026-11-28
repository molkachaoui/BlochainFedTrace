"""Tests du modèle, du client et de la boucle fédérée (nécessitent PyTorch)."""
import numpy as np
import pytest

pytest.importorskip("torch")

from common import paths  # noqa: E402
from federated_learning import model as m  # noqa: E402
from federated_learning.federated_server import build_clients, run_federation  # noqa: E402
from traceability.hashing import hash_parameters, load_npz  # noqa: E402


@pytest.fixture(autouse=True)
def _stockage_temporaire(tmp_path, monkeypatch):
    monkeypatch.setenv("FEDTRACE_STORAGE", str(tmp_path))


def test_params_dict_nomme_et_aller_retour():
    model = m.create_model(seed=1)
    params = m.get_params(model)
    assert list(params) == m.PARAM_NAMES
    assert params["fc1.weight"].shape == (32, 10) and params["fc3.bias"].shape == (3,)
    other = m.create_model(seed=2)
    m.set_params(other, params)
    assert hash_parameters(m.get_params(other)) == hash_parameters(params)


def test_liste_flower_vers_dict_d3():
    params = m.get_params(m.create_model())
    back = m.list_to_params(m.params_to_list(params))
    assert hash_parameters(back) == hash_parameters(params)
    with pytest.raises(ValueError):
        m.list_to_params(m.params_to_list(params)[:-1])


def test_initialisation_reproductible():
    a = m.get_params(m.create_model(seed=3))
    b = m.get_params(m.create_model(seed=3))
    assert hash_parameters(a) == hash_parameters(b)


def test_macro_f1():
    assert m.macro_f1(np.array([0, 1, 2]), np.array([0, 1, 2])) == 1.0
    assert m.macro_f1(np.array([0, 0, 0]), np.array([1, 1, 1])) == 0.0


class _HookEspion:
    def __init__(self):
        self.calls = []

    def on_contributions(self, round_id, updates):
        self.calls.append(("contributions", round_id, sorted(updates)))

    def on_global_model(self, round_id, params, strategy, accepted, rejected, metrics):
        self.calls.append(("model", round_id, strategy, accepted, rejected, sorted(metrics)))


def test_federation_apprend_appelle_le_hook_et_sauvegarde():
    hook = _HookEspion()
    clients = build_clients("iid", local_epochs=2)
    history = run_federation(clients, n_rounds=3, strategy="fedavg", hook=hook)

    assert [h["round"] for h in history] == [0, 1, 2, 3]
    assert history[-1]["accuracy"] > history[0]["accuracy"]
    assert history[-1]["accuracy"] > 0.8

    clinics = ["clinic_A", "clinic_B", "clinic_C"]
    assert hook.calls[0] == ("contributions", 1, clinics)
    assert hook.calls[1] == ("model", 1, "fedavg", clinics, [], ["accuracy", "distances", "eval_set", "f1", "loss", "suspects"])
    assert len(hook.calls) == 6  # 2 appels par round, contributions AVANT modèle

    for r in range(4):
        assert paths.global_model_path(r).exists()
    assert paths.update_path(1, "clinic_C").exists()
    saved = load_npz(paths.global_model_path(3))
    assert set(saved) == set(m.PARAM_NAMES)


def test_krum_ecarte_la_clinique_malveillante():
    clients = build_clients("iid", attack={"clinic_C": "noise"}, local_epochs=2)
    history = run_federation(clients, n_rounds=3, strategy="krum", save=False)
    assert all(h["rejected"] == ["clinic_C"] for h in history[1:])
    assert history[-1]["accuracy"] > 0.8


def test_fedavg_se_degrade_avec_clinique_malveillante():
    clients = build_clients("iid", attack={"clinic_C": "noise"}, local_epochs=2)
    history = run_federation(clients, n_rounds=3, strategy="fedavg", save=False)
    assert history[-1]["accuracy"] < 0.8


def test_attaque_inconnue():
    with pytest.raises(ValueError):
        build_clients("iid", attack={"clinic_A": "autre"})
