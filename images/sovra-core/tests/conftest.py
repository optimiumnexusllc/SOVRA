import os

# Les tests tournent en mode démonstration : aucun service externe requis.
os.environ.setdefault("SOVRA_DEMO", "1")
# Cache des réponses (sobriété) coupé par défaut : chaque test observe un vrai appel au modèle ;
# tests/test_sobriete.py le réactive explicitement.
os.environ.setdefault("SOBRIETE_CACHE", '{"actif": false}')
