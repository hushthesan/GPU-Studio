# GPU Studio — état du PoC

Le groupe Salad gpu-studio-poc est créé avec une RTX 4090 High, une seule instance, autostart désactivé ; état vérifié stopped, aucune instance active. Le Worker distant est déployé : armement, présence d'alarme, arrêt du groupe déjà arrêté et confirmation ont été vérifiés sans GPU. Le plafond de 1 $ n'est pas garanti.

La passerelle conteneur exige une authentification HTTP Basic, applique un contrôle d'origine et relaie HTTP et WebSocket vers ComfyUI sur localhost. Tests réalisés uniquement sur serveurs simulés : l'image a été construite mais l'accès du navigateur à un conteneur GPU réel reste à valider. Ne pas considérer cette intégration comme auditée en production.

scripts/start_test.py refuse toute action sans --authorized-paid-test ; ensuite il vérifie la configuration, arme le Worker, lit l'alarme réellement enregistrée et lance la surveillance locale avant de demander le démarrage. Le lancement ne doit être utilisé qu'après autorisation explicite du test payant. Une panne simultanée ou un arrêt tardif peut dépasser 1 $. La protection ne contrôle pas les démarrages directs effectués en dehors de ce script.

scripts/collect_outputs.py est lancé automatiquement par start_test.py et copie les médias des historiques accessibles sur le PC, en fichiers distincts. Testé en simulation ; la récupération réelle et complète, y compris après interruption ou remplacement du nœud, n'est pas garantie.

La version active de l'image a été construite depuis le commit 370dbed et son manifeste a été accessible depuis GHCR ; les clés demeurent dans .env hors Git. Le modèle est téléchargé au démarrage et peut consommer du temps GPU facturable. Le groupe est actuellement arrêté et l'alarme n'est pas armée.
