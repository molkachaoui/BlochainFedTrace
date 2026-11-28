"""Serveur du dashboard FedTrace (présentation).

Lance une fédération en direct ; l'agent d'ancrage du Membre 3
(traceability.AnchoringAgent) ancre chaque contribution et chaque modèle
dans Hyperledger Fabric (ou le registre local si la passerelle est absente).
L'application web (dashboard/static/index.html) a une page par clinique,
une page serveur, une page blockchain et une page diagnostic et audit.

Lancer : python -m dashboard   puis ouvrir http://localhost:8050
"""
from __future__ import annotations

import copy
import json
import os
import random
import threading
import time
from pathlib import Path
from typing import Optional

import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from blockchain.blockchain_service import BlockchainService
from blockchain.local_ledger import LocalLedger
from common import paths
from common.ledger_interface import LedgerService, LedgerUnavailable
from federated_learning.dataset import CLASSES
from federated_learning.federated_server import (build_clients, federated_evaluate,
                                                 privacy_parameters, run_federation,
                                                 train_outside_federation)
from federated_learning.model import create_model, evaluate, get_params, set_params
from traceability.anchoring_agent import AnchoringAgent
from traceability.certification import (RegistryUnavailable, UncertifiedModel,
                                        assert_certified, audit_explanation, diagnose)
from traceability.hashing import hash_parameters
from traceability.provenance import ProvenanceUnavailable, provenance_tree
from traceability.retry_queue import RetryQueue

STATIC = Path(__file__).parent / "static"
CLINIC_MSP = {"clinic_A": "Org1MSP", "clinic_B": "Org2MSP", "clinic_C": "Org3MSP"}
CLINIC_PEER = {"clinic_A": "peer0.org1.example.com:7051",
               "clinic_B": "peer0.org2.example.com:9051",
               "clinic_C": "peer0.org3.example.com:11051"}
STRAT_FR = {"median_filter": "Filtrage par la médiane", "median": "Médiane", "fedavg": "FedAvg", "krum": "Krum", "trimmed_mean": "Trimmed mean"}
PACE = 0.35  # secondes entre deux étapes, pour que le jury suive

app = FastAPI(title="FedTrace dashboard")
_lock = threading.Lock()
_state: dict = {}
_final_params: dict = {}
_clients: dict = {}
_ledger: Optional["_Switchable"] = None
_agent: Optional["_DashboardAgent"] = None


def _now() -> str:
    return time.strftime("%H:%M:%S")


class _Switchable(LedgerService):
    """Enveloppe du registre : `available = False` simule son arrêt (scénario 5)."""

    def __init__(self, inner: LedgerService):
        self.inner = inner
        self.available = True

    def _call(self, name, *args):
        if not self.available:
            raise LedgerUnavailable("registre arrêté depuis le dashboard")
        return getattr(self.inner, name)(*args)

    def register_contribution(self, rec): return self._call("register_contribution", rec)
    def register_global_model(self, rec): return self._call("register_global_model", rec)
    def register_diagnosis(self, rec): return self._call("register_diagnosis", rec)
    def verify_model(self, h): return self._call("verify_model", h)
    def verify_diagnosis(self, d): return self._call("verify_diagnosis", d)
    def get_model_provenance(self, h): return self._call("get_model_provenance", h)
    def get_history(self, k): return self._call("get_history", k)
    def get_provenance_bundle(self, model_hash="", diagnosis_id=""):
        return self._call("get_provenance_bundle", model_hash, diagnosis_id)


def _reset(cfg: dict) -> None:
    _state.clear()
    _state.update({
        "status": "running", "config": cfg, "ledger": "…", "error": None,
        "round": 0, "phase": "préparation", "rounds": [], "blocks": [], "final_hash": None,
        "server_events": [], "tamper": None, "provenance": None,
        "registry_available": True, "pending": 0, "diagnoses": [], "audit": None, "tree": None,
        "clinics": {c: {"msp": m, "peer": CLINIC_PEER[c], "status": "en attente",
                        "malicious": c == cfg.get("malicious"), "attack": cfg.get("attack"),
                        "samples": 0, "test_samples": 0, "classes": {}, "history": [],
                        "events": [], "hash": None, "tx": None}
                    for c, m in CLINIC_MSP.items()},
    })


def _set(fn) -> None:
    with _lock:
        fn(_state)


def _clinic_event(clinic_id: str, kind: str, text: str) -> None:
    _set(lambda s: s["clinics"][clinic_id]["events"].append({"at": _now(), "kind": kind, "text": text}))


def _server_event(kind: str, text: str) -> None:
    _set(lambda s: s["server_events"].append({"at": _now(), "kind": kind, "text": text}))


def _clinic_round(clinic_id: str, round_id: int) -> dict:
    """Ligne d'historique de la clinique pour ce round (créée si besoin). Appel sous verrou."""
    hist = _state["clinics"][clinic_id]["history"]
    for h in hist:
        if h["round"] == round_id:
            return h
    row = {"round": round_id, "local_acc": None, "global_acc": None, "distance": None,
           "hash": None, "tx": None}
    hist.append(row)
    return row


STATUS_FR = {"anchored": "ancré", "pending": "en attente", "duplicate": "déjà ancré",
             "failed": "refusé", "blocked": "bloqué"}


def _on_journal(entry: dict) -> None:
    """Chaque entrée du journal de l'agent devient (ou met à jour) un bloc affiché."""
    kind, key, status = entry["kind"], entry["key"], entry["status"]
    cid = entry.get("clinic_id")
    signer = CLINIC_MSP.get(cid, "Org1MSP") if kind != "model" else "Org1MSP"
    label = {"contribution": f"Contribution de {cid}", "model": f"Modèle global du round {entry.get('round_id')}",
             "diagnosis": f"Diagnostic {key}"}[kind]

    def upd(s):
        for b in s["blocks"]:
            if b["kind"] == kind and b["key"] == key:
                b.update(status=status, tx=entry.get("tx_id"), duplicate=status == "duplicate")
                break
        else:
            s["blocks"].append({"n": len(s["blocks"]), "kind": kind, "key": key, "tx": entry.get("tx_id"),
                                "signer": signer, "round": entry.get("round_id"), "label": label,
                                "status": status, "duplicate": status == "duplicate", "at": _now(),
                                "clinic": cid})
        s["pending"] = len(_agent.queue) if _agent else 0
        if kind == "contribution" and cid:
            _clinic_round(cid, entry["round_id"]).update(hash=key, tx=entry.get("tx_id"))
            s["clinics"][cid].update(status=f"contribution {STATUS_FR.get(status, status)}",
                                     tx=entry.get("tx_id"), hash=key)
        for r in s["rounds"]:
            if r.get("model_hash") == key:
                r.update(tx=entry.get("tx_id"), anchor=status)
    _set(upd)
    tx = entry.get("tx_id")
    if entry.get("event") == "replayed":
        _server_event("chain", f"Rejoué depuis la file : {label} (transaction {(tx or '—')[:12]}…)")
    elif kind == "contribution":
        _clinic_event(cid, "chain" if status == "anchored" else "send",
                      f"Contribution {STATUS_FR.get(status, status)}"
                      + (f" (transaction {tx[:12]}…)" if tx else " : registre indisponible, mise en file"
                         if status == "pending" else ""))
    elif kind == "model":
        _server_event("chain" if status == "anchored" else "send",
                      f"{label} {STATUS_FR.get(status, status)} (empreinte {key[:12]}…"
                      + (f", transaction {tx[:12]}…)" if tx else ")"))


class _LiveClient:
    """Enveloppe une clinique pour publier ce qu'elle fait, round par round."""

    def __init__(self, client):
        self.client = client
        self.clinic_id = client.clinic_id
        self.privacy_parameters = client.privacy_parameters
        self.round = 0
        self._probe = create_model()

    def fit(self, params, round_id=0):
        cid = self.clinic_id
        self.round = round_id
        _clinic_event(cid, "recv", f"Reçoit le modèle global du round {round_id - 1}")
        _set(lambda s: s["clinics"][cid].update(status="entraînement local"))
        time.sleep(PACE)
        out, n = self.client.fit(params, round_id)
        # Qualité de ce que la clinique envoie, mesurée sur ses propres patients de test.
        set_params(self._probe, out)
        local = evaluate(self._probe, self.client.data.X_test, self.client.data.y_test)
        _set(lambda s: (_clinic_round(cid, round_id).update(local_acc=local["accuracy"]),
                        s["clinics"][cid].update(status="mise à jour envoyée")))
        _clinic_event(cid, "train", f"Entraînement local terminé ({self.client.local_epochs} "
                                    f"époques, {n} patients) : accuracy locale {local['accuracy']:.1%}")
        return out, n

    def evaluate(self, params):
        metrics, n = self.client.evaluate(params)
        cid, r = self.clinic_id, self.round
        _set(lambda s: _clinic_round(cid, r).update(global_acc=metrics["accuracy"]))
        return metrics, n


class _DashboardAgent(AnchoringAgent):
    """Agent d'ancrage du Membre 3, avec en plus l'affichage pour le jury."""

    def on_contributions(self, round_id, updates):
        _set(lambda s: s.update(phase=f"round {round_id} : ancrage des contributions"))
        _server_event("recv", f"Round {round_id} : {len(updates)} mises à jour reçues "
                              f"({', '.join(sorted(updates))})")
        super().on_contributions(round_id, updates)
        _set(lambda s: s.update(phase=f"round {round_id} : agrégation"))
        time.sleep(PACE)

    def on_global_model(self, round_id, params, strategy, accepted, rejected, metrics):
        _server_event("agg", f"Round {round_id} : agrégation par {STRAT_FR.get(strategy, strategy)} "
                             f"→ accuracy {metrics['accuracy']:.1%}"
                             + (f", rejetées : {', '.join(rejected)}" if rejected else "")
                             + (f", suspectes : {', '.join(metrics['suspects'])}" if metrics.get("suspects") else ""))
        h = hash_parameters(params)

        def upd(s):
            s["round"] = round_id
            s["rounds"].append({"round": round_id, "accuracy": metrics["accuracy"],
                                "f1": metrics["f1"], "distances": metrics["distances"],
                                "suspects": metrics.get("suspects", []),
                                "accepted": accepted, "rejected": rejected,
                                "model_hash": h, "tx": None, "anchor": "…"})
            for cid, d in metrics["distances"].items():
                _clinic_round(cid, round_id).update(distance=d)
            for c in s["clinics"].values():
                c["status"] = "en attente du round suivant"
        _set(upd)
        entry = super().on_global_model(round_id, params, strategy, accepted, rejected, metrics)
        _final_params.clear()
        _final_params.update(copy.deepcopy(params))
        time.sleep(PACE)
        return entry


def _pick_ledger() -> tuple[LedgerService, str]:
    fabric = BlockchainService(timeout=60)
    if fabric.health():
        return fabric, "fabric"
    return LocalLedger(paths.ledger_path()), "local"


def _run(cfg: dict) -> None:
    global _ledger, _agent
    try:
        # Un dossier de stockage hors chaîne par démo : poids, file de reprise, explications.
        os.environ["FEDTRACE_STORAGE"] = str(Path("storage") / f"demo_{int(time.time())}")
        inner, name = _pick_ledger()
        _ledger = _Switchable(inner)
        _set(lambda s: s.update(ledger=name))
        seed = cfg["seed"]
        attack = {cfg["malicious"]: cfg["attack"]} if cfg["malicious"] else None
        clients = build_clients("iid", attack, local_epochs=2, seed=seed)
        _clients.clear()
        for i, c in enumerate(clients):
            c.seed = seed * 10 + i  # sinon la clinique « bruit » renverrait les mêmes poids
            _clients[c.clinic_id] = c
            counts = np.bincount(c.data.y_train, minlength=len(CLASSES)).tolist()
            _set(lambda s, c=c, counts=counts: s["clinics"][c.clinic_id].update(
                samples=c.num_samples, test_samples=len(c.data.y_test),
                classes=dict(zip(CLASSES, counts))))
        live = [_LiveClient(c) for c in clients]
        _agent = _DashboardAgent(_ledger, queue=RetryQueue(), privacy=privacy_parameters(clients),
                                 listener=_on_journal)

        init = get_params(create_model(seed))
        m0 = federated_evaluate(live, init)
        _set(lambda s: s["rounds"].append({"round": 0, "accuracy": m0["accuracy"], "f1": m0["f1"],
                                           "distances": {}, "accepted": [], "rejected": [],
                                           "model_hash": hash_parameters(init), "tx": None, "anchor": "…"}))
        _set(lambda s: s.update(phase="round 1 : entraînement local"))
        run_federation(live, cfg["rounds"], cfg["strategy"], hook=_agent, seed=seed, save=True)
        _server_event("done", "Fédération terminée")
        _set(lambda s: s.update(status="terminé", phase="terminé", final_hash=_agent.parent,
                                pending=len(_agent.queue)))
    except Exception as err:  # affiché sur la page plutôt que perdu dans le terminal
        _set(lambda s: s.update(status="erreur", error=f"{type(err).__name__}: {err}"))


class RunConfig(BaseModel):
    strategy: str = "median_filter"
    malicious: str | None = "clinic_C"
    attack: str = "noise"
    rounds: int = 5


class DiagnoseRequest(BaseModel):
    clinic_id: str = "clinic_A"
    patient: int = 0
    model: str = "final"            # final | forged | outsider


class RegistryRequest(BaseModel):
    available: bool


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/state")
def state():
    with _lock:
        return copy.deepcopy(_state) or {"status": "prêt"}


@app.get("/api/ledger")
def ledger_info():
    fabric = BlockchainService(timeout=3)
    return {"fabric": fabric.health(), "url": fabric.base_url, "channel": "fedtrace",
            "chaincode": "fedtrace", "orderer": "orderer.example.com:7050 (Raft)",
            "organizations": [{"clinic": c, "msp": m, "peer": CLINIC_PEER[c]}
                              for c, m in CLINIC_MSP.items()],
            "endorsement": "MAJORITY : 2 cliniques sur 3",
            "available": _ledger.available if _ledger else True}


@app.post("/api/run")
def run(cfg: RunConfig):
    with _lock:
        if _state.get("status") == "running":
            raise HTTPException(409, "une fédération est déjà en cours")
    data = cfg.model_dump()
    data["rounds"] = max(1, min(data["rounds"], 15))
    data["seed"] = random.randint(1, 10_000)  # nouvelles empreintes à chaque démo
    with _lock:
        _reset(data)
    threading.Thread(target=_run, args=(data,), daemon=True).start()
    return {"started": True}


@app.post("/api/registry")
def registry(req: RegistryRequest):
    """Arrête ou redémarre le registre ; au redémarrage, la file de reprise est rejouée."""
    if _ledger is None:
        raise HTTPException(400, "lancez d'abord une fédération")
    _ledger.available = req.available
    replayed = 0
    _server_event("chain" if req.available else "send",
                  "Registre redémarré" if req.available else "Registre arrêté : les ancrages partent en file")
    if req.available and _agent is not None:
        replayed = _agent.flush()
    _set(lambda s: s.update(registry_available=req.available,
                            pending=len(_agent.queue) if _agent else 0))
    return {"available": req.available, "replayed": replayed,
            "pending": len(_agent.queue) if _agent else 0}


def _forged() -> dict:
    forged = copy.deepcopy(_final_params)
    forged["fc3.bias"] = forged["fc3.bias"].copy()
    forged["fc3.bias"][0] = np.float32(forged["fc3.bias"][0] + 0.001)
    return forged


@app.post("/api/tamper")
def tamper():
    """Modifie un seul poids du modèle final et tente de le certifier."""
    if not _final_params or _ledger is None:
        raise HTTPException(400, "lancez d'abord une fédération")
    before = float(_final_params["fc3.bias"][0])

    def check(params):
        try:
            return assert_certified(_ledger, params), True
        except UncertifiedModel as err:
            return str(err), False
        except RegistryUnavailable:
            return hash_parameters(params), None

    h_ok, ok = check(_final_params)
    h_bad, bad = check(_forged())
    result = {"param": "fc3.bias[0]", "before": round(before, 6), "after": round(before + 0.001, 6),
              "original": {"hash": h_ok, "certified": ok},
              "forged": {"hash": h_bad, "certified": bad}}
    _set(lambda s: s.update(tamper=result))
    return result


@app.post("/api/diagnose")
def diagnose_case(req: DiagnoseRequest):
    """Diagnostic d'un patient de test : passe par la porte de certification."""
    if not _final_params or _ledger is None or req.clinic_id not in _clients:
        raise HTTPException(400, "lancez d'abord une fédération")
    data = _clients[req.clinic_id].data
    idx = req.patient % len(data.y_test)
    params = {"final": lambda: _final_params, "forged": _forged,
              "outsider": lambda: train_outside_federation([_clients[req.clinic_id]], seed=987)}[req.model]()
    case = f"{req.clinic_id}-patient-test-{idx:04d}"       # identifiant fictif, jamais ancré
    entry = {"at": _now(), "clinic_id": req.clinic_id, "model": req.model, "patient": idx,
             "true_class": CLASSES[int(data.y_test[idx])]}
    try:
        res = diagnose(_ledger, params, data.X_test[idx], case, req.clinic_id, agent=_agent)
        entry.update(res.to_dict(), accepted=True)
        entry.pop("explanation", None)
        entry["summary"] = res.explanation["summary"]
        entry["contributions"] = res.explanation["feature_contributions"]
    except UncertifiedModel as err:
        entry.update(accepted=False, reason="modèle non certifié : diagnostic refusé",
                     model_hash=str(err))
    except RegistryUnavailable:
        entry.update(accepted=False, reason="registre indisponible : impossible de vérifier le modèle, "
                                            "diagnostic refusé")
    _set(lambda s: s["diagnoses"].append(entry))
    return entry


@app.post("/api/diagnoses/{diagnosis_id}/falsify")
def falsify(diagnosis_id: str):
    """Modifie le texte de l'explication stockée hors chaîne (scénario 2)."""
    path = paths.explanation_path(diagnosis_id)
    if not path.exists():
        raise HTTPException(404, "explication introuvable")
    expl = json.loads(path.read_text(encoding="utf-8"))
    expl["summary"] = expl["summary"].replace("Classe", "Classe certainement", 1)
    expl["probabilities"][expl["predicted_class"]] = 0.99
    path.write_text(json.dumps(expl, indent=1, ensure_ascii=False), encoding="utf-8")
    return audit(diagnosis_id)


@app.get("/api/diagnoses/{diagnosis_id}/audit")
def audit(diagnosis_id: str):
    if _ledger is None:
        raise HTTPException(400, "lancez d'abord une fédération")
    result = audit_explanation(_ledger, diagnosis_id)
    _set(lambda s: s.update(audit=result))
    return result


@app.get("/api/diagnoses/{diagnosis_id}/provenance")
def diagnosis_provenance(diagnosis_id: str):
    if _ledger is None:
        raise HTTPException(400, "lancez d'abord une fédération")
    try:
        tree = provenance_tree(_ledger, diagnosis_id)
    except ProvenanceUnavailable:
        raise HTTPException(503, "registre indisponible : provenance non vérifiable")
    except KeyError as err:
        raise HTTPException(404, str(err))
    _set(lambda s: s.update(tree=tree))
    return tree


@app.get("/api/provenance")
def provenance():
    with _lock:
        final = _state.get("final_hash")
    if not final or _ledger is None:
        raise HTTPException(400, "aucun modèle final")
    try:
        chain = [m.model_dump(mode="json") for m in _ledger.get_model_provenance(final)]
    except LedgerUnavailable:
        raise HTTPException(503, "registre indisponible : provenance non vérifiable")
    result = {"chain": chain}
    _set(lambda s: s.update(provenance=result))
    return result
