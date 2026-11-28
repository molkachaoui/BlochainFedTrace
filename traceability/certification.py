"""Porte de certification, diagnostic certifié et audit d'explication (Membre 3).

Avant chaque diagnostic :
  1. calculer l'empreinte du modèle EFFECTIVEMENT chargé ;
  2. demander au registre s'il est certifié (ancré par la fédération) ;
     sinon -> UncertifiedModel, le diagnostic est refusé ;
     registre injoignable -> RegistryUnavailable, refusé aussi : on ne
     présente jamais un résultat comme vérifié sans le registre ;
  3. prédire (module du Membre 1), produire l'explication, la stocker hors
     chaîne, ancrer la décision avec les deux empreintes.

Lors d'un audit, l'explication stockée est rechargée, son empreinte
recalculée et comparée à celle ancrée : toute modification est détectée.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass
from typing import Optional

import numpy as np

from common import paths
from common.ledger_interface import LedgerService, LedgerUnavailable
from common.schemas import DiagnosisRecord
from traceability.hashing import NamedParams, hash_explanation, hash_parameters
from traceability.pseudonymization import pseudonymize

DISCLAIMER = ("Prototype pédagogique sur données synthétiques : la probabilité et le statut "
              "sont des métadonnées de traçabilité, pas une validation médicale.")


class UncertifiedModel(Exception):
    """Le modèle chargé ne correspond à aucun round ancré : diagnostic refusé."""


class RegistryUnavailable(Exception):
    """Le registre ne répond pas : impossible de vérifier, diagnostic refusé."""


def assert_certified(ledger: LedgerService, params: NamedParams) -> str:
    """Renvoie l'empreinte du modèle s'il est certifié, sinon lève UncertifiedModel."""
    model_hash = hash_parameters(params)
    try:
        certified = ledger.verify_model(model_hash)
    except LedgerUnavailable as err:
        raise RegistryUnavailable(str(err)) from err
    if not certified:
        raise UncertifiedModel(model_hash)
    return model_hash


# ---------------------------------------------------------------- explication
def explain(params: NamedParams, x_clean: np.ndarray) -> dict:
    """Explication par occlusion : pour chaque variable, on la remplace par la
    valeur normale de référence et on mesure la baisse de probabilité de la
    classe prédite. Positif = la variable pousse vers ce diagnostic."""
    from federated_learning.dataset import CLASSES, FEATURES, clean
    from federated_learning.model import predict_proba

    x = np.asarray(x_clean, dtype=np.float32).reshape(1, -1)
    probs = predict_proba(params, x)[0]
    cls = int(np.argmax(probs))
    reference = clean(np.full((1, len(FEATURES)), np.nan, dtype=np.float32))[0]
    contributions = {}
    for i, name in enumerate(FEATURES):
        occluded = x.copy()
        occluded[0, i] = reference[i]
        contributions[name] = round(float(probs[cls] - predict_proba(params, occluded)[0][cls]), 4)
    top = sorted(contributions, key=lambda k: -abs(contributions[k]))[:3]
    return {
        "predicted_class": CLASSES[cls],
        "probabilities": {c: round(float(p), 4) for c, p in zip(CLASSES, probs)},
        "method": "occlusion (variable remplacée par sa valeur normale)",
        "feature_contributions": contributions,
        "summary": f"Classe « {CLASSES[cls]} » ({probs[cls]:.0%}) ; variables les plus "
                   f"influentes : {', '.join(top)}.",
    }


@dataclass
class DiagnosisResult:
    diagnosis_id: str
    model_hash: str
    explanation_hash: str
    case_pseudonym: str
    clinic_id: str
    predicted_class: str
    probability: float
    tx_id: Optional[str]
    anchor_status: str            # anchored | pending (registre tombé juste après la vérification)
    explanation: dict

    def to_dict(self) -> dict:
        return asdict(self)


def diagnose(ledger: LedgerService, params: NamedParams, x_clean: np.ndarray,
             case_identifier: str, clinic_id: str, diagnosis_id: Optional[str] = None,
             agent=None) -> DiagnosisResult:
    """Diagnostic certifié : refusé (exception) si le modèle n'est pas certifié.

    `agent` (AnchoringAgent, facultatif) : si fourni, l'ancrage de la décision
    passe par lui, donc par la file de reprise en cas de panne.
    """
    model_hash = assert_certified(ledger, params)
    diagnosis_id = diagnosis_id or f"D-{uuid.uuid4().hex[:10].upper()}"
    pseudo = pseudonymize(case_identifier)
    explanation = {"diagnosis_id": diagnosis_id, "model_hash": model_hash,
                   "case_pseudonym": pseudo, "clinic_id": clinic_id,
                   **explain(params, x_clean), "disclaimer": DISCLAIMER}
    path = paths.explanation_path(diagnosis_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(explanation, indent=1, ensure_ascii=False), encoding="utf-8")
    explanation_hash = hash_explanation(explanation)
    prob = explanation["probabilities"][explanation["predicted_class"]]
    rec = DiagnosisRecord(diagnosis_id=diagnosis_id, model_hash=model_hash,
                          explanation_hash=explanation_hash, clinic_id=clinic_id,
                          case_pseudonym=pseudo, probability=prob, validation_status="certified")
    if agent is not None:
        entry = agent.anchor("diagnosis", rec, clinic_id=clinic_id)
        tx, status = entry["tx_id"], entry["status"]
    else:
        try:
            tx, status = ledger.register_diagnosis(rec).tx_id, "anchored"
        except LedgerUnavailable as err:
            raise RegistryUnavailable(str(err)) from err
    return DiagnosisResult(diagnosis_id, model_hash, explanation_hash, pseudo, clinic_id,
                           explanation["predicted_class"], prob, tx, status, explanation)


# ---------------------------------------------------------------------- audit
def load_explanation(diagnosis_id: str) -> Optional[dict]:
    path = paths.explanation_path(diagnosis_id)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def audit_explanation(ledger: LedgerService, diagnosis_id: str) -> dict:
    """Recalcule l'empreinte de l'explication stockée et la compare à celle ancrée.

    status : intact | falsified | missing (fichier absent) | unknown (pas
    de diagnostic ancré) | unavailable (registre injoignable : rien n'est
    déclaré vérifié).
    """
    try:
        rec = ledger.verify_diagnosis(diagnosis_id)
    except LedgerUnavailable as err:
        return {"diagnosis_id": diagnosis_id, "status": "unavailable", "error": str(err)}
    if rec is None:
        return {"diagnosis_id": diagnosis_id, "status": "unknown"}
    stored = load_explanation(diagnosis_id)
    if stored is None:
        return {"diagnosis_id": diagnosis_id, "status": "missing",
                "anchored_hash": rec.explanation_hash}
    recomputed = hash_explanation(stored)
    try:
        model_certified = ledger.verify_model(rec.model_hash)
    except LedgerUnavailable:
        model_certified = None
    return {"diagnosis_id": diagnosis_id,
            "status": "intact" if recomputed == rec.explanation_hash else "falsified",
            "anchored_hash": rec.explanation_hash, "recomputed_hash": recomputed,
            "model_hash": rec.model_hash, "model_certified": model_certified}
