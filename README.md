# WRN HYPER CONVERTER X1 — branche de test séparée
Ne pas fusionner dans main : cette branche est une expérience autonome.
Les MP3 sont récupérés auprès des auteurs (Incompetech et trois pistes vérifiées de Scott Buckley), et non par extraction de YouTube. Seuls les liens avec correspondance autorisée sont traités. Débit de sortie 320 kbps ; ne rehausse pas la qualité de la source.
Le workflow de test convertit cinq titres sur un runner standard et construit un manifeste de lecteur. Aucun fichier audio n'est envoyé à un service externe ; aucun secret, abonnement, artefact GitHub persistant ou déploiement.
Exécution locale : python3 hyper_converter.py --queue test_queue.json --workers 4 --out output ; python3 export_manifest.py output/report_queue.json ; cp player_test.html output/ ; python3 -m http.server 8791 --bind 127.0.0.1 --directory output.
Le lecteur de test est alors accessible sur 127.0.0.1:8791/player_test.html. Il n'est pas le lecteur WRN officiel.
Attribution : Kevin MacLeod (Incompetech), Scott Buckley, CC BY 4.0, https://creativecommons.org/licenses/by/4.0/ ; titre, artiste, source, licence et modification figurent dans les métadonnées et le manifeste.
