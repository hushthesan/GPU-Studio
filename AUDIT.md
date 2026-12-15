# GPU-Studio — audit préalable, 15 décembre 2026

## Périmètre et résultats
Audit et vérifications gratuites uniquement. Aucun GPU démarré, aucun achat, aucune clé enregistrée, aucune image publiée. Dossier local créé sur le Bureau. Accès HTTPS à GHCR et obtention d'un jeton anonyme vérifiés. Docker CLI absent ; aucun build ni test de conteneur réel. Le PC possède Intel UHD Graphics 620 ; aucun GPU NVIDIA détecté par les contrôles effectués.

## Architecture envisagée
ComfyUI et extensions dans une image OCI privée sur GHCR, versions et licences figées. Les modèles peuvent être intégrés si licences et limites le permettent. Workflows, préférences et résultats conservés localement ; copie et vérification de leur intégrité avant arrêt. L'instance distante et son disque ne sont pas un stockage durable garanti. La solution Salad ComfyUI API permet de soumettre des workflows et récupérer les résultats : https://github.com/SaladTechnologies/comfyui-api . Son interface API ne garantit pas, à elle seule, l'accès à l'éditeur graphique natif ; connectivité et sécurité restent à valider.

## Limites et coûts
GHCR : 10 Go maximum par couche et 10 minutes par upload ; stockage et bande passante du Container Registry actuellement gratuits, politique susceptible de changer : https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry et https://docs.github.com/en/billing/concepts/product-billing/github-packages . Pour un modèle de plus de 10 Go, fractionner en fichiers et couches puis reconstituer au démarrage sans créer de couche finale trop grande ; vérifier place et licences. Des couches plus petites limitent les risques de dépassement du délai. La limite exacte applicable à la taille totale de l'image Salad, l'espace disque décompressé, la disponibilité et les transferts sont à confirmer avant de conclure sur 5, 15 et 30 Go.

Salad : prix consultés pour une instance à priorité Lowest : RTX 3090 0,09 $/h, 4090 0,16 $/h, 5090 0,25 $/h. Prix et disponibilité variables. Facturation à la seconde en état running ; le fournisseur indique que allocation, téléchargement d'image et démarrage de conteneur ne sont pas facturés : https://salad.com/pricing/ . Vérifier le statut exact et tous les frais applicables au compte ; une initialisation en état running est facturable. Aucun prix n'est garanti dans le temps.

## Conditions préalables au test payant
1. Vérifier accès GitHub/Salad, configuration du compte, dépôt éventuel, recharge automatique désactivée et absence de service payant annexe ; ne pas recharger sans autorisation.
2. Établir un plafond effectif fournisseur de 1 $ ou une autre protection indépendante réellement fiable, couvrant toutes les instances et les retards de facturation. Un minuteur sur ce PC seul n'est pas une garantie en cas de veille, perte réseau ou panne. En l'absence de protection vérifiée, ne pas lancer.
3. Définir modèles et licences ; vérifier limites réelles Salad et taille compressée, taille décompressée et VRAM pour 5, 15 et 30 Go. Ne pas créer un modèle de plus de 10 Go dans une couche unique.
4. Choisir un moteur OCI compatible ou Docker, et réserver suffisamment d'espace disque local pour couches, extraction et reconstructions. Éviter les services de build payants et vérifier les quotas CI.
5. Préparer saisie locale masquée, fichier .env hors Git et du contexte Docker, permissions Windows restrictives, jetons à privilèges minimaux et absence de secrets dans les logs ou images.
6. Tester d'abord stockage local, reprise et récupération ; après validation explicite du lancement payant, mesurer allocation, téléchargement, démarrage, génération et redémarrage pour les trois tailles et arrêter toutes les instances. Vérifier ensuite le statut et la facturation. Aucun temps de GPU n'a été mesuré lors de cet audit.
