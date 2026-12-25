"""Réplique de démonstration : plusieurs processus (uvicorn --workers) la construisent en même temps au démarrage.
Avant 3.34.1, le second échouait (« table STTM_CUSTOMER already exists ») et le démarrage s'arrêtait (vu en CI)."""
import multiprocessing as mp
import sqlite3

from app.connectors import demo_replica


def _construire(p):
    return demo_replica.build(p)


def test_constructions_simultanees_une_seule_base_complete(tmp_path):
    p = str(tmp_path / "replique.db")
    with mp.get_context("fork").Pool(6) as pool:
        assert set(pool.map(_construire, [p] * 12)) == {p}
    assert sqlite3.connect(p).execute("SELECT count(*) FROM STTM_CUSTOMER").fetchone()[0] > 0
    assert [f.name for f in tmp_path.iterdir()] == ["replique.db"]          # aucun fichier temporaire résiduel
