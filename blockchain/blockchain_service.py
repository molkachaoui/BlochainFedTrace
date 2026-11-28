"""Implémentation de LedgerService sur Hyperledger Fabric (décision D5).

Python ne parle pas directement à Fabric : il appelle la passerelle REST
locale (blockchain/gateway/server.js), qui soumet les transactions au
chaincode `fedtrace` avec l'identité de la clinique concernée.

Adresse de la passerelle : FEDTRACE_GATEWAY_URL (défaut http://localhost:3000).
Activation pour tout le projet : FEDTRACE_LEDGER=real.
Bibliothèque standard uniquement (urllib) : aucune dépendance à installer.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from common.ledger_interface import DuplicateRecord, LedgerService, LedgerUnavailable
from common.schemas import (ContributionRecord, DiagnosisRecord,
                            GlobalModelRecord, TxReceipt)

DEFAULT_URL = "http://localhost:3000"


class BlockchainService(LedgerService):
    def __init__(self, base_url: Optional[str] = None, timeout: float = 30.0):
        self.base_url = (base_url or os.environ.get("FEDTRACE_GATEWAY_URL", DEFAULT_URL)).rstrip("/")
        self.timeout = timeout

    # ---- interne ----
    def _request(self, method: str, path: str, body: Optional[dict] = None):
        """Appelle la passerelle ; traduit les erreurs HTTP en exceptions du contrat."""
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", errors="replace")
            if err.code == 404:
                return None
            if err.code == 409:
                raise DuplicateRecord(detail) from err
            if err.code == 403:
                raise PermissionError(detail) from err
            if err.code == 400:
                raise ValueError(detail) from err
            raise LedgerUnavailable(f"passerelle Fabric : {err.code} {detail}") from err
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            raise LedgerUnavailable(f"passerelle Fabric injoignable : {err}") from err

    @staticmethod
    def _quote(key: str) -> str:
        return urllib.parse.quote(key, safe="")

    def _register(self, kind: str, rec) -> TxReceipt:
        out = self._request("POST", f"/{kind}", rec.model_dump(mode="json"))
        return TxReceipt(tx_id=out["tx_id"], record_key=out["record_key"])

    def health(self) -> bool:
        """True si la passerelle répond."""
        try:
            return (self._request("GET", "/health") or {}).get("status") == "ok"
        except LedgerUnavailable:
            return False

    # ---- écritures ----
    def register_contribution(self, rec: ContributionRecord) -> TxReceipt:
        return self._register("contribution", rec)

    def register_global_model(self, rec: GlobalModelRecord) -> TxReceipt:
        return self._register("model", rec)

    def register_diagnosis(self, rec: DiagnosisRecord) -> TxReceipt:
        return self._register("diagnosis", rec)

    # ---- lectures ----
    def verify_model(self, model_hash: str) -> bool:
        out = self._request("GET", f"/model/{self._quote(model_hash)}/exists")
        return bool(out and out.get("exists"))

    def verify_diagnosis(self, diagnosis_id: str) -> Optional[DiagnosisRecord]:
        block = self._request("GET", f"/diagnosis/{self._quote(diagnosis_id)}")
        return DiagnosisRecord(**block["payload"]) if block else None

    def get_model_provenance(self, model_hash: str) -> list[GlobalModelRecord]:
        chain = self._request("GET", f"/provenance/{self._quote(model_hash)}") or []
        return [GlobalModelRecord(**m) for m in chain]

    def get_provenance_bundle(self, model_hash: str = "", diagnosis_id: str = "") -> dict:
        """Arbre de provenance en un seul appel (optionnel, voir traceability/provenance.py)."""
        q = f"?diagnosis={self._quote(diagnosis_id)}" if diagnosis_id else ""
        return self._request("GET", f"/bundle/{self._quote(model_hash or '-')}{q}") or {}

    def get_history(self, key: str) -> list[dict]:
        return self._request("GET", f"/history/{self._quote(key)}") or []
