# Mesures des 3 configurations

| Mesure | 1. fédération seule | 2. + ancrage des modèles | 3. + contributions et certification |
| --- | --- | --- | --- |
| Registre | aucun | real | real |
| Accuracy finale | 0.895 | 0.885 | 0.8867 |
| Durée par round (s) | 0.296 | 5.259 | 8.747 |
| Surcoût d'ancrage par round (ms) | 0.0 | 4958.9 | 8465.7 |
| Transactions par round | 0 | 1.33 | 4.33 |
| Octets écrits par round | 0 | 827 | 2112 |
| Taille du registre en fin de test (octets) | 0 | 2480 | 8095 |
| Porte de certification (ms / diagnostic) | — | — | 6337.0 |
| Reconstitution de la provenance (ms) | — | — | 2080.5 |
| Explications falsifiées détectées | — | — | 5/5 |
| Modèles modifiés refusés | — | — | 5/5 |
| Faux refus de la certification | — | — | 0/5 |
| Part de l'ancrage dans la durée d'un round | 0.0 % | 94.3 % | 96.8 % |

## Volume écrit selon la taille du modèle

| Paramètres du modèle | Poids (hors chaîne) | Octets écrits par round | Transactions | Hachage d'une mise à jour (ms) | Ancrage du round (ms) |
| --- | --- | --- | --- | --- | --- |
| 1 000 | 0.004 Mo | 1473 | 4 | 0.71 | 8403.9 |
| 10 000 | 0.04 Mo | 1473 | 4 | 0.1 | 8371.0 |
| 100 000 | 0.4 Mo | 1473 | 4 | 0.74 | 8480.7 |
| 1 000 000 | 4 Mo | 1473 | 4 | 8.77 | 8452.6 |
| 10 000 000 | 40 Mo | 1473 | 4 | 52.71 | 8680.8 |
