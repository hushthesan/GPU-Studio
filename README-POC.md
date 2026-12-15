# GPU-Studio — prototype non déployé

État : démonstration préparatoire, non autorisée au lancement. Aucun plafond absolu de 1 $ n'est garanti. Ne pas déclencher de test GPU avant autorisation explicite et vérification de la configuration de facturation.

- Dockerfile épingle l'image Salad par digest. manifest.yml désigne le modèle DreamShaper 5 fp16, à télécharger au démarrage ; vérifier sa licence et son intégrité. Non construit et non exécuté.
- .github/workflows/build.yml est un workflow manuel Actions vers GHCR ; nécessite un dépôt, ses autorisations packages:write et une vérification des quotas avant tout déclenchement. 14 Go sur runner : les gros builds décompressés peuvent échouer. Décomposer en couches n'accroît pas l'espace du runner ; un build en streaming nécessite des tests séparés.
- watchdog/worker.js : alarme Durable Object à 13 minutes après armement, stop du groupe, réessai toutes les 20 s jusqu'à confirmation stricte d'état. Aucun appel start. Ne suffit pas comme contrôle financier absolu. Au-delà de 13 minutes effectives ou avec une panne fournisseur l'arrêt peut être tardif ; l'alarme doit être enregistrée AVANT tout démarrage. Secrets et identifiants du groupe à configurer sur Cloudflare ; pas de déploiement ici.
- scripts/local_watchdog.py : temporisateur local autonome qui appelle directement STOP Salad. Il ne garantit rien si le PC dort ou perd sa connexion. À démarrer avant tout GPU, avec --org, --project et --group ; pas de fonction start automatique.
- scripts/secrets.py : saisie locale masquée, fichier .env protégé par ACL Windows et exclus de Git/Docker. Ne pas communiquer les secrets dans le chat. Droits d'administration machine supérieurs possibles ; sauvegarder le fichier avec prudence. Cette interface n'a pas été testée avec des secrets réels.
- La récupération d'images et l'interface native protégée ne sont pas implémentées. Les valeurs de groupes, permissions Cloudflare/GHCR, et statut de facturation n'ont pas été vérifiés. Le Worker et le client local ont été testés uniquement contre des réponses fictives ; aucun test cloud réel.

Tests locaux : tools/node.exe tests/worker.test.mjs ; python -m unittest discover -s tests -v. Node portable téléchargé depuis nodejs.org, non installé au niveau système.
