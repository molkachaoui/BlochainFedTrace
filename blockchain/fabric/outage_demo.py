"""Scénario 5 sur le VRAI réseau : on arrête l'orderer Fabric pendant un round.

Prérequis : réseau démarré (fedtrace_network.sh up), passerelle lancée.
    python -m blockchain.fabric.outage_demo --rounds 4 --save docs/resultats

Déroulé :
  1. fédération en processus distincts (1 serveur + 3 cliniques), ancrée dans Fabric ;
  2. dès que le round 1 est ancré : `docker stop orderer.example.com` (plus aucune
     transaction ne peut être validée) ;
  3. les ancrages du round suivant échouent -> file de reprise (statut « en attente ») ;
  4. `docker start orderer.example.com` : au round suivant, l'agent rejoue la file
     dans l'ordre ; ce qui reste est rejoué à la fin ;
  5. vérification dans Fabric : modèle final certifié, provenance complète, aucun doublon.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ORDERER = "orderer.example.com"


def _journal(storage: Path) -> list[dict]:
    path = storage / "anchoring_log.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _wait(cond, timeout: float, what: str):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return
        time.sleep(1)
    raise TimeoutError(what)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--save", default=None)
    args = ap.parse_args(argv)

    storage = Path(tempfile.mkdtemp(prefix="fedtrace_panne_"))
    env = {**os.environ, "FEDTRACE_STORAGE": str(storage), "FEDTRACE_LEDGER": "real",
           "PYTHONIOENCODING": "utf-8"}
    log = []

    def note(text):
        line = f"{time.strftime('%H:%M:%S')}  {text}"
        print(line, flush=True)
        log.append(line)

    run = subprocess.Popen([sys.executable, "-m", "federated_learning.distributed", "demo",
                            "--rounds", str(args.rounds)], env=env)
    note(f"Fédération lancée : {args.rounds} rounds, 4 processus, registre Fabric")
    _wait(lambda: any(e["kind"] == "model" and e["round_id"] == 1 and e["status"] == "anchored"
                      for e in _journal(storage)), 600, "round 1 non ancré")
    subprocess.run(["docker", "stop", ORDERER], check=True, capture_output=True)
    note(f"PANNE : `docker stop {ORDERER}` après l'ancrage du round 1")
    _wait(lambda: any(e["status"] == "pending" for e in _journal(storage)), 600, "aucun ancrage en attente")
    pending = [e for e in _journal(storage) if e["status"] == "pending"]
    note(f"{len(pending)} ancrage(s) en attente dans la file : "
         + ", ".join(f"{e['kind']} r{e['round_id']}" for e in pending))
    time.sleep(5)
    subprocess.run(["docker", "start", ORDERER], check=True, capture_output=True)
    note(f"RÉTABLISSEMENT : `docker start {ORDERER}`")
    run.wait(timeout=1200)

    os.environ.update(FEDTRACE_STORAGE=str(storage), FEDTRACE_LEDGER="real")
    from blockchain.factory import get_ledger
    from traceability.retry_queue import RetryQueue

    ledger = get_ledger()
    _wait(lambda: ledger.health(), 120, "passerelle injoignable")
    for _ in range(10):                         # le registre peut mettre quelques secondes à repartir
        if not len(RetryQueue()):
            break
        n = RetryQueue().replay(ledger)
        note(f"Rejeu final de la file : {n} ancrage(s)")
        time.sleep(3)
    summary = json.loads((storage / "distributed_summary.json").read_text(encoding="utf-8"))
    final = summary["final_model_hash"]
    chain = ledger.get_model_provenance(final)
    checks = {
        "file de reprise vide": len(RetryQueue()) == 0,
        "modèle final certifié dans Fabric": ledger.verify_model(final),
        f"provenance complète ({args.rounds + 1} modèles)": len(chain) == args.rounds + 1,
        "contributions de chaque round présentes": all(
            ledger.get_history(h) for m in chain[:-1] for h in m.accepted + m.rejected),
    }
    for k, v in checks.items():
        note(f"Vérification : {k} = {v}")
    if args.save:
        out = Path(args.save) / "panne_fabric.md"
        out.write_text("# Scénario 5 sur Hyperledger Fabric : arrêt réel de l'orderer\n\n"
                       "```\n" + "\n".join(log) + "\n```\n\n"
                       + "| Vérification | Résultat |\n| --- | --- |\n"
                       + "\n".join(f"| {k} | {'oui' if v else 'NON'} |" for k, v in checks.items())
                       + "\n", encoding="utf-8")
        print(f"-> {out}")
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
