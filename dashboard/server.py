"""Serveur du dashboard FedTrace (présentation).

Lance une fédération en direct, ancre chaque contribution et chaque modèle
dans Hyperledger Fabric (ou le registre local si la passerelle est absente),
et expose l'état à l'application web (dashboard/static/index.html) :
une page par clinique, une page serveur, une page blockchain.

Lancer : python -m dashboard   puis ouvrir http://localhost:8050
"""
from __future__ import annotations

import copy
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from blockchain.blockchain_service import BlockchainService
from blockchain.local_ledger import LocalLedger
from common.ledger_interface import DuplicateRecord, LedgerService
from common.schemas import ContributionRecord, GlobalModelRecord
from federated_learning.dataset import CLASSES
from federated_learning.federated_server import (build_clients, federated_evaluate,
                                                 run_federation)
from federated_learning.model import create_model, evaluate, get_params, set_params
from traceability.certification import UncertifiedModel, assert_certified
from traceability.hashing import hash_parameters

STATIC = Path(__file__).parent / "static"
CLINIC_MSP = {"clinic_A": "Org1MSP", "clinic_B": "Org2MSP", "clinic_C": "Org3MSP"}
CLINIC_PEER = {"clinic_A": "peer0.org1.example.com:7051",
               "clinic_B": "peer0.org2.example.com:9051",
               "clinic_C": "peer0.org3.example.com:11051"}
STRAT_FR = {"median": "Médiane", "fedavg": "FedAvg", "krum": "Krum", "trimmed_mean": "Trimmed mean"}
PACE = 0.35  # secondes entre deux étapes, pour que le jury suive

app = FastAPI(title="FedTrace dashboard")
_lock = threading.Lock()
_state: dict = {}
_final_params: dict = {}
_ledger: LedgerService | None = None


def _now() -> str:
    return time.strftime("%H:%M:%S")


def _reset(cfg: dict) -> None:
    _state.clear()
    _state.update({
        "status": "running", "config": cfg, "ledger": "…", "error": None,
        "round": 0, "phase": "préparation", "rounds": [], "blocks": [], "final_hash": None,
        "server_events": [], "tamper": None, "provenance": None,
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


def _block(kind, key, tx, signer, round_id, label, duplicate=False, extra=None) -> None:
    def add(s):
        s["blocks"].append({"n": len(s["blocks"]), "kind": kind, "key": key, "tx": tx,
                            "signer": signer, "round": round_id, "label": label,
                            "duplicate": duplicate, "at": _now(), **(extra or {})})
    _set(add)


def _anchor(fn, rec):
    """Ancre ; un doublon (même empreinte déjà ancrée) n'est pas une erreur."""
    try:
        return fn(rec).tx_id, False
    except DuplicateRecord:
        return None, True


class _LiveClient:
    """Enveloppe une clinique pour publier ce qu'elle fait, round par round."""

    def __init__(self, client):
        self.client = client
        self.clinic_id = client.clinic_id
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


class _DashboardHook:
    def __init__(self, ledger: LedgerService, init_hash: str):
        self.ledger = ledger
        self.parent = init_hash
        self.hashes: dict[str, str] = {}

    def on_contributions(self, round_id, updates):
        self.hashes = {c: hash_parameters(p) for c, (p, _) in updates.items()}
        _set(lambda s: s.update(phase=f"round {round_id} : ancrage des contributions"))
        _server_event("recv", f"Round {round_id} : {len(updates)} mises à jour reçues "
                              f"({', '.join(sorted(updates))})")

        def anchor_one(cid):
            h, n = self.hashes[cid], updates[cid][1]
            _set(lambda s: s["clinics"][cid].update(status="signature et ancrage dans Fabric", hash=h))
            _clinic_event(cid, "send", f"Envoie sa mise à jour au serveur (empreinte {h[:12]}…)")
            tx, dup = _anchor(self.ledger.register_contribution, ContributionRecord(
                round_id=round_id, clinic_id=cid, update_hash=h, num_samples=n))
            _set(lambda s: (_clinic_round(cid, round_id).update(hash=h, tx=tx),
                            s["clinics"][cid].update(status="contribution ancrée", tx=tx)))
            _clinic_event(cid, "chain", f"Contribution signée par {CLINIC_MSP[cid]} et ancrée "
                                        f"(transaction {(tx or 'déjà ancrée')[:12]}…)")
            _block("contribution", h, tx, CLINIC_MSP[cid], round_id, f"Contribution de {cid}", dup,
                   {"clinic": cid, "samples": n})

        with ThreadPoolExecutor(max_workers=len(updates)) as pool:
            list(pool.map(anchor_one, sorted(updates)))
        _set(lambda s: s.update(phase=f"round {round_id} : agrégation"))
        time.sleep(PACE)

    def on_global_model(self, round_id, params, strategy, accepted, rejected, metrics):
        h = hash_parameters(params)
        _server_event("agg", f"Round {round_id} : agrégation par {STRAT_FR.get(strategy, strategy)} "
                             f"→ accuracy {metrics['accuracy']:.1%}"
                             + (f", rejetées : {', '.join(rejected)}" if rejected else ""))
        tx, dup = _anchor(self.ledger.register_global_model, GlobalModelRecord(
            round_id=round_id, model_hash=h, parent_model_hash=self.parent, strategy=strategy,
            accepted=[self.hashes[c] for c in accepted],
            rejected=[self.hashes[c] for c in rejected], metrics=metrics))
        _server_event("chain", f"Round {round_id} : modèle global ancré "
                               f"(empreinte {h[:12]}…, transaction {(tx or 'déjà ancrée')[:12]}…)")
        _block("model", h, tx, "Org1MSP", round_id, f"Modèle global du round {round_id}", dup,
               {"parent": self.parent, "strategy": strategy, "accuracy": metrics["accuracy"]})
        self.parent = h

        def upd(s):
            s["round"] = round_id
            s["rounds"].append({"round": round_id, "accuracy": metrics["accuracy"],
                                "f1": metrics["f1"], "distances": metrics["distances"],
                                "accepted": accepted, "rejected": rejected,
                                "model_hash": h, "tx": tx})
            for cid, d in metrics["distances"].items():
                _clinic_round(cid, round_id).update(distance=d)
            for c in s["clinics"].values():
                c["status"] = "en attente du round suivant"
        _set(upd)
        _final_params.clear()
        _final_params.update(copy.deepcopy(params))
        time.sleep(PACE)


def _pick_ledger() -> tuple[LedgerService, str]:
    fabric = BlockchainService(timeout=60)
    if fabric.health():
        return fabric, "fabric"
    path = Path("storage") / f"dashboard_ledger_{int(time.time())}.jsonl"
    return LocalLedger(path), "local"


def _run(cfg: dict) -> None:
    global _ledger
    try:
        ledger, name = _pick_ledger()
        _ledger = ledger
        _set(lambda s: s.update(ledger=name))
        seed = cfg["seed"]
        attack = {cfg["malicious"]: cfg["attack"]} if cfg["malicious"] else None
        clients = build_clients("iid", attack, local_epochs=2, seed=seed)
        for i, c in enumerate(clients):
            c.seed = seed * 10 + i  # sinon la clinique « bruit » renverrait les mêmes poids
            counts = np.bincount(c.data.y_train, minlength=len(CLASSES)).tolist()
            _set(lambda s, c=c, counts=counts: s["clinics"][c.clinic_id].update(
                samples=c.num_samples, test_samples=len(c.data.y_test),
                classes=dict(zip(CLASSES, counts))))
        live = [_LiveClient(c) for c in clients]

        init = get_params(create_model(seed))
        init_hash = hash_parameters(init)
        tx, dup = _anchor(ledger.register_global_model, GlobalModelRecord(
            round_id=0, model_hash=init_hash, parent_model_hash=None, strategy="init",
            accepted=[], rejected=[], metrics={}))
        _server_event("chain", f"Modèle initial ancré (empreinte {init_hash[:12]}…)")
        _block("model", init_hash, tx, "Org1MSP", 0, "Modèle initial (round 0)", dup,
               {"parent": None, "strategy": "init"})
        m0 = federated_evaluate(live, init)
        _set(lambda s: s["rounds"].append({"round": 0, "accuracy": m0["accuracy"], "f1": m0["f1"],
                                           "distances": {}, "accepted": [], "rejected": [],
                                           "model_hash": init_hash, "tx": tx}))

        hook = _DashboardHook(ledger, init_hash)
        _set(lambda s: s.update(phase="round 1 : entraînement local"))
        run_federation(live, cfg["rounds"], cfg["strategy"], hook=hook, seed=seed, save=False)
        _server_event("done", "Fédération terminée")
        _set(lambda s: s.update(status="terminé", phase="terminé", final_hash=hook.parent))
    except Exception as err:  # affiché sur la page plutôt que perdu dans le terminal
        _set(lambda s: s.update(status="erreur", error=f"{type(err).__name__}: {err}"))


class RunConfig(BaseModel):
    strategy: str = "median"
    malicious: str | None = "clinic_C"
    attack: str = "noise"
    rounds: int = 5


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
            "endorsement": "MAJORITY : 2 cliniques sur 3"}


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


@app.post("/api/tamper")
def tamper():
    """Modifie un seul poids du modèle final et tente de le certifier."""
    if not _final_params or _ledger is None:
        raise HTTPException(400, "lancez d'abord une fédération")
    original = copy.deepcopy(_final_params)
    forged = copy.deepcopy(_final_params)
    name = "fc3.bias"
    before = float(forged[name][0])
    forged[name] = forged[name].copy()
    forged[name][0] = np.float32(before + 0.001)

    def check(params):
        try:
            return assert_certified(_ledger, params), True
        except UncertifiedModel as err:
            return str(err), False

    h_ok, ok = check(original)
    h_bad, bad = check(forged)
    result = {"param": f"{name}[0]", "before": round(before, 6), "after": round(before + 0.001, 6),
              "original": {"hash": h_ok, "certified": ok},
              "forged": {"hash": h_bad, "certified": bad}}
    _set(lambda s: s.update(tamper=result))
    return result


@app.get("/api/provenance")
def provenance():
    with _lock:
        final = _state.get("final_hash")
    if not final or _ledger is None:
        raise HTTPException(400, "aucun modèle final")
    chain = [m.model_dump(mode="json") for m in _ledger.get_model_provenance(final)]
    result = {"chain": chain}
    _set(lambda s: s.update(provenance=result))
    return result
