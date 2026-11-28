# Mesures des 3 configurations

| Mesure | 1. fédération seule | 2. + ancrage des modèles | 3. + contributions et certification |
| --- | --- | --- | --- |
| Registre | aucun | local | local |
| Accuracy finale | 0.8933 | 0.8733 | 0.8883 |
| Durée par round (s) | 0.255 | 0.271 | 0.346 |
| Surcoût d'ancrage par round (ms) | 0.0 | 20.5 | 78.4 |
| Transactions par round | 0 | 1.2 | 4.2 |
| Octets écrits par round | 0 | 791 | 2076 |
| Taille du registre en fin de test (octets) | 0 | 3954 | 17418 |
| Porte de certification (ms / diagnostic) | — | — | 15.7 |
| Reconstitution de la provenance (ms) | — | — | 0.7 |
| Explications falsifiées détectées | — | — | 20/20 |
| Modèles modifiés refusés | — | — | 20/20 |
| Faux refus de la certification | — | — | 0/20 |
| Part de l'ancrage dans la durée d'un round | 0.0 % | 7.6 % | 22.7 % |

## Volume écrit selon la taille du modèle

| Paramètres du modèle | Poids (hors chaîne) | Octets écrits par round | Transactions | Hachage d'une mise à jour (ms) | Ancrage du round (ms) |
| --- | --- | --- | --- | --- | --- |
| 1 000 | 0.004 Mo | 1473 | 4 | 0.05 | 96.7 |
| 10 000 | 0.04 Mo | 1473 | 4 | 0.1 | 100.8 |
| 100 000 | 0.4 Mo | 1473 | 4 | 0.58 | 79.2 |
| 1 000 000 | 4 Mo | 1473 | 4 | 5.53 | 148.1 |
| 10 000 000 | 40 Mo | 1473 | 4 | 55.48 | 333.7 |
