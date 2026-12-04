/* =====================================================================
   Analyse 1 — consommation journalière × température (DB_Elec lit DB_Meteo)
   Prérequis : DB_Meteo chargée ; l'utilisateur de DB_Elec qui lit cette vue doit avoir
   le droit de lecture sur DB_Meteo (voir section « Droits » de Create_DB_Meteo.sql).

   Vue V_ConsoJourMeteo_CJM (triplet CJM) : un jour calendaire (heure locale) par PA.
   - Colonnes issues des tables : nom d'origine conservé (CJO_*, DAT_*, MJO_*).
   - Colonne calculée : CJM_ConsoParDegreJourKwh = kWh par degré-jour (NULL si pas de chauffage ce jour-là).
   - Jour calendaire (00h-24h), PAS jour Tempo (06h-06h) : c'est le bon découpage pour comparer à
     la température du jour. La couleur DAT_CouleurTempo est celle du jour Tempo qui COMMENCE ce jour-là.
   - Station : 'VEIGNE' (une seule pour l'instant). Quand il y en aura plusieurs, la station devra
     venir d'un lien PA -> station, pas d'un littéral.
   ===================================================================== */
USE DB_Elec;
GO

CREATE OR ALTER VIEW dbo.V_ConsoJourMeteo_CJM AS
SELECT c.PA_Id,
       c.DAT_Id,
       c.CJO_ConsoKwh,
       c.CJO_Nature,
       d.DAT_SaisonTempo,
       d.DAT_SemestreTempo,
       d.DAT_CouleurTempo,
       d.DAT_EstWeekend,
       m.MJO_TemperatureMoyC,
       m.MJO_TemperatureMinC,
       m.MJO_TemperatureMaxC,
       m.MJO_DegresJours18,
       CASE WHEN m.MJO_DegresJours18 > 0
            THEN CAST(c.CJO_ConsoKwh / m.MJO_DegresJours18 AS DECIMAL(9,3)) END AS CJM_ConsoParDegreJourKwh
FROM dbo.T_ConsoJour_CJO c
JOIN dbo.T_Date_DAT d ON d.DAT_Id = c.DAT_Id
JOIN DB_Meteo.dbo.V_MeteoJour_MJO m
  ON m.MJO_Jour = c.DAT_Id
 AND m.MJO_Complet = 1
 AND m.STA_Id = (SELECT STA_Id FROM DB_Meteo.dbo.T_Station_STA WHERE STA_Code = N'VEIGNE');
GO

/* ---------- Contrôle : jours de conso sans météo (doit être 0, ou seulement les tout derniers jours) ---------- */
SELECT COUNT(*) AS JoursConsoSansMeteo
FROM dbo.T_ConsoJour_CJO c
WHERE NOT EXISTS (SELECT 1 FROM dbo.V_ConsoJourMeteo_CJM v WHERE v.PA_Id = c.PA_Id AND v.DAT_Id = c.DAT_Id);
GO

/* ---------- Requête 1 : thermosensibilité de l'hiver Tempo (01/11 -> 31/03), par saison ----------
   Droite  conso_jour = Talon + Pente x DegresJours18   (moindres carrés, calculée en SQL)
   Talon  = kWh/jour « hors chauffage » (extrapolation à 0 degré-jour)
   Pente  = kWh supplémentaires par degré-jour (base 18) : le chauffage électrique au sens large
   R2     = part de la variation de la conso expliquée par la température (si faible : le comportement
            domine, ex. recharge VE en heures creuses)
   Jours rouges exclus : le chauffage y est au bois (hypothèse à tester : requête 2). */
WITH j AS (
    SELECT DAT_SaisonTempo AS Saison, CAST(MJO_DegresJours18 AS FLOAT) AS x, CAST(CJO_ConsoKwh AS FLOAT) AS y
    FROM dbo.V_ConsoJourMeteo_CJM
    WHERE DAT_SemestreTempo = 2 AND DAT_CouleurTempo IN (1, 2)
), s AS (
    SELECT Saison, COUNT(*) AS n, SUM(x) AS sx, SUM(y) AS sy, SUM(x*x) AS sxx, SUM(y*y) AS syy, SUM(x*y) AS sxy
    FROM j GROUP BY Saison
)
SELECT Saison,
       n AS Jours,
       CAST(sy / n AS DECIMAL(6,1))                                                    AS ConsoMoyKwh,
       CAST(sx / n AS DECIMAL(5,1))                                                    AS DJMoy,
       CAST((n*sxy - sx*sy) / NULLIF(n*sxx - sx*sx, 0) AS DECIMAL(6,2))                AS PenteKwhParDJ,
       CAST((sy - (n*sxy - sx*sy) / NULLIF(n*sxx - sx*sx, 0) * sx) / n AS DECIMAL(6,1)) AS TalonKwhJour,
       CAST(POWER(n*sxy - sx*sy, 2) / NULLIF((n*sxx - sx*sx) * (n*syy - sy*sy), 0) AS DECIMAL(4,2)) AS R2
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
       CAST(AVG(MJO_DegresJours18) AS DECIMAL(4,1))      AS DJMoy,
       CAST(AVG(CJM_ConsoParDegreJourKwh) AS DECIMAL(5,2)) AS KwhParDJMoy
FROM dbo.V_ConsoJourMeteo_CJM
WHERE DAT_SemestreTempo = 2
GROUP BY DAT_SaisonTempo, DAT_CouleurTempo
ORDER BY Saison, DAT_CouleurTempo;
GO
