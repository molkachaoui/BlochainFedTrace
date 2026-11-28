"""Démo de bout en bout sur Hyperledger Fabric, avec journal des transactions.

Prérequis : réseau démarré (fedtrace_network.sh up) et passerelle lancée.
    python -m blockchain.fabric.demo_fabric --rounds 3 --save docs/resultats

Chaîne complète : 3 cliniques -> serveur fédéré -> AnchoringAgent (Membre 3)
-> BlockchainService -> passerelle -> chaincode fedtrace. Puis un diagnostic
certifié, un modèle falsifié refusé, un accès interdit refusé par le
chaincode et la provenance relue dans Fabric. Avec --save, toutes les
transactions (tx_id réels) sont écrites dans transactions_fabric.md (§5.4).
"""
from __future__ import annotations

import argparse
import os
import tempfile
import time
from pathlib import Path

from blockchain.blockchain_service import BlockchainService
from common import paths
from federated_learning.federated_server import build_clients, privacy_parameters, run_federation
from traceability.anchoring_agent import AnchoringAgent
from traceability.certification import UncertifiedModel, audit_explanation, diagnose
from traceability.hashing import load_npz
from traceability.provenance import provenance_tree


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--strategy", default="median")
    ap.add_argument("--malicious", default="clinic_C")
    ap.add_argument("--save", default=None, help="dossier où écrire transactions_fabric.md")
    args = ap.parse_args(argv)

    ledger = BlockchainService()
    if not ledger.health():
        raise SystemExit("Passerelle Fabric injoignable (voir blockchain/fabric/README.md).")
    os.environ.setdefault("FEDTRACE_STORAGE", tempfile.mkdtemp(prefix="fedtrace_fabric_"))
    seed = int(time.time()) % 10_000          # nouvelles empreintes à chaque démo

    clients = build_clients("iid", {args.malicious: "noise"} if args.malicious else None,
                            local_epochs=2, seed=seed)
    agent = AnchoringAgent(ledger, privacy=privacy_parameters(clients))
    history = run_federation(clients, args.rounds, args.strategy, hook=agent, seed=seed)
    final = load_npz(paths.global_model_path(args.rounds))
    print(f"Modèle final {agent.parent[:16]}…  statut={agent.status(agent.parent)}"
          f"  accuracy={history[-1]['accuracy']:.3f}")

    checks = []
    res = diagnose(ledger, final, clients[1].data.X_test[0], f"fabric-demo-{seed}", "clinic_B")
    checks.append(("Diagnostic certifié ancré par clinic_B (Org2MSP)", res.tx_id))
    checks.append(("Audit de l'explication", audit_explanation(ledger, res.diagnosis_id)["status"]))
    forged = {k: v.copy() for k, v in final.items()}
    forged["fc3.bias"][0] += 1e-3
    try:
        diagnose(ledger, forged, clients[0].data.X_test[0], f"fabric-forged-{seed}", "clinic_A")
        checks.append(("Modèle falsifié", "ACCEPTÉ (anomalie)"))
    except UncertifiedModel:
        checks.append(("Modèle falsifié (1 poids)", "refusé par la porte de certification"))
    try:   # diagnostic citant un modèle jamais ancré : le chaincode lui-même refuse
        ledger._request("POST", "/diagnosis", {
            "diagnosis_id": f"D-INTRUS-{seed}", "model_hash": "0" * 64, "explanation_hash": "0" * 64,
            "clinic_id": "clinic_A", "case_pseudonym": "CASE-X", "probability": 0.5})
        checks.append(("Diagnostic sur un modèle inconnu, écrit directement", "ACCEPTÉ (anomalie)"))
    except ValueError as err:
        checks.append(("Diagnostic sur un modèle inconnu, écrit directement", f"refusé par le chaincode ({err})"))
    tree = provenance_tree(ledger, res.diagnosis_id)
    checks.append(("Provenance relue dans Fabric", f"{tree['rounds']} modèles, "
                   f"{len(tree['clinics'])} cliniques, {tree['elapsed_ms']} ms"))
    for label, value in checks:
        print(f"  {label} : {value}")

    if args.save:
        out = Path(args.save) / "transactions_fabric.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        rows = [f"| {e['kind']} | {e.get('round_id', '')} | {e.get('clinic_id', '')} | `{e['key'][:16]}…` "
                f"| {e['status']} | `{e.get('tx_id') or '—'}` |" for e in agent.journal]
        rows.append(f"| diagnosis | | clinic_B | `{res.diagnosis_id}` | anchored | `{res.tx_id}` |")
        out.write_text(
            "# Transactions réelles sur Hyperledger Fabric\n\n"
            f"Démo du {time.strftime('%Y-%m-%d %H:%M')} : {args.rounds} rounds, stratégie "
            f"{args.strategy}, clinique malveillante {args.malicious}. Canal `fedtrace`, "
            "chaincode `fedtrace`, endossement MAJORITY.\n\n"
            "| Type | Round | Clinique | Clé | Statut | Transaction Fabric |\n| --- | --- | --- | --- | --- | --- |\n"
            + "\n".join(rows) + "\n\n## Vérifications\n\n"
            + "\n".join(f"- {label} : {value}" for label, value in checks) + "\n",
            encoding="utf-8")
        print(f"-> {out}")


if __name__ == "__main__":
    main()
