-- ═══ SOVRA · AUGUR — jeu d'apprentissage « fraude sur opérations » (Trino / LEDGER) ═══
-- Cible : 1 si l'opération est une fraude CONFIRMÉE, soit par la conclusion d'un dossier d'enquête SOVRA
-- (qualification « fraude_confirmee »), soit par une contestation client pour fraude ; 0 sinon.
-- Les opérations des 60 derniers jours sont exclues : leur statut n'est pas encore connu (délai de
-- contestation). Toutes les variables sont calculées avec les seules opérations ANTÉRIEURES.
-- Montants : dans la devise de référence du modèle (option --devise de l'entraînement).
--
-- Le catalogue « sovra » (lecture seule) donne accès aux conclusions des dossiers de SOVRA Core.
-- Usage : sovra augur entrainer fraude --donnees sql:@/opt/sovra/requetes/fraude_confirmee.sql
WITH
-- ═══ À ADAPTER : correspondance avec vos tables (répliquées par LEDGER / CDC) ══════════════════════
operations AS (
  SELECT reference, id_compte, date_heure, montant_ref AS montant, canal, pays_contrepartie, beneficiaire
  FROM iceberg.banque.operations
  WHERE date_heure >= current_date - INTERVAL '24' MONTH
),
comptes AS (
  SELECT id_compte, date_ouverture FROM iceberg.banque.comptes
),
contestations AS (
  SELECT reference FROM iceberg.banque.contestations WHERE motif = 'fraude'
),
parametres AS (
  SELECT 'CI' AS pays_banque
),
-- ═══ Fin de la partie à adapter ═════════════════════════════════════════════════════════════════════
fraudes AS (
  SELECT reference FROM sovra.public.core_alerts WHERE qualification = 'fraude_confirmee'
  UNION
  SELECT reference FROM contestations
),
enrichies AS (
  SELECT
    o.*,
    count(*) OVER (PARTITION BY o.id_compte ORDER BY o.date_heure
                   RANGE BETWEEN INTERVAL '1' DAY PRECEDING AND CURRENT ROW) AS nb_tx_24h,
    avg(o.montant) OVER (PARTITION BY o.id_compte ORDER BY o.date_heure
                         RANGE BETWEEN INTERVAL '30' DAY PRECEDING AND INTERVAL '1' SECOND PRECEDING) AS montant_moyen_30j,
    row_number() OVER (PARTITION BY o.id_compte, o.beneficiaire ORDER BY o.date_heure) AS rang_beneficiaire
  FROM operations o
)
SELECT
  e.montant,
  hour(e.date_heure) AS heure,
  e.pays_contrepartie <> (SELECT pays_banque FROM parametres) AS pays_etranger,
  e.nb_tx_24h,
  date_diff('day', c.date_ouverture, e.date_heure) AS anciennete_compte_jours,
  e.canal,
  e.rang_beneficiaire = 1 AS nouveau_beneficiaire,
  e.montant_moyen_30j,
  CASE WHEN f.reference IS NOT NULL THEN 1 ELSE 0 END AS cible,
  CAST(e.date_heure AS date) AS date_observation
FROM enrichies e
JOIN comptes c ON c.id_compte = e.id_compte
LEFT JOIN fraudes f ON f.reference = e.reference
WHERE e.date_heure < current_date - INTERVAL '60' DAY
