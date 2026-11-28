"""Démo de bout en bout : fédération réelle ancrée dans Hyperledger Fabric.

Prérequis : réseau démarré (fedtrace_network.sh up) et passerelle lancée.
    python -m blockchain.fabric.demo_fabric --rounds 3

Ce hook de démonstration ancre directement chaque contribution et chaque
modèle global. Ce n'est PAS l'agent d'ancrage du Membre 3 (file d'attente,
reprise sur panne…), seulement une preuve que la chaîne complète fonctionne.
"""
from __future__ import annotations

import argparse

from blockchain.blockchain_service import BlockchainService
from common.ledger_interface import DuplicateRecord
from common.schemas import ContributionRecord, GlobalModelRecord
from federated_learning.federated_server import build_clients, run_federation
from federated_learning.model import create_model, get_params
from traceability.hashing import hash_parameters


class FabricDemoHook:
    """Ancre les empreintes (jamais les poids) à chaque round."""

    def __init__(self, ledger: BlockchainService, initial_hash: str):
        self.ledger = ledger
        self.parent = initial_hash
        self.update_hash: dict[str, str] = {}

    def on_contributions(self, round_id, updates):
        self.update_hash = {}
        for clinic_id, (params, n) in updates.items():
            h = hash_parameters(params)
            self.update_hash[clinic_id] = h
            self.ledger.register_contribution(ContributionRecord(
                round_id=round_id, clinic_id=clinic_id, update_hash=h, num_samples=n))

    def on_global_model(self, round_id, params, strategy, accepted, rejected, metrics):
        h = hash_parameters(params)
        self.ledger.register_global_model(GlobalModelRecord(
            round_id=round_id, model_hash=h, parent_model_hash=self.parent, strategy=strategy,
            accepted=[self.update_hash[c] for c in accepted],
            rejected=[self.update_hash[c] for c in rejected], metrics=metrics))
        self.parent = h


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--strategy", default="median")
    ap.add_argument("--malicious", default="clinic_C")
    args = ap.parse_args(argv)

    ledger = BlockchainService()
    if not ledger.health():
        raise SystemExit("Passerelle Fabric injoignable (voir blockchain/fabric/README.md).")

    init = get_params(create_model(0))  # même modèle initial que run_federation(seed=0)
    init_hash = hash_parameters(init)
    try:
        ledger.register_global_model(GlobalModelRecord(
            round_id=0, model_hash=init_hash, parent_model_hash=None, strategy="init",
            accepted=[], rejected=[], metrics={}))
    except DuplicateRecord:
        pass  # déjà ancré lors d'une démo précédente

    clients = build_clients("iid", {args.malicious: "noise"} if args.malicious else None, local_epochs=2)
    hook = FabricDemoHook(ledger, init_hash)
    history = run_federation(clients, args.rounds, args.strategy, hook=hook, save=False)

    print(f"Modèle final ancré : {hook.parent[:16]}…  accuracy={history[-1]['accuracy']:.3f}")
    print("Audit de provenance (lu dans Fabric) :")
    for m in ledger.get_model_provenance(hook.parent):
        dist = m.metrics.get("distances", {})
        suspect = max(dist, key=dist.get) if dist else "-"
        print(f"  round {m.round_id}  {m.strategy:<7} acc={m.metrics.get('accuracy', '-')}"
              f"  distances={dist}  clinique la plus éloignée : {suspect}")
    print(f"Vérification : modèle final certifié = {ledger.verify_model(hook.parent)}")


if __name__ == "__main__":
    main()
