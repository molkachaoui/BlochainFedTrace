"""Tests des expériences (petits runs, nécessitent PyTorch)."""
import csv

import pytest

pytest.importorskip("torch")

from federated_learning import experiments as ex  # noqa: E402


def test_run_scenarios_une_ligne_par_round():
    scen = [("normal", "iid", None), ("bruit", "iid", "noise")]
    rows = ex.run_scenarios(n_rounds=2, strategies=("fedavg", "krum"), scenarios=scen)
    assert len(rows) == 2 * 2 * 3  # scénarios x stratégies x rounds (0, 1, 2)
    last = {(r["scenario"], r["strategy"]): r for r in ex.last_rounds(rows)}
    assert last[("bruit", "krum")]["rejected"] == "clinic_C"
    assert last[("bruit", "krum")]["accuracy"] > last[("bruit", "fedavg")]["accuracy"]


def test_save_results(tmp_path):
    pytest.importorskip("matplotlib")
    rows = ex.run_scenarios(n_rounds=1, strategies=("median",), scenarios=[("normal", "iid", None)])
    files = ex.save_results(rows, tmp_path)
    assert all(f.exists() and f.stat().st_size > 0 for f in files)
    with files[1].open(encoding="utf-8") as f:
        resume = list(csv.DictReader(f))
    assert len(resume) == 1 and resume[0]["round"] == "1"
