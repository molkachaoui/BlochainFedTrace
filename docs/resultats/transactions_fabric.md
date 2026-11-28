# Transactions réelles sur Hyperledger Fabric

Démo du 2026-11-28 22:30 : 3 rounds, stratégie median_filter, clinique malveillante clinic_C. Canal `fedtrace`, chaincode `fedtrace`, endossement MAJORITY.

| Type | Round | Clinique | Clé | Statut | Transaction Fabric |
| --- | --- | --- | --- | --- | --- |
| model | 0 |  | `97ae957283d9452c…` | anchored | `751cea37e49cb16bb609a2f4d839f840e3fef4288f057900e2672f6e5862917c` |
| contribution | 1 | clinic_A | `dbb343c853e2abaa…` | anchored | `a096d0aff1012c231d7f546577135fae4e36f416477db45cc6867a43a0f3b432` |
| contribution | 1 | clinic_B | `f4692a324ff3dba2…` | anchored | `976c7dbc0ea4ea1a294ef3caa4d136f7099de0bcf3f4394849f4489b7389d854` |
| contribution | 1 | clinic_C | `3f595aaa08c34df9…` | duplicate | `—` |
| model | 1 |  | `f2bb602fa8262168…` | anchored | `157191adcf5c5557d362df283cac09c49ab01653cfe61350d1867d7dc189790f` |
| contribution | 2 | clinic_A | `611e2e1606059a43…` | anchored | `4b372b713588e6e9f716e6ad1453b1a327ca74bf0e7283f434a0c8e8cf2d4aaa` |
| contribution | 2 | clinic_B | `07b0d1f2a8ad1054…` | anchored | `548216c843087e20ceed6dbd3d5be13f020fba2e696f12db37871a4d0a5f17cf` |
| contribution | 2 | clinic_C | `a72b460b8ab488a6…` | duplicate | `—` |
| model | 2 |  | `a0389e8acb046b3e…` | anchored | `d87b2ef611ffa9fe8dcf186a14bd8ed470c8d913c56dd1d42e803000699c28d8` |
| contribution | 3 | clinic_A | `ef4ea797b90b9833…` | anchored | `08da1763ac08064ffebafc9f8deeddd11b338175f16c3690c0f12d0d947b639b` |
| contribution | 3 | clinic_B | `88885b33fd1a6e7a…` | anchored | `2d54dbae4f561cd9f6662b84d202aa4e67505e7611eb74631f626b9cf0939fb1` |
| contribution | 3 | clinic_C | `25a2b72a85e9dc04…` | duplicate | `—` |
| model | 3 |  | `d64e41f51b4c3cb3…` | anchored | `3d3d00562fe117b58a44d17b08d46aae0c8c9ea3c36d163896f8d97c358ffe96` |
| diagnosis | | clinic_B | `D-A975484AA0` | anchored | `392464d3d6fea045af3b67986918492bd0cf50d0a6263dfbf56676ca9cf6f998` |

## Vérifications

- Diagnostic certifié ancré par clinic_B (Org2MSP) : 392464d3d6fea045af3b67986918492bd0cf50d0a6263dfbf56676ca9cf6f998
- Audit de l'explication : intact
- Modèle falsifié (1 poids) : refusé par la porte de certification
- Diagnostic sur un modèle inconnu, écrit directement : refusé par le chaincode ({"error":"10 ABORTED: failed to endorse transaction, see attached details for more info chaincode response 500, INVALID: modèle non certifié 0000000000000000000000000000000000000000000000000000000000000000"})
- Provenance relue dans Fabric : 4 modèles, 3 cliniques, 2068.76 ms
