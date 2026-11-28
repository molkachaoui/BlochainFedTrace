# Ordre d'intégration

| Étape | Contenu | Test | État |
|---|---|---|---|
| 1 | Contrats `common/` figés | `pytest` vert | fait |
| 2 | Développement indépendant des 3 modules | tests de chaque module | fait |
| 3 | Une contribution réelle M1 → M3 → M2 | `traceability/tests`, `tests/integration/test_scenarios.py` | fait |
| 4 | Ancrage des modèles globaux | provenance jusqu'au round 0 | fait |
| 5 | Porte de certification active | `test_scenario_3_modele_non_certifie` | fait |
| 6 | Diagnostic + explication ancrés | `test_scenario_2_explication_falsifiee` | fait |
| 7 | Audit complet et les 5 scénarios | `tests/integration/test_scenarios.py`, dashboard | fait |

## Les 5 scénarios obligatoires (§10)

| Scénario | Test automatisé | Dans le dashboard |
|---|---|---|
| 1. Nominal | `test_scenario_1_nominal` | Lancer une fédération, puis Diagnostic et audit |
| 2. Explication falsifiée | `test_scenario_2_explication_falsifiee` | Auditer, puis « Falsifier l'explication » |
| 3. Modèle non certifié | `test_scenario_3_modele_non_certifie` | Diagnostic avec « Modèle falsifié » ou « Modèle extérieur » |
| 4. Clinique malveillante | `test_scenario_4_clinique_malveillante` | Clinique C malveillante : Filtrage par la médiane (rejet ancré) contre FedAvg (intégrée, visible par ses distances) |
| 5. Registre indisponible | `test_scenario_5_registre_indisponible` ; sur Fabric réel : `python -m blockchain.fabric.outage_demo` (orderer arrêté, `docs/resultats/panne_fabric.md`) | « Arrêter le registre » pendant un round, puis « Redémarrer et rejouer la file » |

## Processus distincts (§12)

`python -m federated_learning.distributed demo` lance 1 serveur Flower et 3 cliniques dans 4 processus du système ; chaque clinique ne charge que sa partition. Test : `tests/integration/test_distributed.py`.

## Mesures (§13)

`python -m traceability.measures --save docs/resultats` produit
`docs/resultats/mesures.md` (registre local) ; avec `--ledger real`,
`mesures_fabric.md` sur Hyperledger Fabric.
