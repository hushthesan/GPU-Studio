# État de préparation — aucun lancement

Le dépôt officiel SaladTechnologies/comfyui-api est cloné sous comfyui-api. Le Dockerfile utilise une image officielle existante dont le manifeste public a répondu HTTP 200 (22 couches, 4 095 570 934 octets compressés). Aucun modèle n'est inclus : sélection, licence et intégrité restent à valider. Le Dockerfile n'a pas été construit ni testé.

WSL et Docker ne sont pas installés. La tentative non élevée d'installation WSL a échoué. Dans PowerShell administrateur, installer WSL selon https://learn.microsoft.com/windows/wsl/install puis redémarrer si demandé. Installer Docker Desktop selon https://docs.docker.com/desktop/setup/install/windows-install/ ; vérifier les conditions de licence commerciale. Ne pas fournir de mot de passe dans la conversation.

La publication GHCR, la passerelle authentifiée, la copie automatique des résultats et le coupe-circuit distant ne sont pas encore configurés. Ne pas exposer ComfyUI sur Internet sans authentification et protection réseau. Une minuterie dans le conteneur seule ne garantit pas l'arrêt du groupe : Salad peut redémarrer une instance. Aucun plafond strict de 1 $ n'est établi ; ne pas lancer de GPU avant sa validation et l'autorisation explicite de l'utilisateur.
