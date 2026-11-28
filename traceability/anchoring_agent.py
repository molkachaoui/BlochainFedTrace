"""Agent d'ancrage (Membre 3) — implémente common.hooks.AnchoringHook.

Pour chaque round :
  1. on_contributions (AVANT l'agrégation) : empreinte canonique de chaque
     mise à jour, ancrage d'un ContributionRecord par clinique ;
  2. on_global_model (APRÈS l'agrégation) : empreinte du modèle global,
     clinic_id -> update_hash pour les contributions retenues / écartées,
     ancrage d'un GlobalModelRecord relié au modèle parent.

Règles :
- registre indisponible -> l'ancrage part dans la RetryQueue (statut
  « en attente ») ; tant que la file n'est pas vide, les ancrages suivants s'y
  ajoutent aussi, pour garder l'ordre (contributions, modèle, modèle suivant) ;
- un modèle n'est publié (ancré, donc certifiable) que si toutes les
  contributions de son round sont ancrées : sinon il attend dans la file, ou
  il est bloqué si une contribution a été refusée par le registre ;
- chaque ancrage est noté dans un journal hors chaîne (statut, tx_id, round,
  clinique) pour l'interface d'audit.
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Optional

from common import paths
from common.ledger_interface import DuplicateRecord, LedgerService, LedgerUnavailable
from common.schemas import ContributionRecord, GlobalModelRecord
from traceability.hashing import NamedParams, hash_contribution, hash_global_model
from traceability.retry_queue import KINDS, RetryQueue

ANCHORED, PENDING, DUPLICATE, FAILED, BLOCKED = "anchored", "pending", "duplicate", "failed", "blocked"
DEFAULT_PRIVACY = {"method": "simulation", "differential_privacy": False}
_KEY_FIELD = {"contribution": "update_hash", "model": "model_hash", "diagnosis": "diagnosis_id"}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class AnchoringAgent:
    def __init__(self, ledger: LedgerService, queue: Optional[RetryQueue] = None,
                 privacy: Optional[dict[str, dict]] = None,
                 anchor_contributions: bool = True,
                 listener: Optional[Callable[[dict], None]] = None,
                 persist: bool = True, parallel: bool = True):
        """
        privacy              : clinic_id -> paramètres de confidentialité déclarés ;
        anchor_contributions : False = configuration « ancrage des modèles seuls » (§13) ;
        listener             : appelé avec chaque entrée du journal (dashboard) ;
        persist              : écrire le journal dans storage/anchoring_log.json.
        """
        self.ledger = ledger
        self.queue = queue if queue is not None else RetryQueue()
        self.privacy = privacy or {}
        self.anchor_contributions = anchor_contributions
        self.listener = listener
        self.persist = persist
        self.parallel = parallel                  # contributions d'un round ancrées en parallèle
        self.parent: Optional[str] = None
        self.hashes: dict[str, str] = {}          # round courant : clinic_id -> update_hash
        self.journal: list[dict] = []
        self._lock = threading.RLock()            # dashboard : ancrage et rejeu depuis 2 threads

    # ---- journal ----
    def _notify(self, entry: dict) -> None:
        if self.listener:
            self.listener(dict(entry))

    def _log(self, entry: dict) -> dict:
        entry.setdefault("at", _now())
        self.journal.append(entry)
        self._save()
        self._notify(entry)
        return entry

    def _save(self) -> None:
        if self.persist:
            path = paths.anchoring_log_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(self.journal, indent=1, ensure_ascii=False), encoding="utf-8")

    def _entry(self, kind: str, key: str) -> Optional[dict]:
        for e in reversed(self.journal):
            if e["kind"] == kind and e["key"] == key:
                return e
        return None

    def status(self, model_hash: str) -> str:
        """anchored | pending | blocked | failed | duplicate | unknown."""
        e = self._entry("model", model_hash)
        return e["status"] if e else "unknown"

    def is_published(self, model_hash: str) -> bool:
        return self.status(model_hash) in (ANCHORED, DUPLICATE)

    def tx_for(self, kind: str, key: str) -> Optional[str]:
        e = self._entry(kind, key)
        return e.get("tx_id") if e else None

    def pending(self) -> int:
        return len(self.queue)

    # ---- ancrage ----
    def anchor(self, kind: str, rec, **meta) -> dict:
        """Ancre un enregistrement (ou le met en file) et renvoie l'entrée du journal."""
        with self._lock:
            return self._anchor(kind, rec, **meta)

    def _anchor(self, kind: str, rec, **meta) -> dict:
        key = getattr(rec, _KEY_FIELD[kind])
        entry = {"kind": kind, "key": key, "round_id": getattr(rec, "round_id", None),
                 "tx_id": None, **meta}
        if len(self.queue):
            self.flush()
        if len(self.queue):           # le registre ne répond toujours pas : on garde l'ordre
            self.queue.push(kind, rec.model_dump(mode="json"))
            return self._log({**entry, "status": PENDING})
        method = getattr(self.ledger, KINDS[kind][1])
        try:
            receipt = method(rec)
            return self._log({**entry, "status": ANCHORED, "tx_id": receipt.tx_id})
        except LedgerUnavailable as err:
            self.queue.push(kind, rec.model_dump(mode="json"))
            return self._log({**entry, "status": PENDING, "error": str(err)})
        except DuplicateRecord:
            return self._log({**entry, "status": DUPLICATE})
        except (ValueError, PermissionError) as err:
            return self._log({**entry, "status": FAILED, "error": str(err)})

    def flush(self) -> int:
        """Rejoue la file de reprise ; met le journal à jour. Renvoie le nombre rejoué."""
        with self._lock:
            return self._flush()

    def _flush(self) -> int:
        def done(kind, rec, receipt):
            e = self._entry(kind, getattr(rec, _KEY_FIELD[kind]))
            if e:
                e["status"] = ANCHORED if receipt else DUPLICATE
                e["tx_id"] = receipt.tx_id if receipt else e.get("tx_id")
                e["replayed_at"] = _now()
                e.pop("error", None)
                self._notify({**e, "event": "replayed"})
        n = self.queue.replay(self.ledger, on_done=done)
        if n:
            self._save()
        return n

    # ---- AnchoringHook ----
    def on_initial_model(self, params: NamedParams) -> dict:
        h = hash_global_model(params)
        rec = GlobalModelRecord(round_id=0, model_hash=h, parent_model_hash=None, strategy="init",
                                accepted=[], rejected=[], metrics={},
                                model_ref=paths.storage_ref(paths.global_model_path(0)))
        self.parent = h
        return self.anchor("model", rec)

    def on_contributions(self, round_id: int, updates: dict[str, tuple[NamedParams, int]]) -> None:
        self.hashes = {cid: hash_contribution(p) for cid, (p, _) in updates.items()}
        if not self.anchor_contributions:
            return
        recs = {cid: ContributionRecord(
            round_id=round_id, clinic_id=cid, update_hash=self.hashes[cid],
            num_samples=updates[cid][1],
            privacy_params=self.privacy.get(cid, DEFAULT_PRIVACY),
            update_ref=paths.storage_ref(paths.update_path(round_id, cid))) for cid in sorted(updates)}
        with self._lock:
            if len(self.queue):
                self._flush()
            if self.parallel and not len(self.queue):
                # Chaque clinique signe avec sa propre identité : les transactions sont
                # indépendantes et entrent dans le même bloc Fabric (surcoût ÷ nb de cliniques).
                with ThreadPoolExecutor(max_workers=len(recs)) as pool:
                    outcomes = dict(zip(recs, pool.map(self._try_register, recs.values())))
                for cid, rec in recs.items():
                    self._record_outcome("contribution", rec, outcomes[cid], clinic_id=cid)
            else:
                for cid, rec in recs.items():
                    self._anchor("contribution", rec, clinic_id=cid)

    def _try_register(self, rec):
        try:
            return ANCHORED, self.ledger.register_contribution(rec).tx_id, None
        except LedgerUnavailable as err:
            return PENDING, None, str(err)
        except DuplicateRecord:
            return DUPLICATE, None, None
        except (ValueError, PermissionError) as err:
            return FAILED, None, str(err)

    def _record_outcome(self, kind, rec, outcome, **meta) -> dict:
        status, tx, err = outcome
        if status == PENDING:
            self.queue.push(kind, rec.model_dump(mode="json"))
        entry = {"kind": kind, "key": getattr(rec, _KEY_FIELD[kind]), "round_id": rec.round_id,
                 "tx_id": tx, "status": status, **meta}
        if err:
            entry["error"] = err
        return self._log(entry)

    def on_global_model(self, round_id: int, params: NamedParams, strategy: str,
                        accepted: list[str], rejected: list[str], metrics: dict) -> dict:
        h = hash_global_model(params)
        rec = GlobalModelRecord(
            round_id=round_id, model_hash=h, parent_model_hash=self.parent, strategy=strategy,
            accepted=[self.hashes[c] for c in accepted], rejected=[self.hashes[c] for c in rejected],
            metrics=metrics, model_ref=paths.storage_ref(paths.global_model_path(round_id)))
        self.parent = h
        if self.anchor_contributions:
            refused = [e for e in self.journal if e["kind"] == "contribution"
                       and e["round_id"] == round_id and e["status"] == FAILED]
            if refused:   # règle obligatoire non satisfaite : le modèle n'est pas publié
                return self._log({"kind": "model", "key": h, "round_id": round_id, "tx_id": None,
                                  "status": BLOCKED,
                                  "error": f"{len(refused)} contribution(s) refusée(s) par le registre"})
        return self.anchor("model", rec)
