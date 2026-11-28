"""Mesures de performance et comparaison des 3 configurations (§13).

  (1) fédération seule                         : NoOpHook
  (2) fédération + ancrage des modèles          : AnchoringAgent(anchor_contributions=False)
  (3) fédération + contributions + certification: AnchoringAgent complet + porte de
                                                  certification avant chaque diagnostic

Mesuré : durée par round, surcoût d'ancrage par round, transactions et octets
écrits par round, croissance du registre, temps de la porte de certification,
temps de reconstitution de la provenance, taux de détection des falsifications
(explications et modèles modifiés), taux de faux refus de la certification.

python -m traceability.measures                          # registre local
python -m traceability.measures --ledger real            # Hyperledger Fabric (passerelle lancée)
python -m traceability.measures --save docs/resultats    # écrit mesures.csv et mesures.md
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import tempfile
import time
from pathlib import Path

import numpy as np

from common import paths
from common.hooks import NoOpHook
from common.ledger_interface import LedgerService
from federated_learning.federated_server import build_clients, privacy_parameters, run_federation
from traceability.anchoring_agent import AnchoringAgent
from traceability.certification import UncertifiedModel, audit_explanation, diagnose
from traceability.hashing import load_npz
from traceability.provenance import provenance_tree

CONFIGS = ("1. fédération seule", "2. + ancrage des modèles", "3. + contributions et certification")


class CountingLedger(LedgerService):
    """Enveloppe un registre et compte écritures, octets et temps passé dans le registre."""

    def __init__(self, inner: LedgerService):
        self.inner = inner
        self.writes = 0
        self.bytes = 0
        self.seconds = 0.0

    def _write(self, name, rec):
        self.writes += 1
        self.bytes += len(json.dumps(rec.model_dump(mode="json"), separators=(",", ":")).encode())
        start = time.perf_counter()
        try:
            return getattr(self.inner, name)(rec)
        finally:
            self.seconds += time.perf_counter() - start

    def register_contribution(self, rec): return self._write("register_contribution", rec)
    def register_global_model(self, rec): return self._write("register_global_model", rec)
    def register_diagnosis(self, rec): return self._write("register_diagnosis", rec)
    def verify_model(self, h): return self.inner.verify_model(h)
    def verify_diagnosis(self, d): return self.inner.verify_diagnosis(d)
    def get_model_provenance(self, h): return self.inner.get_model_provenance(h)
    def get_history(self, k): return self.inner.get_history(k)
    def get_provenance_bundle(self, model_hash="", diagnosis_id=""):
        return self.inner.get_provenance_bundle(model_hash, diagnosis_id)


class TimedHook:
    """Mesure le temps passé dans le hook (= surcoût de l'ancrage) à chaque round."""

    def __init__(self, hook):
        self.hook = hook
        self.seconds = 0.0

    def _timed(self, name, *args):
        start = time.perf_counter()
        try:
            return getattr(self.hook, name)(*args)
        finally:
            self.seconds += time.perf_counter() - start

    def on_initial_model(self, params):
        if hasattr(self.hook, "on_initial_model"):
            return self._timed("on_initial_model", params)

    def on_contributions(self, *args): return self._timed("on_contributions", *args)
    def on_global_model(self, *args): return self._timed("on_global_model", *args)


def _make_ledger(kind: str) -> LedgerService:
    if kind == "real":
        from blockchain.blockchain_service import BlockchainService
        return BlockchainService()
    from blockchain.local_ledger import LocalLedger
    return LocalLedger(paths.ledger_path())


def run_config(config: int, ledger_kind: str, rounds: int, n_diag: int, seed: int) -> dict:
    """Une configuration, dans un stockage hors chaîne neuf."""
    os.environ["FEDTRACE_STORAGE"] = tempfile.mkdtemp(prefix=f"fedtrace_cfg{config}_")
    clients = build_clients("iid", None, local_epochs=2, seed=seed)
    ledger = CountingLedger(_make_ledger(ledger_kind)) if config > 1 else None
    if config == 1:
        hook = TimedHook(NoOpHook())
    else:
        hook = TimedHook(AnchoringAgent(ledger, privacy=privacy_parameters(clients),
                                        anchor_contributions=config == 3))
    start = time.perf_counter()
    history = run_federation(clients, rounds, "median_filter", hook=hook, seed=seed)
    total = time.perf_counter() - start
    row = {"configuration": CONFIGS[config - 1], "registre": ledger_kind if ledger else "aucun",
           "rounds": rounds, "accuracy_finale": history[-1]["accuracy"],
           "duree_par_round_s": round(total / rounds, 3),
           "surcout_ancrage_par_round_ms": round(hook.seconds / rounds * 1000, 1),
           "transactions_par_round": round(ledger.writes / rounds, 2) if ledger else 0,
           "octets_ecrits_par_round": round(ledger.bytes / rounds) if ledger else 0,
           "taille_registre_octets": ledger.bytes if ledger else 0}
    if config < 3:
        return row

    # ---- porte de certification, provenance, falsifications ----
    final = load_npz(paths.global_model_path(rounds))
    rng = np.random.default_rng(seed)
    gate, prov, refused, detected_expl, detected_model, ids = [], [], 0, 0, 0, []
    for i in range(n_diag):
        c = clients[i % 3]
        x = c.data.X_test[i % len(c.data.y_test)]
        t0 = time.perf_counter()
        try:
            res = diagnose(ledger, final, x, f"bench-{seed}-{i}", c.clinic_id)
            ids.append(res.diagnosis_id)
        except UncertifiedModel:
            refused += 1                                 # faux refus : le modèle est légitime
        gate.append(time.perf_counter() - t0)
        # modèle modifié : un poids au hasard, de ±1e-4 à ±1e-1
        forged = {k: v.copy() for k, v in final.items()}
        name = sorted(forged)[rng.integers(len(forged))]
        flat = forged[name].reshape(-1)
        flat[rng.integers(flat.size)] += float(rng.choice([-1, 1]) * 10 ** rng.uniform(-4, -1))
        try:
            diagnose(ledger, forged, x, f"bench-forged-{seed}-{i}", c.clinic_id)
        except UncertifiedModel:
            detected_model += 1
    for d in ids:
        t0 = time.perf_counter()
        provenance_tree(ledger, d)
        prov.append(time.perf_counter() - t0)
        path = paths.explanation_path(d)
        expl = json.loads(path.read_text(encoding="utf-8"))
        feat = sorted(expl["feature_contributions"])[rng.integers(len(expl["feature_contributions"]))]
        expl["feature_contributions"][feat] = round(expl["feature_contributions"][feat] + 0.0001, 4)
        path.write_text(json.dumps(expl, ensure_ascii=False), encoding="utf-8")
        detected_expl += audit_explanation(ledger, d)["status"] == "falsified"
    row.update({
        "diagnostics": n_diag,
        "porte_certification_ms": round(statistics.mean(gate) * 1000, 1),
        "provenance_ms": round(statistics.mean(prov) * 1000, 1) if prov else None,
        "detection_explications_falsifiees": f"{detected_expl}/{len(ids)}",
        "detection_modeles_modifies": f"{detected_model}/{n_diag}",
        "taux_faux_refus": f"{refused}/{n_diag}",
        "taille_registre_octets": ledger.bytes,
    })
    return row


def run_all(ledger_kind: str = "local", rounds: int = 5, n_diag: int = 20, seed: int = 42) -> list[dict]:
    # Échauffement non mesuré (chargement de PyTorch, premier entraînement).
    run_config(1, ledger_kind, 1, 0, seed)
    # graine distincte par configuration : sur Fabric, des modèles identiques seraient des doublons
    return [run_config(c, ledger_kind, rounds, n_diag, seed + c) for c in (1, 2, 3)]


SIZES = (1_000, 10_000, 100_000, 1_000_000, 10_000_000)   # nombre de paramètres du modèle


def volume_vs_model_size(ledger_kind: str = "local", sizes=SIZES, seed: int = 7) -> list[dict]:
    """Volume écrit par round quand la taille du modèle varie (§10).

    Un round synthétique (3 contributions + 1 modèle) est ancré pour des
    modèles de 1 000 à 10 millions de paramètres. Seules les empreintes
    (64 caractères) partent dans le registre : le volume doit rester constant,
    seul le temps de hachage local grandit avec le modèle.
    """
    from traceability.hashing import hash_parameters
    rows = []
    rng = np.random.default_rng(seed)
    for n in sizes:
        os.environ["FEDTRACE_STORAGE"] = tempfile.mkdtemp(prefix=f"fedtrace_size{n}_")
        ledger = CountingLedger(_make_ledger(ledger_kind))
        agent = AnchoringAgent(ledger, persist=False)
        base = {"w": rng.normal(size=n).astype(np.float32)}
        updates = {c: ({"w": base["w"] + rng.normal(0, 0.01, n).astype(np.float32)}, 100)
                   for c in ("clinic_A", "clinic_B", "clinic_C")}
        agent.on_initial_model(base)
        before_bytes, before_writes = ledger.bytes, ledger.writes
        t0 = time.perf_counter()
        hash_parameters(updates["clinic_A"][0])
        hash_ms = (time.perf_counter() - t0) * 1000
        t0 = time.perf_counter()
        agent.on_contributions(1, updates)
        agent.on_global_model(1, {"w": base["w"] * np.float32(1.001)}, "median_filter", sorted(updates), [], {"accuracy": 0.9})
        rows.append({"parametres": n, "taille_poids_octets": n * 4,
                     "octets_ecrits_par_round": ledger.bytes - before_bytes,
                     "transactions_par_round": ledger.writes - before_writes,
                     "hachage_d_une_mise_a_jour_ms": round(hash_ms, 2),
                     "ancrage_du_round_ms": round((time.perf_counter() - t0) * 1000, 1)})
    return rows


def sizes_markdown(rows: list[dict]) -> str:
    lines = ["| Paramètres du modèle | Poids (hors chaîne) | Octets écrits par round | Transactions | "
             "Hachage d'une mise à jour (ms) | Ancrage du round (ms) |",
             "| --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        lines.append(f"| {r['parametres']:,} | {r['taille_poids_octets'] / 1e6:.3g} Mo | "
                     f"{r['octets_ecrits_par_round']} | {r['transactions_par_round']} | "
                     f"{r['hachage_d_une_mise_a_jour_ms']} | {r['ancrage_du_round_ms']} |".replace(",", " "))
    return "\n".join(lines)


def to_markdown(rows: list[dict]) -> str:
    lines = ["| Mesure | " + " | ".join(r["configuration"] for r in rows) + " |",
             "| --- |" + " --- |" * len(rows)]
    fields = [("Registre", "registre"), ("Accuracy finale", "accuracy_finale"),
              ("Durée par round (s)", "duree_par_round_s"),
              ("Surcoût d'ancrage par round (ms)", "surcout_ancrage_par_round_ms"),
              ("Transactions par round", "transactions_par_round"),
              ("Octets écrits par round", "octets_ecrits_par_round"),
              ("Taille du registre en fin de test (octets)", "taille_registre_octets"),
              ("Porte de certification (ms / diagnostic)", "porte_certification_ms"),
              ("Reconstitution de la provenance (ms)", "provenance_ms"),
              ("Explications falsifiées détectées", "detection_explications_falsifiees"),
              ("Modèles modifiés refusés", "detection_modeles_modifies"),
              ("Faux refus de la certification", "taux_faux_refus")]
    for label, key in fields:
        lines.append(f"| {label} | " + " | ".join(str(r.get(key, "—") if r.get(key) is not None else "—")
                                                   for r in rows) + " |")
    lines.append("| Part de l'ancrage dans la durée d'un round | " + " | ".join(
        f"{r['surcout_ancrage_par_round_ms'] / (r['duree_par_round_s'] * 1000) * 100:.1f} %" for r in rows) + " |")
    return "\n".join(lines)


def save(rows: list[dict], out_dir: str | Path, suffix: str = "", size_rows=None) -> list[Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    csv_path, md_path = out / f"mesures{suffix}.csv", out / f"mesures{suffix}.md"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    text = "# Mesures des 3 configurations\n\n" + to_markdown(rows) + "\n"
    if size_rows:
        text += ("\n## Volume écrit selon la taille du modèle\n\n" + sizes_markdown(size_rows) + "\n")
    md_path.write_text(text, encoding="utf-8")
    return [csv_path, md_path]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare les 3 configurations de FedTrace.")
    ap.add_argument("--ledger", choices=["local", "real"], default="local")
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--diagnoses", type=int, default=20)
    ap.add_argument("--save", default=None)
    args = ap.parse_args(argv)
    rows = run_all(args.ledger, args.rounds, args.diagnoses)
    size_rows = volume_vs_model_size(args.ledger)
    print(to_markdown(rows))
    print(sizes_markdown(size_rows))
    if args.save:
        for p in save(rows, args.save, "" if args.ledger == "local" else "_fabric", size_rows):
            print(f"-> {p}")


if __name__ == "__main__":
    main()
