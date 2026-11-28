"""Serveur d'agrégation ; reçoit un AnchoringHook (NoOpHook par défaut).

`run_federation` exécute toute la fédération en un seul processus
(simulation : les cliniques sont des objets HospitalClient). À chaque round :
  1. chaque clinique entraîne le modèle global sur ses données ;
  2. les mises à jour sont sauvegardées en .npz, puis hook.on_contributions ;
  3. agrégation selon la stratégie choisie ;
  4. le modèle global est sauvegardé, évalué sur les jeux de test des
     cliniques (évaluation fédérée), puis hook.on_global_model.

`make_flower_strategy` fournit la même logique sous forme de stratégie
Flower, pour une exécution client/serveur réelle.

Règle : les paramètres sont toujours manipulés en dict nommé (state_dict) et
sauvegardés en .npz selon common.paths — voir docs/decisions.md (D2, D3).
"""
from __future__ import annotations

import argparse
import json

from common import paths
from common.hooks import AnchoringHook, NoOpHook
from federated_learning.aggregation import aggregate, flag_outliers, update_distances
from federated_learning.dataset import load_clinic_datasets
from federated_learning.hospital_client import HospitalClient
from federated_learning.model import NamedParams, create_model, get_params
from traceability.hashing import save_npz


def federated_evaluate(clients: list[HospitalClient], params: NamedParams) -> dict:
    """Moyenne des métriques des cliniques, pondérée par la taille de leur jeu de test."""
    results = [c.evaluate(params) for c in clients]
    total = sum(n for _, n in results)
    return {
        key: round(sum(m[key] * n for m, n in results) / total, 4)
        for key in ("loss", "accuracy", "f1")
    }


def run_federation(
    clients: list[HospitalClient],
    n_rounds: int = 10,
    strategy: str = "fedavg",
    hook: AnchoringHook | None = None,
    seed: int = 0,
    save: bool = True,
) -> list[dict]:
    """Lance `n_rounds` rounds et retourne l'historique (un dict par round).

    Le round 0 est le modèle initial (sauvegardé pour la provenance).
    """
    hook = hook or NoOpHook()
    global_params = get_params(create_model(seed))
    history = [{"round": 0, "strategy": "init", "accepted": [], "rejected": [],
                **federated_evaluate(clients, global_params)}]
    if save:
        save_npz(paths.global_model_path(0), global_params)
    if hasattr(hook, "on_initial_model"):   # optionnel (common/hooks.py, D8)
        hook.on_initial_model(global_params)

    for round_id in range(1, n_rounds + 1):
        updates = {c.clinic_id: c.fit(global_params, round_id) for c in clients}
        if save:
            for clinic_id, (params, _) in updates.items():
                save_npz(paths.update_path(round_id, clinic_id), params)
        hook.on_contributions(round_id, updates)

        result = aggregate(updates, strategy)
        global_params = result.params
        # Distance de chaque clinique à la médiane des contributions : ancrée avec
        # le modèle, elle permet à l'audit de repérer une clinique aberrante,
        # quelle que soit la stratégie (D5, D7).
        distances = update_distances(updates)
        metrics = {**federated_evaluate(clients, global_params),
                   "eval_set": "test des 3 cliniques (20 %), moyenne pondérée",
                   "distances": distances, "suspects": flag_outliers(distances)}
        if save:
            save_npz(paths.global_model_path(round_id), global_params)
            paths.metrics_path(round_id).write_text(json.dumps(metrics), encoding="utf-8")
        hook.on_global_model(round_id, global_params, strategy,
                             result.accepted, result.rejected, metrics)
        history.append({"round": round_id, "strategy": strategy,
                        "accepted": result.accepted, "rejected": result.rejected, **metrics})
    return history


def train_outside_federation(clients: list[HospitalClient], seed: int = 0,
                             epochs: int = 10) -> NamedParams:
    """Modèle entraîné HORS fédération (scénario « modèle non certifié »).

    Même architecture, entraîné de façon centralisée sur les données d'une
    seule clinique : il peut être bon, mais aucun round ne l'a produit.
    """
    from federated_learning.model import train
    model = create_model(seed)
    data = clients[0].data
    train(model, data.X_train, data.y_train, epochs=epochs, seed=seed)
    return get_params(model)


def privacy_parameters(clients: list[HospitalClient]) -> dict[str, dict]:
    """clinic_id -> paramètres de confidentialité déclarés (pour l'agent d'ancrage)."""
    return {c.clinic_id: dict(c.privacy_parameters) for c in clients}


def build_clients(mode: str = "iid", attack: dict[str, str] | None = None,
                  local_epochs: int = 5, seed: int = 42) -> list[HospitalClient]:
    """Crée les 3 cliniques à partir du jeu synthétique. `attack` : clinic_id -> attaque."""
    attack = attack or {}
    data = load_clinic_datasets(seed=seed, mode=mode)
    return [HospitalClient(d, local_epochs=local_epochs, attack=attack.get(cid), seed=i)
            for i, (cid, d) in enumerate(data.items())]


def make_flower_strategy(strategy: str = "fedavg", hook: AnchoringHook | None = None,
                         **kwargs):
    """Stratégie Flower (exécution client / serveur réelle, une clinique par processus).

    Même logique que run_federation :
      aggregate_fit      : contributions sauvegardées puis hook.on_contributions
                           AVANT l'agrégation, puis agrégation (aggregate) ;
      aggregate_evaluate : les cliniques ont évalué le nouveau modèle global sur
                           leurs patients de test ; ses métriques sont alors
                           connues et hook.on_global_model l'ancre, AVANT qu'il
                           soit distribué pour le round suivant.
    Sans évaluation (fraction_evaluate=0), le modèle est ancré dès aggregate_fit.
    """
    import flwr as fl
    from flwr.common import ndarrays_to_parameters, parameters_to_ndarrays

    from federated_learning.model import list_to_params, params_to_list

    hook = hook or NoOpHook()
    kwargs.setdefault("on_fit_config_fn", lambda r: {"round_id": r})
    deferred = kwargs.get("fraction_evaluate", 1.0) > 0

    class _Strategy(fl.server.strategy.FedAvg):
        pending: dict = {}
        history: list = []

        def _publish(self, server_round, extra_metrics):
            p = self.pending.pop(server_round)
            metrics = {**extra_metrics, "distances": p["distances"], "suspects": p["suspects"]}
            paths.metrics_path(server_round).write_text(json.dumps(metrics), encoding="utf-8")
            hook.on_global_model(server_round, p["params"], strategy,
                                 p["accepted"], p["rejected"], metrics)
            self.history.append({"round": server_round, "accepted": p["accepted"],
                                 "rejected": p["rejected"], **metrics})

        def aggregate_fit(self, server_round, results, failures):
            if not results:
                return None, {}
            updates = {}
            for proxy, fit_res in results:
                cid = fit_res.metrics.get("clinic_id", proxy.cid)
                updates[cid] = (list_to_params(parameters_to_ndarrays(fit_res.parameters)),
                                fit_res.num_examples)
            for cid, (params, _) in updates.items():
                save_npz(paths.update_path(server_round, cid), params)
            hook.on_contributions(server_round, updates)
            result = aggregate(updates, strategy)
            save_npz(paths.global_model_path(server_round), result.params)
            distances = update_distances(updates)
            self.pending[server_round] = {"params": result.params, "accepted": result.accepted,
                                          "rejected": result.rejected, "distances": distances,
                                          "suspects": flag_outliers(distances)}
            if not deferred:
                self._publish(server_round, {"eval_set": "non évalué (Flower sans évaluation)"})
            return ndarrays_to_parameters(params_to_list(result.params)), {
                "accepted": ",".join(result.accepted), "rejected": ",".join(result.rejected)}

        def aggregate_evaluate(self, server_round, results, failures):
            total = sum(r.num_examples for _, r in results) or 1
            metrics = {"loss": round(sum(r.loss * r.num_examples for _, r in results) / total, 4)}
            for key in ("accuracy", "f1"):
                metrics[key] = round(sum(r.metrics.get(key, 0.0) * r.num_examples
                                         for _, r in results) / total, 4)
            metrics["eval_set"] = "test des 3 cliniques (20 %), moyenne pondérée, évalué par chaque clinique"
            if server_round in self.pending:
                self._publish(server_round, metrics)
            return metrics["loss"], {k: v for k, v in metrics.items() if k != "eval_set"}

    return _Strategy(**kwargs)


def main(argv: list[str] | None = None) -> None:
    """python -m federated_learning.federated_server --rounds 10 --strategy krum"""
    ap = argparse.ArgumentParser(description="Simulation de la fédération (3 cliniques).")
    ap.add_argument("--rounds", type=int, default=10)
    ap.add_argument("--strategy", default="fedavg")
    ap.add_argument("--mode", choices=["iid", "non_iid"], default="iid")
    ap.add_argument("--malicious", default=None, help="clinic_id malveillante, ex. clinic_C")
    ap.add_argument("--attack", default="noise", choices=["noise", "label_flip"])
    args = ap.parse_args(argv)
    attack = {args.malicious: args.attack} if args.malicious else None
    history = run_federation(build_clients(args.mode, attack), args.rounds, args.strategy)
    for h in history:
        print(f"round {h['round']:2d}  acc={h['accuracy']:.3f}  f1={h['f1']:.3f}"
              f"  rejetées={h['rejected']}  suspectes={h.get('suspects', [])}")


if __name__ == "__main__":
    main()
