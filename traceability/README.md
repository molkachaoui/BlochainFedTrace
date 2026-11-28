# Module 3 – Traçabilité, certification et intégration

Relie la fédération (module 1) au registre (module 2) et permet de vérifier
la provenance. Ne dépend que de `common.ledger_interface.LedgerService` :
il fonctionne à l'identique sur le registre local et sur Fabric.

| Fichier | Rôle |
|---|---|
| `hashing.py` | Empreinte canonique SHA-256 figée (D2) ; `hash_contribution`, `hash_global_model`, `hash_explanation` |
| `pseudonymization.py` | Pseudonymes `CASE-XXXXXXXXXXXX` par HMAC-SHA256 ; clé et table de correspondance dans `storage/secrets/` |
| `retry_queue.py` | File de reprise persistante (JSONL), rejouée dans l'ordre, sans doublon |
| `anchoring_agent.py` | Agent d'ancrage : contributions avant agrégation, modèle après, journal des `tx_id`, mise en file si registre indisponible, modèle non publié si une contribution manque |
| `certification.py` | Porte de certification, diagnostic certifié (prédiction + explication par occlusion), audit de l'explication |
| `provenance.py` | Arbre diagnostic → modèle → rounds → contributions → cliniques, relu dans le registre |
| `measures.py` | Mesures des 3 configurations (§13) |

## Lancer et tester

```powershell
pytest traceability tests                                  # unitaires + 5 scénarios + API
python -m traceability.measures --save docs/resultats      # mesures, registre local
$env:FEDTRACE_LEDGER = "real"; python -m traceability.measures --ledger real --save docs/resultats
uvicorn backend.api:app --reload                           # API, documentation sur /docs
python -m dashboard                                        # interface d'audit, http://localhost:8050
```

## Statuts affichés

| Statut | Sens |
|---|---|
| ancré | écrit dans le registre, `tx_id` connu |
| en attente | registre indisponible : dans la file de reprise |
| bloqué | modèle non publié car une contribution de son round a été refusée |
| certifié / non certifié | résultat de la porte avant diagnostic |
| intègre / falsifiée | audit de l'explication stockée hors chaîne |
| non vérifiable | registre indisponible : rien n'est présenté comme vérifié |
