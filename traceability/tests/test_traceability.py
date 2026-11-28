"""Tests unitaires du module 3 : pseudonymes, file de reprise, agent, certification, provenance."""
import numpy as np
import pytest

from blockchain.local_ledger import LocalLedger
from common.ledger_interface import LedgerUnavailable
from traceability.anchoring_agent import AnchoringAgent
from traceability.certification import (RegistryUnavailable, UncertifiedModel,
                                        assert_certified, audit_explanation, diagnose,
                                        load_explanation)
from traceability.hashing import hash_contribution, hash_explanation, hash_global_model
from traceability.provenance import ProvenanceUnavailable, provenance_tree
from traceability.pseudonymization import PseudonymTable, pseudonymize
from traceability.retry_queue import RetryQueue


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("FEDTRACE_STORAGE", str(tmp_path))
    monkeypatch.delenv("FEDTRACE_PSEUDO_KEY", raising=False)
    return LocalLedger(tmp_path / "ledger.jsonl")


def params(seed):
    from federated_learning.model import create_model, get_params
    return get_params(create_model(seed))


def run_rounds(agent, n=2, poisoned=None):
    """Fausse fédération : 3 cliniques, mises à jour = modèle + bruit."""
    from federated_learning.aggregation import median
    g = params(0)
    agent.on_initial_model(g)
    rng = np.random.default_rng(1)
    for r in range(1, n + 1):
        updates = {c: ({k: v + rng.normal(0, 50 if c == poisoned else 0.01, v.shape).astype(np.float32)
                        for k, v in g.items()}, 100) for c in ("clinic_A", "clinic_B", "clinic_C")}
        agent.on_contributions(r, updates)
        g = median(updates).params
        agent.on_global_model(r, g, "median", sorted(updates), [], {"accuracy": 0.8})
    return g


# ---- pseudonymisation ----
def test_pseudonyme_stable_et_cle_hors_chaine(env, tmp_path):
    a, b = pseudonymize("patient-0042"), pseudonymize("patient-0042")
    assert a == b and a.startswith("CASE-") and "0042" not in a
    assert pseudonymize("patient-0043") != a
    assert (tmp_path / "secrets" / "pseudo_key").exists()
    assert pseudonymize("patient-0042", key=b"autre-cle") != a


def test_table_de_correspondance(env):
    table = PseudonymTable()
    p = table.register("patient-7")
    assert table.resolve(p) == "patient-7"
    with pytest.raises(ValueError):
        pseudonymize("")


# ---- empreintes par usage ----
def test_empreintes_nommees():
    p = params(3)
    assert hash_contribution(p) == hash_global_model(p)
    e = {"b": 1, "a": "x"}
    assert hash_explanation(e) == hash_explanation({"a": "x", "b": 1})


# ---- agent + file de reprise ----
def test_agent_ancre_avant_et_apres_agregation(env):
    agent = AnchoringAgent(env, privacy={"clinic_A": {"method": "simulation", "dp": False}})
    final = run_rounds(agent, 2)
    kinds = [e["kind"] for e in agent.journal]
    assert kinds == ["model", "contribution", "contribution", "contribution", "model",
                     "contribution", "contribution", "contribution", "model"]
    assert all(e["status"] == "anchored" and e["tx_id"] for e in agent.journal)
    assert env.verify_model(hash_global_model(final)) and agent.is_published(hash_global_model(final))
    contrib = env.get_history(agent.journal[1]["key"])[0]["payload"]
    assert contrib["privacy_params"] == {"method": "simulation", "dp": False}
    assert contrib["update_ref"] == "storage://rounds/r001/clinic_A_update.npz"


def test_registre_indisponible_puis_rejeu_sans_perte(env):
    agent = AnchoringAgent(env)
    run_rounds(agent, 1)
    env.online = False
    final = run_rounds_continue(agent, env)
    pending = [e for e in agent.journal if e["status"] == "pending"]
    assert len(pending) == 4 and len(agent.queue) == 4
    assert not agent.is_published(hash_global_model(final))     # pas publié tant qu'en attente
    env.online = True
    assert agent.flush() == 4
    assert len(agent.queue) == 0
    assert all(e["status"] == "anchored" for e in agent.journal)
    assert env.verify_model(hash_global_model(final)) and env.verify_chain()
    assert agent.flush() == 0                                     # rejouer ne duplique rien


def run_rounds_continue(agent, ledger):
    from federated_learning.aggregation import median
    rng = np.random.default_rng(5)
    base = params(9)
    updates = {c: ({k: v + rng.normal(0, 0.01, v.shape).astype(np.float32) for k, v in base.items()}, 50)
               for c in ("clinic_A", "clinic_B", "clinic_C")}
    agent.on_contributions(2, updates)
    g = median(updates).params
    agent.on_global_model(2, g, "median", sorted(updates), [], {})
    return g


def test_file_persistante(env, tmp_path):
    q = RetryQueue()
    q.push("model", {"round_id": 0, "model_hash": "m0", "parent_model_hash": None, "strategy": "init",
                     "accepted": [], "rejected": [], "metrics": {}})
    assert len(RetryQueue()) == 1                                 # relu depuis le disque
    env.online = False
    assert q.replay(env) == 0 and len(q) == 1
    env.online = True
    assert q.replay(env) == 1 and env.verify_model("m0")
    with pytest.raises(ValueError):
        q.push("inconnu", {})


def test_modele_bloque_si_contribution_refusee(env):
    class Refuse(LocalLedger):
        def register_contribution(self, rec):
            if rec.clinic_id == "clinic_C":
                raise PermissionError("FORBIDDEN")
            return super().register_contribution(rec)
    ledger = Refuse(env.path)
    agent = AnchoringAgent(ledger)
    final = run_rounds(agent, 1)
    assert agent.status(hash_global_model(final)) == "blocked"
    assert not ledger.verify_model(hash_global_model(final))


def test_configuration_modeles_seuls(env):
    agent = AnchoringAgent(env, anchor_contributions=False)
    run_rounds(agent, 2)
    assert {e["kind"] for e in agent.journal} == {"model"}


# ---- certification, diagnostic, audit, provenance ----
def _x():
    return np.full(10, 0.5, dtype=np.float32)


def test_diagnostic_certifie_ancre_et_audit(env):
    agent = AnchoringAgent(env)
    final = run_rounds(agent, 2)
    res = diagnose(env, final, _x(), "patient-1", "clinic_A", diagnosis_id="D-0001")
    assert res.tx_id and res.case_pseudonym.startswith("CASE-")
    rec = env.verify_diagnosis("D-0001")
    assert rec.model_hash == hash_global_model(final) and rec.validation_status == "certified"
    assert rec.explanation_hash == hash_explanation(load_explanation("D-0001"))
    assert "patient-1" not in env.path.read_text(encoding="utf-8")   # identité jamais ancrée
    assert audit_explanation(env, "D-0001")["status"] == "intact"
    assert audit_explanation(env, "D-9999")["status"] == "unknown"


def test_modele_non_certifie_refuse(env):
    run_rounds(AnchoringAgent(env), 1)
    with pytest.raises(UncertifiedModel):
        diagnose(env, params(123), _x(), "patient-2", "clinic_A")
    env.online = False
    with pytest.raises(RegistryUnavailable):
        assert_certified(env, params(0))


def test_provenance_depuis_un_diagnostic(env):
    agent = AnchoringAgent(env)
    final = run_rounds(agent, 2, poisoned="clinic_C")
    diagnose(env, final, _x(), "patient-3", "clinic_B", diagnosis_id="D-0002")
    tree = provenance_tree(env, "D-0002")
    assert [m["round_id"] for m in tree["models"]] == [2, 1, 0]
    assert tree["clinics"] == ["clinic_A", "clinic_B", "clinic_C"]
    c = tree["models"][0]["contributions"][0]
    assert c["anchored"] and c["tx_id"] and c["fate"] == "retenue"
    assert tree["diagnosis"]["tx_id"]
    env.online = False
    with pytest.raises(ProvenanceUnavailable):
        provenance_tree(env, "D-0002")


def test_diagnostic_via_agent_mis_en_file(env):
    agent = AnchoringAgent(env)
    final = run_rounds(agent, 1)

    class Flaky(LocalLedger):
        calls = 0

        def register_diagnosis(self, rec):
            raise LedgerUnavailable("coupure juste après la vérification")
    flaky = Flaky(env.path)
    agent.ledger = flaky
    res = diagnose(flaky, final, _x(), "patient-4", "clinic_A", agent=agent)
    assert res.anchor_status == "pending" and len(agent.queue) == 1
    agent.ledger = env
    assert agent.flush() == 1 and env.verify_diagnosis(res.diagnosis_id)
