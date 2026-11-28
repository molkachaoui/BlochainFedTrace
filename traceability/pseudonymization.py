"""Pseudonymes de cas (Membre 3).

HMAC-SHA256 avec une clé secrète conservée HORS chaîne et hors dépôt :
- variable d'environnement FEDTRACE_PSEUDO_KEY si elle existe ;
- sinon une clé aléatoire créée une fois dans storage/secrets/pseudo_key
  (le dossier storage/ est ignoré par git).

Sans la clé, on ne peut pas retrouver l'identifiant d'origine ni le deviner
par force brute sur des identifiants courts. La table de correspondance
éventuelle (pseudonyme -> identifiant) reste elle aussi dans storage/secrets/.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
from pathlib import Path

from common import paths

PREFIX = "CASE-"
LENGTH = 12  # caractères hexadécimaux : 48 bits, collisions négligeables ici


def _secrets_dir() -> Path:
    return paths.root() / "secrets"


def _key() -> bytes:
    env = os.environ.get("FEDTRACE_PSEUDO_KEY")
    if env:
        return env.encode("utf-8")
    path = _secrets_dir() / "pseudo_key"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_hex(32), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip().encode("utf-8")


def pseudonymize(case_identifier: str, key: bytes | None = None) -> str:
    """Pseudonyme stable d'un cas : même identifiant + même clé = même pseudonyme."""
    if not case_identifier:
        raise ValueError("identifiant de cas vide")
    digest = hmac.new(key or _key(), case_identifier.encode("utf-8"), hashlib.sha256).hexdigest()
    return PREFIX + digest[:LENGTH].upper()


class PseudonymTable:
    """Table de correspondance protégée, hors chaîne (storage/secrets/pseudonyms.json)."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else _secrets_dir() / "pseudonyms.json"

    def _load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def register(self, case_identifier: str) -> str:
        """Calcule le pseudonyme et mémorise la correspondance hors chaîne."""
        pseudo = pseudonymize(case_identifier)
        table = self._load()
        table[pseudo] = case_identifier
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(table, indent=1, ensure_ascii=False), encoding="utf-8")
        return pseudo

    def resolve(self, pseudonym: str) -> str | None:
        """Retrouve l'identifiant (réservé à la clinique qui détient la table)."""
        return self._load().get(pseudonym)
