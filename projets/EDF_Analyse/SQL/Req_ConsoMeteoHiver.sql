/* =====================================================================
   Req_ConsoMeteoHiver.sql — consommation d'électricité et température, hiver Tempo (01/11 -> 31/03)
   Interrogation seule : relançable à volonté, ne modifie aucune structure.
   Prérequis : la vue dbo.V_ConsoJourMeteo_CJM existe dans DB_Elec (voir Maj_V_ConsoJourMeteo_CJM.sql).
   ===================================================================== */
USE DB_Elec;
GO

/* ---------- Contrôle : jours de conso sans météo (doit être 0, ou seulement les tout derniers jours) ---------- */
SELECT COUNT(*) AS JoursConsoSansMeteo
FROM dbo.T_ConsoJour_CJO c
WHERE NOT EXISTS (SELECT 1 FROM dbo.V_ConsoJourMeteo_CJM v WHERE v.PA_Id = c.PA_Id AND v.DAT_Id = c.DAT_Id);
GO

/* ---------- Requête 1 : thermosensibilité de l'hiver Tempo (01/11 -> 31/03), par saison ----------
   On cherche la droite qui passe au plus près des points (un point = un jour : degrés sous 18 °C, kWh).
   DegresSous18Moy              = en moyenne, de combien de degrés la journée est sous 18 °C
   KwhEnPlusParDegreEnMoins     = kWh en plus par jour pour chaque degré sous 18 °C (pente de la droite)
   KwhJourSansChauffage         = kWh d'un jour doux, sans chauffage (la droite prolongée jusqu'à 0 degré)
   PartExpliqueeParTemperature  = de 0 à 1 : part de la variation des kWh expliquée par la température
                                  (faible : les habitudes dominent, ex. recharge des voitures)
   Seuls les jours BLEUS sont gardés : bois et délestage les jours blancs et rouges fausseraient la droite. */
WITH j AS (
    SELECT DAT_SaisonTempo AS Saison, CAST(MJO_DegresJours18 AS FLOAT) AS x, CAST(CJO_ConsoKwh AS FLOAT) AS y
    FROM dbo.V_ConsoJourMeteo_CJM
    WHERE DAT_SemestreTempo = 2 AND DAT_CouleurTempo = 1
), s AS (
    SELECT Saison, COUNT(*) AS n, SUM(x) AS sx, SUM(y) AS sy, SUM(x*x) AS sxx, SUM(y*y) AS syy, SUM(x*y) AS sxy
    FROM j GROUP BY Saison
)
SELECT Saison,
       n AS Jours,
       CAST(sy / n AS DECIMAL(6,1))                                                    AS ConsoMoyKwh,
       CAST(sx / n AS DECIMAL(5,1))                                                    AS DegresSous18Moy,
       CAST((n*sxy - sx*sy) / NULLIF(n*sxx - sx*sx, 0) AS DECIMAL(6,2))                AS KwhEnPlusParDegreEnMoins,
       CAST((sy - (n*sxy - sx*sy) / NULLIF(n*sxx - sx*sx, 0) * sx) / n AS DECIMAL(6,1)) AS KwhJourSansChauffage,
       CAST(POWER(n*sxy - sx*sy, 2) / NULLIF((n*sxx - sx*sx) * (n*syy - sy*sy), 0) AS DECIMAL(4,2)) AS PartExpliqueeParTemperature
FROM s
ORDER BY Saison;
GO

/* ---------- Requête 2 : par saison et par couleur, l'hiver Tempo ----------
   Les jours rouges sont-ils plus froids ? Consomment-ils moins/plus à température égale ? */
SELECT DAT_SaisonTempo AS Saison,
       CASE DAT_CouleurTempo WHEN 1 THEN 'Bleu' WHEN 2 THEN 'Blanc' WHEN 3 THEN 'Rouge' ELSE 'Inconnu' END AS Couleur,
       COUNT(*)                                          AS Jours,
       CAST(AVG(CJO_ConsoKwh) AS DECIMAL(6,1))           AS ConsoMoyKwh,
       CAST(AVG(MJO_TemperatureMoyC) AS DECIMAL(4,1))    AS TempMoyC,
       CAST(AVG(MJO_DegresJours18) AS DECIMAL(4,1))      AS DegresSous18Moy,
       CAST(AVG(CJM_ConsoParDegreJourKwh) AS DECIMAL(5,2)) AS KwhParDegreMoy
FROM dbo.V_ConsoJourMeteo_CJM
WHERE DAT_SemestreTempo = 2
GROUP BY DAT_SaisonTempo, DAT_CouleurTempo
ORDER BY Saison, DAT_CouleurTempo;
GO
