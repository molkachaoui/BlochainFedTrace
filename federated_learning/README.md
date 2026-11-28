# Module 1 – Apprentissage fédéré

Trois cliniques simulées entraînent localement un même modèle ; le serveur
agrège leurs mises à jour à chaque round. Ce module ne dépend pas de la
blockchain : il appelle seulement un `AnchoringHook` (voir `common/hooks.py`).

| Fichier | Rôle |
|---|---|
| `dataset.py` | Jeu synthétique (D6) : 10 variables, 3 classes, nettoyage, partition IID / non-IID en `clinic_A/B/C` |
| `model.py` | MLP 10 → 32 → 16 → 3, sérialisation en dict nommé (D3), entraînement, évaluation, `predict_proba` |
| `hospital_client.py` | Une clinique : entraînement local, attaques `noise` et `label_flip`, paramètres de confidentialité déclarés |
| `aggregation.py` | FedAvg pondéré, filtrage par la médiane (D9, retenue), médiane (D7), trimmed mean, Krum ; distances à la médiane et cliniques suspectes |
| `federated_server.py` | Orchestration des rounds, sauvegarde hors chaîne (`.npz`, `metrics.json`), adaptateur Flower |
| `distributed.py` | Exécution réelle en 4 processus : serveur Flower + une clinique par processus (gRPC), ancrée par l'agent |
| `experiments.py` | Scénarios normal / malveillant et comparaison des stratégies |

## Installer, lancer, tester

```powershell
.\setup.ps1 -Module federated_learning
python -m federated_learning.federated_server --rounds 10 --strategy median --malicious clinic_C
python -m federated_learning.experiments --save docs/resultats
pytest federated_learning
```

## Ce que le module transmet au module 3

- AVANT l'agrégation : `on_contributions(round_id, {clinic_id: (poids, nb_patients)})`.
- APRÈS l'agrégation : `on_global_model(round_id, poids, stratégie, retenues, écartées, métriques)`.
  Les métriques contiennent perte, accuracy, F1 macro, le jeu d'évaluation
  (`eval_set`), la distance de chaque contribution à la médiane et la liste
  des cliniques suspectes (distance > 2,5 × la distance médiane, D8).
- Une fois, avant le round 1 : `on_initial_model(poids)` si le hook la possède.
- `privacy_parameters(clients)` donne les paramètres de confidentialité déclarés
  par clinique (prototype : aucune confidentialité différentielle).

## Limites

Fédération simulée sur une machine, cohorte synthétique unique découpée
artificiellement. Le filtrage par la médiane (D9) écarte nommément la clinique aberrante : son
rejet est ancré. Seuil empirique (2,5) ; une attaque discrète sous le seuil passe.
Krum rejette toujours une clinique, même honnête.
