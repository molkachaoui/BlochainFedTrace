"""Fédération en processus distincts (§12) : un serveur Flower + une clinique par processus.

Chaque clinique est un programme séparé qui ne charge QUE sa propre partition
de patients ; elle ne parle au serveur que par le réseau (gRPC Flower) et
n'envoie que ses poids. Le serveur appelle l'agent d'ancrage du module 3.

    python -m federated_learning.distributed demo --rounds 3            # tout lancer
    python -m federated_learning.distributed server --rounds 3          # ou à la main,
    python -m federated_learning.distributed client --clinic clinic_A   # dans 4 terminaux

Registre : FEDTRACE_LEDGER=local (défaut) ou real (Fabric, passerelle lancée).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

from common import paths

ADDRESS = "127.0.0.1:8090"
CLINICS = ("clinic_A", "clinic_B", "clinic_C")


def run_client(clinic_id: str, address: str = ADDRESS, attack: str | None = None,
               seed: int = 42, local_epochs: int = 2) -> None:
    """Processus d'une clinique : ses patients ne quittent jamais ce processus."""
    import flwr as fl

    from federated_learning.dataset import load_clinic_datasets
    from federated_learning.hospital_client import HospitalClient, to_flower_client

    data = load_clinic_datasets(seed=seed)[clinic_id]   # même graine : même partition, on garde la sienne
    client = HospitalClient(data, local_epochs=local_epochs, attack=attack,
                            seed=CLINICS.index(clinic_id))
    print(f"[{clinic_id}] processus {os.getpid()} : {client.num_samples} patients locaux", flush=True)
    for attempt in range(30):                            # le serveur peut démarrer après nous
        try:
            fl.client.start_client(server_address=address, client=to_flower_client(client).to_client())
            return
        except Exception as err:  # serveur pas encore prêt
            if attempt == 29:
                raise
            print(f"[{clinic_id}] serveur indisponible ({type(err).__name__}), nouvel essai…", flush=True)
            time.sleep(1)


def run_server(rounds: int = 3, strategy: str = "median_filter", address: str = ADDRESS,
               seed: int = 0) -> dict:
    """Processus serveur : agrégation Flower + agent d'ancrage sur le registre choisi."""
    import flwr as fl
    from flwr.common import ndarrays_to_parameters

    from blockchain.factory import get_ledger
    from federated_learning.federated_server import make_flower_strategy
    from federated_learning.model import create_model, get_params, params_to_list
    from traceability.anchoring_agent import AnchoringAgent
    from traceability.hashing import save_npz

    agent = AnchoringAgent(get_ledger())
    init = get_params(create_model(seed))
    save_npz(paths.global_model_path(0), init)
    agent.on_initial_model(init)
    flower = make_flower_strategy(
        strategy, hook=agent, min_fit_clients=3, min_available_clients=3,
        min_evaluate_clients=3, fraction_fit=1.0, fraction_evaluate=1.0,
        initial_parameters=ndarrays_to_parameters(params_to_list(init)))
    print(f"[serveur] processus {os.getpid()} : {rounds} rounds, stratégie {strategy}, "
          f"registre {type(agent.ledger).__name__}", flush=True)
    fl.server.start_server(server_address=address, strategy=flower,
                           config=fl.server.ServerConfig(num_rounds=rounds))
    summary = {"final_model_hash": agent.parent, "status": agent.status(agent.parent),
               "rounds": flower.history, "pending": len(agent.queue),
               "journal": agent.journal}
    out = paths.root() / "distributed_summary.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    for h in flower.history:
        print(f"[serveur] round {h['round']} accuracy={h.get('accuracy')} "
              f"retenues={h['accepted']} écartées={h['rejected']}", flush=True)
    print(f"[serveur] modèle final {agent.parent[:16]}… statut={summary['status']}", flush=True)
    return summary


def demo(rounds: int = 3, strategy: str = "median_filter", malicious: str | None = None,
         attack: str = "noise", timeout: float = 600) -> dict:
    """Lance 1 serveur + 3 cliniques dans 4 processus du système, attend la fin."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    py = [sys.executable, "-m", "federated_learning.distributed"]
    server = subprocess.Popen(py + ["server", "--rounds", str(rounds), "--strategy", strategy], env=env)
    time.sleep(3)
    clients = []
    for cid in CLINICS:
        args = py + ["client", "--clinic", cid]
        if cid == malicious:
            args += ["--attack", attack]
        clients.append(subprocess.Popen(args, env=env))
    pids = {"serveur": server.pid, **{cid: c.pid for cid, c in zip(CLINICS, clients)}}
    print(f"[demo] processus distincts : {pids}", flush=True)
    server.wait(timeout=timeout)
    for c in clients:
        c.wait(timeout=60)
    summary = json.loads((paths.root() / "distributed_summary.json").read_text(encoding="utf-8"))
    summary["pids"] = pids
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("server")
    s.add_argument("--rounds", type=int, default=3)
    s.add_argument("--strategy", default="median_filter")
    c = sub.add_parser("client")
    c.add_argument("--clinic", choices=CLINICS, required=True)
    c.add_argument("--attack", choices=["noise", "label_flip"], default=None)
    d = sub.add_parser("demo")
    d.add_argument("--rounds", type=int, default=3)
    d.add_argument("--strategy", default="median_filter")
    d.add_argument("--malicious", default=None)
    d.add_argument("--attack", default="noise")
    args = ap.parse_args(argv)
    if args.cmd == "server":
        run_server(args.rounds, args.strategy)
    elif args.cmd == "client":
        run_client(args.clinic, attack=args.attack)
    else:
        summary = demo(args.rounds, args.strategy, args.malicious, args.attack)
        print(json.dumps({k: summary[k] for k in ("pids", "final_model_hash", "status", "pending")},
                         ensure_ascii=False))


if __name__ == "__main__":
    main()
