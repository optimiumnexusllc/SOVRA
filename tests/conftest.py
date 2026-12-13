"""Réglages communs des tests de l'outillage."""
import os

# Les tests génèrent des manifestes Kubernetes sans cluster réel : l'adresse de l'API (exigée par « sovra k8s »
# pour ne jamais ouvrir 0.0.0.0/0) n'existe pas ici. Un test dédié vérifie le refus sans cette variable.
os.environ.setdefault("SOVRA_K8S_API_FACULTATIVE", "1")
