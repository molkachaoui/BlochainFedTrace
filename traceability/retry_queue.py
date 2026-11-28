"""File de reprise persistante des ancrages en échec (Membre 3).

Chaque ancrage qui lève LedgerUnavailable est ajouté en JSONL
(common.paths.retry_queue_path()) ; replay() les rejoue dans l'ordre
d'arrivée dès que le registre répond. L'ordre compte : un modèle global
n'est accepté que si son modèle parent est déjà ancré.

Un enregistrement déjà présent dans le registre (DuplicateRecord) est
considéré comme ancré : rejouer deux fois la file ne crée pas de doublon.
"""
from __future__ import annotations

import json
from pathlib import Path

from common import paths
from common.ledger_interface import DuplicateRecord, LedgerService, LedgerUnavailable
from common.schemas import ContributionRecord, DiagnosisRecord, GlobalModelRecord

KINDS = {
    "contribution": (ContributionRecord, "register_contribution"),
    "model": (GlobalModelRecord, "register_global_model"),
    "diagnosis": (DiagnosisRecord, "register_diagnosis"),
}


class RetryQueue:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else paths.retry_queue_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)

    # ---- lecture ----
    def items(self) -> list[dict]:
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def __len__(self) -> int:
        return len(self.items())

    # ---- écriture ----
    def push(self, kind: str, record: dict) -> None:
        if kind not in KINDS:
            raise ValueError(f"type d'ancrage inconnu : {kind!r}")
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"kind": kind, "record": record}, ensure_ascii=False) + "\n")

    def _rewrite(self, items: list[dict]) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items),
                       encoding="utf-8")
        tmp.replace(self.path)  # remplacement atomique : pas de perte si coupure

    def replay(self, ledger: LedgerService, on_done=None) -> int:
        """Rejoue la file ; renvoie le nombre d'ancrages réussis.

        S'arrête au premier LedgerUnavailable (le reste attend, dans l'ordre).
        `on_done(kind, record, receipt_or_None)` est appelé pour chaque
        élément sorti de la file (receipt None = il était déjà ancré).
        """
        items = self.items()
        done = 0
        while items:
            kind, data = items[0]["kind"], items[0]["record"]
            cls, method = KINDS[kind]
            rec = cls(**data)
            try:
                receipt = getattr(ledger, method)(rec)
            except LedgerUnavailable:
                break
            except DuplicateRecord:
                receipt = None
            items.pop(0)
            self._rewrite(items)
            done += 1
            if on_done:
                on_done(kind, rec, receipt)
        return done
