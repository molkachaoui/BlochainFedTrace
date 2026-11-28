"""API REST FedTrace (Membre 3) : rounds, vérification, diagnostics, provenance.

Lancer : uvicorn backend.api:app --reload      (documentation : /docs)
Registre : FEDTRACE_LEDGER=local (défaut) ou real (Fabric via la passerelle).

Toute réponse qui dépend du registre renvoie 503 si celui-ci ne répond pas :
un résultat n'est jamais présenté comme vérifié sans lui.
"""
from __future__ import annotations

import json
from typing import Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from blockchain.factory import get_ledger
from common import paths
from common.ledger_interface import LedgerService, LedgerUnavailable
from federated_learning.federated_server import build_clients, privacy_parameters, run_federation
from traceability.anchoring_agent import AnchoringAgent
from traceability.certification import (RegistryUnavailable, UncertifiedModel,
                                        audit_explanation, diagnose)
from traceability.hashing import load_npz
from traceability.provenance import ProvenanceUnavailable, model_tree, provenance_tree

app = FastAPI(title="FedTrace", description="Ancrage et vérification de la provenance "
                                            "d'un apprentissage fédéré (prototype pédagogique).")
_ctx: dict = {"ledger": None, "agent": None, "clients": {}, "history": [], "rounds": 0}


def ledger() -> LedgerService:
    if _ctx["ledger"] is None:
        _ctx["ledger"] = get_ledger()
    return _ctx["ledger"]


def _unavailable(err: Exception):
    raise HTTPException(503, f"registre indisponible, rien n'est déclaré vérifié : {err}")


class RunRequest(BaseModel):
    rounds: int = 3
    strategy: str = "median_filter"
    mode: str = "iid"
    malicious: Optional[str] = None
    attack: str = "noise"
    local_epochs: int = 2


class DiagnosisRequest(BaseModel):
    clinic_id: str = "clinic_A"
    patient: int = 0                  # index d'un patient de test fictif de la clinique
    round_id: Optional[int] = None    # modèle à charger (défaut : dernier round)


@app.get("/health")
def health():
    try:
        ledger().verify_model("0" * 64)
        reachable = True
    except LedgerUnavailable:
        reachable = False
    return {"status": "ok", "ledger": type(ledger()).__name__, "ledger_reachable": reachable,
            "pending_anchors": len(_ctx["agent"].queue) if _ctx["agent"] else 0}


@app.post("/rounds/run")
def run_rounds(req: RunRequest):
    """Lance une fédération ancrée (synchrone : quelques secondes par round)."""
    attack = {req.malicious: req.attack} if req.malicious else None
    clients = build_clients(req.mode, attack, local_epochs=req.local_epochs)
    agent = AnchoringAgent(ledger(), privacy=privacy_parameters(clients))
    history = run_federation(clients, max(1, min(req.rounds, 20)), req.strategy, hook=agent)
    _ctx.update(agent=agent, clients={c.clinic_id: c for c in clients}, history=history,
                rounds=len(history) - 1)
    return {"rounds": history, "final_model_hash": agent.parent,
            "final_model_status": agent.status(agent.parent), "pending_anchors": len(agent.queue)}


@app.get("/rounds")
def rounds():
    """Rounds de la dernière fédération et journal d'ancrage (tx_id, statuts)."""
    journal = _ctx["agent"].journal if _ctx["agent"] else (
        json.loads(paths.anchoring_log_path().read_text(encoding="utf-8"))
        if paths.anchoring_log_path().exists() else [])
    return {"rounds": _ctx["history"], "journal": journal}


@app.post("/anchors/replay")
def replay():
    """Rejoue la file de reprise (après un redémarrage du registre)."""
    if not _ctx["agent"]:
        raise HTTPException(400, "aucune fédération lancée")
    n = _ctx["agent"].flush()
    return {"replayed": n, "pending_anchors": len(_ctx["agent"].queue)}


@app.get("/models/{model_hash}/verify")
def verify_model(model_hash: str):
    try:
        return {"model_hash": model_hash, "certified": ledger().verify_model(model_hash)}
    except LedgerUnavailable as err:
        _unavailable(err)


@app.get("/models/{model_hash}/provenance")
def provenance(model_hash: str):
    try:
        return model_tree(ledger(), model_hash)
    except ProvenanceUnavailable as err:
        _unavailable(err)


@app.post("/diagnoses")
def submit_diagnosis(req: DiagnosisRequest):
    """Décision de test : porte de certification, prédiction, explication, ancrage."""
    if req.clinic_id not in _ctx["clients"]:
        raise HTTPException(400, "lancez d'abord une fédération (POST /rounds/run)")
    data = _ctx["clients"][req.clinic_id].data
    idx = req.patient % len(data.y_test)
    params = load_npz(paths.global_model_path(req.round_id if req.round_id is not None else _ctx["rounds"]))
    try:
        res = diagnose(ledger(), params, data.X_test[idx], f"{req.clinic_id}-test-{idx:04d}",
                       req.clinic_id, agent=_ctx["agent"])
    except UncertifiedModel as err:
        raise HTTPException(403, f"modèle non certifié, diagnostic refusé : {err}")
    except RegistryUnavailable as err:
        _unavailable(err)
    return res.to_dict()


@app.get("/diagnoses/{diagnosis_id}/verify")
def verify_diagnosis(diagnosis_id: str):
    """Audit : empreinte de l'explication stockée recalculée et comparée à l'ancrée."""
    result = audit_explanation(ledger(), diagnosis_id)
    if result["status"] == "unavailable":
        _unavailable(result.get("error"))
    return result


@app.get("/diagnoses/{diagnosis_id}/provenance")
def diagnosis_provenance(diagnosis_id: str):
    try:
        return provenance_tree(ledger(), diagnosis_id)
    except ProvenanceUnavailable as err:
        _unavailable(err)
    except KeyError as err:
        raise HTTPException(404, str(err))


@app.get("/history/{key}")
def history(key: str):
    try:
        return ledger().get_history(key)
    except LedgerUnavailable as err:
        _unavailable(err)
