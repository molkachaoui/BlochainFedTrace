"""Scénarios : nominal, clinique malveillante (robuste vs non robuste).

python -m federated_learning.experiments               # affiche le résumé
python -m federated_learning.experiments --save docs/resultats
    -> rounds.csv (accuracy et F1 à chaque round), resume.csv (dernier round)
       et accuracy_par_round.png (une courbe par stratégie et par scénario).

Tout est déterministe (graines fixes) : relancer donne les mêmes chiffres.

Règle : les paramètres sont toujours manipulés en dict nommé (state_dict) et
sauvegardés en .npz selon common.paths — voir docs/decisions.md (D2, D3).
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

from federated_learning.federated_server import build_clients, run_federation

MALICIOUS = "clinic_C"

# (nom affiché, partition, attaque de clinic_C)
SCENARIOS = [
    ("normal", "iid", None),
    ("clinic_C envoie du bruit", "iid", "noise"),
    ("clinic_C fausses étiquettes (non-IID)", "non_iid", "label_flip"),
]
STRATEGIES = ("fedavg", "median", "median_filter", "krum")


def run_scenarios(n_rounds: int = 10, strategies: tuple[str, ...] = STRATEGIES,
                  scenarios: list[tuple] = SCENARIOS) -> list[dict]:
    """Une ligne par (scénario, stratégie, round) : accuracy, F1, cliniques rejetées.

    Les poids ne sont pas sauvegardés (save=False) : c'est une comparaison.
    """
    rows = []
    for scenario, mode, attack in scenarios:
        atk = {MALICIOUS: attack} if attack else None
        for strategy in strategies:
            history = run_federation(build_clients(mode, atk), n_rounds, strategy, save=False)
            for h in history:
                rows.append({"scenario": scenario, "strategy": strategy, "round": h["round"],
                             "accuracy": h["accuracy"], "f1": h["f1"],
                             "rejected": ";".join(h["rejected"])})
    return rows


def last_rounds(rows: list[dict]) -> list[dict]:
    """Ne garde que le dernier round de chaque (scénario, stratégie)."""
    last = {}
    for r in rows:
        last[(r["scenario"], r["strategy"])] = r
    return list(last.values())


def _write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def plot_accuracy(rows: list[dict], path: Path) -> None:
    """Un panneau par scénario, une courbe par stratégie (accuracy par round)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    scenarios = list(dict.fromkeys(r["scenario"] for r in rows))
    strategies = list(dict.fromkeys(r["strategy"] for r in rows))
    fig, axes = plt.subplots(1, len(scenarios), figsize=(5 * len(scenarios), 4), sharey=True)
    axes = axes if len(scenarios) > 1 else [axes]
    for ax, scenario in zip(axes, scenarios):
        for strategy in strategies:
            pts = [r for r in rows if r["scenario"] == scenario and r["strategy"] == strategy]
            ax.plot([p["round"] for p in pts], [p["accuracy"] for p in pts],
                    marker="o", markersize=3, label=strategy)
        ax.set_title(scenario, fontsize=10)
        ax.set_xlabel("round")
        ax.set_ylim(0, 1)
        ax.grid(alpha=0.3)
    axes[0].set_ylabel("accuracy (test des 3 cliniques)")
    axes[0].legend(loc="lower right")
    fig.suptitle("Accuracy du modèle global, round par round")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def save_results(rows: list[dict], out_dir: str | Path) -> list[Path]:
    """Écrit rounds.csv, resume.csv et accuracy_par_round.png dans out_dir."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = [out / "rounds.csv", out / "resume.csv", out / "accuracy_par_round.png"]
    _write_csv(files[0], rows)
    _write_csv(files[1], last_rounds(rows))
    plot_accuracy(rows, files[2])
    return files


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Compare FedAvg et les stratégies robustes.")
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--save", default=None, help="dossier où figer les résultats")
    args = ap.parse_args(argv)
    rows = run_scenarios(args.rounds)
    print(f"{'scénario':<40}{'stratégie':<10}{'accuracy':>9}{'f1':>7}  rejetées")
    for r in last_rounds(rows):
        print(f"{r['scenario']:<40}{r['strategy']:<10}{r['accuracy']:>9.3f}{r['f1']:>7.3f}"
              f"  {r['rejected']}")
    if args.save:
        for path in save_results(rows, args.save):
            print(f"-> {path}")


if __name__ == "__main__":
    main()
