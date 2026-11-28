"""Service de provenance (Membre 3).

Depuis un diagnostic, reconstitue l'arbre :
diagnostic -> modèle global -> rounds parents (jusqu'au modèle initial)
-> contributions retenues / écartées -> cliniques, avec les tx_id du registre.

Tout vient du registre (jamais du stockage hors chaîne) : c'est ce qui rend
la provenance vérifiable.
"""
from __future__ import annotations

import time
from typing import Optional

from common.ledger_interface import LedgerService, LedgerUnavailable


class ProvenanceUnavailable(Exception):
    """Registre injoignable : la provenance ne peut pas être établie."""


def _latest(history: list[dict]) -> Optional[dict]:
    """Normalise une entrée d'historique (LocalLedger ou Fabric) -> {payload, tx_id, submitter}."""
    if not history:
        return None
    item = history[-1]
    block = item.get("block") or item          # Fabric : {block: {...}} ; local : le bloc lui-même
    return {"payload": block.get("payload", {}), "tx_id": item.get("tx_id") or block.get("tx_id"),
            "submitter_msp": block.get("submitter_msp")}


def _record(ledger: LedgerService, kind: str, key: str) -> Optional[dict]:
    history = [h for h in ledger.get_history(key)
               if h.get("kind", (h.get("block") or {}).get("kind")) == kind]
    return _latest(history)


def _contribution_node(ledger, update_hash: str, fate: str) -> dict:
    rec = _record(ledger, "contribution", update_hash)
    if rec is None:
        return {"update_hash": update_hash, "fate": fate, "anchored": False}
    p = rec["payload"]
    return {"update_hash": update_hash, "fate": fate, "anchored": True,
            "clinic_id": p.get("clinic_id"), "round_id": p.get("round_id"),
            "num_samples": p.get("num_samples"), "privacy_params": p.get("privacy_params"),
            "tx_id": rec["tx_id"], "submitter_msp": rec["submitter_msp"]}


_KEEP = ("accuracy", "f1", "loss", "suspects", "distances")


def _contribution_from_block(update_hash: str, fate: str, block) -> dict:
    if not block:
        return {"update_hash": update_hash, "fate": fate, "anchored": False}
    p = block["payload"]
    return {"update_hash": update_hash, "fate": fate, "anchored": True,
            "clinic_id": p.get("clinic_id"), "round_id": p.get("round_id"),
            "num_samples": p.get("num_samples"), "privacy_params": p.get("privacy_params"),
            "tx_id": block.get("tx_id"), "submitter_msp": block.get("submitter_msp")}


def _model_node(payload: dict, tx_id, contributions: list[dict]) -> dict:
    return {"round_id": payload["round_id"], "model_hash": payload["model_hash"],
            "parent_model_hash": payload.get("parent_model_hash"), "strategy": payload["strategy"],
            "metrics": {k: v for k, v in (payload.get("metrics") or {}).items() if k in _KEEP},
            "tx_id": tx_id, "contributions": contributions}


def _from_bundle(bundle: dict) -> list[dict]:
    """Arbre construit depuis GetProvenanceBundle (un seul appel au registre)."""
    contribs = bundle.get("contributions") or {}
    nodes = []
    for block in bundle.get("models", []):
        m = block["payload"]
        nodes.append(_model_node(m, block.get("tx_id"),
                                 [_contribution_from_block(h, "retenue", contribs.get(h)) for h in m["accepted"]]
                                 + [_contribution_from_block(h, "écartée", contribs.get(h)) for h in m["rejected"]]))
    return nodes


def model_tree(ledger: LedgerService, model_hash: str) -> list[dict]:
    """Chaîne des modèles (du demandé au modèle initial) avec leurs contributions.

    Utilise get_provenance_bundle (un seul appel) quand le registre le propose,
    sinon reconstitue nœud par nœud via l'interface LedgerService.
    """
    try:
        if hasattr(ledger, "get_provenance_bundle"):
            return _from_bundle(ledger.get_provenance_bundle(model_hash=model_hash))
        nodes = []
        for m in ledger.get_model_provenance(model_hash):
            rec = _record(ledger, "model", m.model_hash)
            nodes.append(_model_node(
                m.model_dump(mode="json"), rec["tx_id"] if rec else None,
                [_contribution_node(ledger, h, "retenue") for h in m.accepted]
                + [_contribution_node(ledger, h, "écartée") for h in m.rejected]))
        return nodes
    except LedgerUnavailable as err:
        raise ProvenanceUnavailable(str(err)) from err


def provenance_tree(ledger: LedgerService, diagnosis_id: str) -> dict:
    """Arbre complet depuis un diagnostic ; lève ProvenanceUnavailable si registre absent."""
    start = time.perf_counter()
    try:
        if hasattr(ledger, "get_provenance_bundle"):
            bundle = ledger.get_provenance_bundle(diagnosis_id=diagnosis_id)
            block = bundle.get("diagnosis")
            if not block:
                raise KeyError(f"diagnostic inconnu du registre : {diagnosis_id}")
            diagnosis, models = {**block["payload"], "tx_id": block.get("tx_id")}, _from_bundle(bundle)
        else:
            diag = ledger.verify_diagnosis(diagnosis_id)
            if diag is None:
                raise KeyError(f"diagnostic inconnu du registre : {diagnosis_id}")
            rec = _record(ledger, "diagnosis", diagnosis_id)
            diagnosis = {**diag.model_dump(mode="json"), "tx_id": rec["tx_id"] if rec else None}
            models = model_tree(ledger, diag.model_hash)
    except LedgerUnavailable as err:
        raise ProvenanceUnavailable(str(err)) from err
    clinics = sorted({c["clinic_id"] for m in models for c in m["contributions"] if c.get("clinic_id")})
    return {
        "diagnosis": diagnosis,
        "model_certified": bool(models),
        "models": models,
        "clinics": clinics,
        "rounds": len(models),
        "elapsed_ms": round((time.perf_counter() - start) * 1000, 2),
    }
