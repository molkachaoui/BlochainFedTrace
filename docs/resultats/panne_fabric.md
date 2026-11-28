# Scénario 5 sur Hyperledger Fabric : arrêt réel de l'orderer

```
22:45:49  Fédération lancée : 4 rounds, 4 processus, registre Fabric
22:46:11  PANNE : `docker stop orderer.example.com` après l'ancrage du round 1
22:46:13  3 ancrage(s) en attente dans la file : contribution r2, contribution r2, contribution r2
22:46:19  RÉTABLISSEMENT : `docker start orderer.example.com`
22:47:39  Vérification : file de reprise vide = True
22:47:39  Vérification : modèle final certifié dans Fabric = True
22:47:39  Vérification : provenance complète (5 modèles) = True
22:47:39  Vérification : contributions de chaque round présentes = True
```

| Vérification | Résultat |
| --- | --- |
| file de reprise vide | oui |
| modèle final certifié dans Fabric | oui |
| provenance complète (5 modèles) | oui |
| contributions de chaque round présentes | oui |
