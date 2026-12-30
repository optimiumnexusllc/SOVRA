import os
import time

# Fuseau des tests fixé en UTC : le code juge les échéances en UTC ; sur un poste réglé sur un autre fuseau, entre
# 23 h et minuit, date.today() (heure locale) et la date UTC divergent d'un jour.
os.environ["TZ"] = "UTC"
time.tzset()

# Les tests tournent en mode démonstration : aucun service externe requis.
os.environ.setdefault("SOVRA_DEMO", "1")
# Cache des réponses (sobriété) coupé par défaut : chaque test observe un vrai appel au modèle ;
# tests/test_sobriete.py le réactive explicitement.
os.environ.setdefault("SOBRIETE_CACHE", '{"actif": false}')
