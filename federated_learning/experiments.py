"""Scénarios : nominal, clinique malveillante (robuste vs non robuste).

python -m federated_learning.experiments --rounds 10

Règle : les paramètres sont toujours manipulés en dict nommé (state_dict) et
sauvegardés en .npz selon common.paths — voir docs/decisions.md (D2, D3).
"""
from __future__ import annotations

import argparse

from federated_learning.federated_server import build_clients, run_federation

MALICIOUS = "clinic_C"


def run_scenarios(n_rounds: int = 10, mode: str = "iid", attack: str = "noise",
                  strategies: tuple[str, ...] = ("fedavg", "krum", "median")) -> list[dict]:
    """Pour chaque stratégie : un run normal, puis un run avec clinic_C malveillante.

    Retourne une ligne par run avec les métriques du dernier round. Les
    poids ne sont pas sauvegardés (save=False) : c'est une comparaison.
    """
    rows = []
    for strategy in strategies:
        for scenario, atk in (("nominal", None), (f"{MALICIOUS} {attack}", {MALICIOUS: attack})):
            history = run_federation(build_clients(mode, atk), n_rounds, strategy, save=False)
            last = history[-1]
            rows.append({"strategy": strategy, "scenario": scenario,
                         "accuracy": last["accuracy"], "f1": last["f1"],
                         "rejected": last["rejected"]})
    return rows


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Compare FedAvg et les stratégies robustes.")
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--mode", choices=["iid", "non_iid"], default="iid")
    ap.add_argument("--attack", choices=["noise", "label_flip"], default="noise")
    args = ap.parse_args(argv)
    print(f"{'stratégie':<14}{'scénario':<22}{'accuracy':>9}{'f1':>7}  rejetées")
    for r in run_scenarios(args.rounds, args.mode, args.attack):
        print(f"{r['strategy']:<14}{r['scenario']:<22}{r['accuracy']:>9.3f}{r['f1']:>7.3f}"
              f"  {r['rejected']}")


if __name__ == "__main__":
    main()
