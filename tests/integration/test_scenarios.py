"""Les 5 scénarios obligatoires (§10), sur la vraie fédération et le registre local.

Chaque test monte : 3 cliniques -> serveur fédéré -> AnchoringAgent -> registre,
puis la porte de certification et l'audit. Même chaîne qu'avec Fabric : seul
le registre change (FEDTRACE_LEDGER).
"""
import json

import pytest

from blockchain.local_ledger import LocalLedger
from common import paths
from federated_learning.federated_server import (build_clients, privacy_parameters, run_federation,
                                                 train_outside_federation)
from federated_learning.model import create_model, get_params
from traceability.anchoring_agent import AnchoringAgent
from traceability.certification import UncertifiedModel, audit_explanation, diagnose
from traceability.hashing import hash_global_model, load_npz
from traceability.provenance import provenance_tree

ROUNDS = 3


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("FEDTRACE_STORAGE", str(tmp_path))
    return LocalLedger()


def federate(ledger, strategy="median_filter", attack=None, mode="iid", rounds=ROUNDS):
    clients = build_clients(mode, attack, local_epochs=2)
    agent = AnchoringAgent(ledger, privacy=privacy_parameters(clients))
    history = run_federation(clients, rounds, strategy, hook=agent)
    final = load_npz(paths.global_model_path(rounds))
    return clients, agent, history, final


def a_patient(clients):
    return clients[0].data.X_test[0]


def test_scenario_1_nominal(ledger):
    clients, agent, history, final = federate(ledger)
    assert len({c.clinic_id for c in clients}) == 3 and len(history) == ROUNDS + 1
    assert sum(e["kind"] == "contribution" and e["status"] == "anchored" for e in agent.journal) == 3 * ROUNDS
    assert ledger.verify_model(hash_global_model(final))
    res = diagnose(ledger, final, a_patient(clients), "patient-001", "clinic_A")
    assert res.tx_id and ledger.verify_diagnosis(res.diagnosis_id).validation_status == "certified"
    tree = provenance_tree(ledger, res.diagnosis_id)
    assert [m["round_id"] for m in tree["models"]] == [3, 2, 1, 0]
    assert tree["clinics"] == ["clinic_A", "clinic_B", "clinic_C"]
    assert ledger.verify_chain()


def test_scenario_2_explication_falsifiee(ledger):
    clients, _, _, final = federate(ledger, rounds=1)
    res = diagnose(ledger, final, a_patient(clients), "patient-002", "clinic_B")
    assert audit_explanation(ledger, res.diagnosis_id)["status"] == "intact"
    path = paths.explanation_path(res.diagnosis_id)
    expl = json.loads(path.read_text(encoding="utf-8"))
    expl["summary"] = expl["summary"].replace("Classe", "Classe certainement")   # modification hors chaîne
    path.write_text(json.dumps(expl, ensure_ascii=False), encoding="utf-8")
    audit = audit_explanation(ledger, res.diagnosis_id)
    assert audit["status"] == "falsified" and audit["anchored_hash"] != audit["recomputed_hash"]


def test_scenario_3_modele_non_certifie(ledger):
    clients, _, _, final = federate(ledger, rounds=1)
    outsider = train_outside_federation(clients, seed=999)       # entraîné hors fédération
    with pytest.raises(UncertifiedModel):
        diagnose(ledger, outsider, a_patient(clients), "patient-003", "clinic_A")
    tweaked = {k: v.copy() for k, v in final.items()}
    tweaked["fc3.bias"][0] += 1e-3                                # un seul poids modifié
    with pytest.raises(UncertifiedModel):
        diagnose(ledger, tweaked, a_patient(clients), "patient-003", "clinic_A")


def test_scenario_4_clinique_malveillante(ledger, tmp_path, monkeypatch):
    attack = {"clinic_C": "noise"}
    _, _, h_fedavg, _ = federate(LocalLedger(tmp_path / "fedavg.jsonl"), "fedavg", attack)
    _, agent, h_rob, final = federate(ledger, "median_filter", attack)
    assert h_rob[-1]["accuracy"] > h_fedavg[-1]["accuracy"] + 0.3    # le robuste résiste
    # Preuve d'exclusion : à chaque round, le rejet de clinic_C est ancré avec le modèle,
    # et sa contribution (ancrée AVANT l'agrégation) reste dans le registre : non-répudiation.
    for model in ledger.get_model_provenance(hash_global_model(final))[:-1]:
        rejected = [ledger.get_history(h)[0]["payload"]["clinic_id"] for h in model.rejected]
        assert rejected == ["clinic_C"] and len(model.accepted) == 2
    # Non robuste : la même contribution est intégrée au modèle, et c'est aussi visible.
    led_avg = LocalLedger(tmp_path / "fedavg.jsonl")
    last_avg = led_avg.get_model_provenance(led_avg._blocks()[-1]["key"])[0]
    assert len(last_avg.accepted) == 3 and last_avg.rejected == []
    assert last_avg.metrics["suspects"] == ["clinic_C"]
    # La médiane, elle, ne rejette personne : la clinique est signalée « suspecte » dans les métriques ancrées.
    _, _, h_median, final_m = federate(LocalLedger(tmp_path / "median.jsonl"), "median", attack)
    anchored = LocalLedger(tmp_path / "median.jsonl").get_model_provenance(hash_global_model(final_m))[0]
    assert anchored.metrics["suspects"] == ["clinic_C"]


def test_scenario_5_registre_indisponible(ledger):
    clients = build_clients("iid", None, local_epochs=1)
    agent = AnchoringAgent(ledger)

    class Coupure:
        """Arrête le registre pendant le round 2, le redémarre au round 3."""
        def __getattr__(self, name):
            return getattr(agent, name)

        def on_contributions(self, round_id, updates):
            ledger.online = round_id != 2
            agent.on_contributions(round_id, updates)

        def on_global_model(self, round_id, *args):
            agent.on_global_model(round_id, *args)

    run_federation(clients, 2, "median", hook=Coupure())
    final = load_npz(paths.global_model_path(2))
    assert len(agent.queue) == 4 and agent.status(hash_global_model(final)) == "pending"
    ledger.online = True                                          # registre redémarré
    assert not ledger.verify_model(hash_global_model(final))
    with pytest.raises(UncertifiedModel):                         # pas de diagnostic sur un modèle en attente
        diagnose(ledger, final, a_patient(clients), "patient-005", "clinic_A")
    assert agent.flush() == 4 and len(agent.queue) == 0
    assert ledger.verify_model(hash_global_model(final)) and ledger.verify_chain()
    assert len(ledger.get_model_provenance(hash_global_model(final))) == 3   # rien de perdu
