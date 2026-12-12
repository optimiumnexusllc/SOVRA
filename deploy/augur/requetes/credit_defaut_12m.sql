-- ═══ SOVRA · AUGUR — jeu d'apprentissage « probabilité de défaut à 12 mois » (Trino / LEDGER) ═══
-- Définition de la cible (prudentielle) : au moins une échéance en retard de 90 jours ou plus dans les
-- 12 mois qui suivent le déblocage. Seuls les prêts débloqués depuis plus de 12 mois sont retenus
-- (fenêtre d'observation complète). Toutes les variables sont mesurées À LA DATE DU DÉBLOCAGE :
-- aucune information postérieure n'entre dans le modèle (sinon : fuite, détectée et bloquée par AUGUR).
--
-- Usage : sovra augur entrainer credit --donnees sql:@/opt/sovra/requetes/credit_defaut_12m.sql
-- Seule la partie « À ADAPTER » dépend du core banking ; le reste ne doit pas être modifié.
WITH
-- ═══ À ADAPTER : correspondance avec vos tables (répliquées par LEDGER / CDC) ══════════════════════
prets AS (
  SELECT id_pret, id_client, date_deblocage, montant, duree_mois, taux_annuel, apport_pct,
         revenus_mensuels_octroi AS revenus_mensuels, charges_mensuelles_octroi AS charges_mensuelles
  FROM iceberg.banque.prets
),
clients AS (
  SELECT id_client, type_contrat AS contrat, anciennete_emploi_mois, date_entree_relation, sexe
  FROM iceberg.banque.clients
),
impayes AS (          -- une ligne par échéance impayée et son retard maximal en jours
  SELECT id_pret, date_echeance, jours_retard_max AS jours_retard FROM iceberg.banque.echeances_impayees
),
bureau AS (
  SELECT id_client, date_rapport, score FROM iceberg.banque.bureau_credit
),
incidents AS (
  SELECT id_client, date_incident FROM iceberg.banque.incidents_paiement
)
-- ═══ Fin de la partie à adapter ═════════════════════════════════════════════════════════════════════
SELECT
  p.revenus_mensuels,
  p.charges_mensuelles,
  p.montant,
  p.duree_mois / 12.0 AS duree_annees,
  p.taux_annuel,
  p.apport_pct,
  c.anciennete_emploi_mois,
  c.contrat,
  (SELECT count(*) FROM incidents i
    WHERE i.id_client = p.id_client
      AND i.date_incident BETWEEN p.date_deblocage - INTERVAL '12' MONTH AND p.date_deblocage) AS incidents_12m,
  (SELECT count(*) FROM prets p2
    WHERE p2.id_client = p.id_client AND p2.id_pret <> p.id_pret
      AND p2.date_deblocage < p.date_deblocage
      AND date_add('month', p2.duree_mois, p2.date_deblocage) > p.date_deblocage) AS nb_credits_en_cours,
  date_diff('month', c.date_entree_relation, p.date_deblocage) AS anciennete_banque_mois,
  (SELECT max_by(b.score, b.date_rapport) FROM bureau b
    WHERE b.id_client = p.id_client AND b.date_rapport <= p.date_deblocage) AS score_bureau,
  CASE WHEN EXISTS (SELECT 1 FROM impayes x
                     WHERE x.id_pret = p.id_pret AND x.jours_retard >= 90
                       AND x.date_echeance < p.date_deblocage + INTERVAL '12' MONTH)
       THEN 1 ELSE 0 END AS cible,
  p.date_deblocage AS date_observation,
  c.sexe AS groupe_sensible              -- contrôle d'équité uniquement, jamais variable du modèle
FROM prets p
JOIN clients c ON c.id_client = p.id_client
WHERE p.date_deblocage <= current_date - INTERVAL '12' MONTH
