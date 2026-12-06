/* Écart de température MENSUEL entre l'année @Annee et la moyenne des AUTRES années, avec la variabilité habituelle.
   Pour chaque mois : moyenne des températures journalières de @Annee, moyenne des mêmes jours calendaires
   des autres années (donc un mois partiel n'est comparé qu'aux mêmes jours : pas de biais), écart,
   et ÉCART EN ÉCARTS-TYPES : de combien l'écart dépasse la dispersion habituelle de ce mois d'une année à l'autre.
   Lecture : |écart| < 1 écart-type = banal ; 1 à 2 = marqué ; > 2 = exceptionnel.
   Source : V_MeteoJour_MJO ; seuls les jours complets sont retenus (MJO_Complet = 1). */
USE DB_Meteo;
GO
DECLARE @Annee INT = 2026;
DECLARE @Seuil DECIMAL(4,1) = 5.0;      -- écart journalier à partir duquel un jour est compté « très chaud » / « très froid »

WITH j AS (      -- une température moyenne par jour local
    SELECT v.MJO_Jour             AS Jour,
           YEAR(v.MJO_Jour)       AS An,
           MONTH(v.MJO_Jour)      AS Mois,
           DAY(v.MJO_Jour)        AS JourDuMois,
           v.MJO_TemperatureMoyC  AS Temp
    FROM dbo.V_MeteoJour_MJO v
    JOIN dbo.T_Station_STA s ON s.STA_Id = v.STA_Id AND s.STA_Code = N'VEIGNE'
    WHERE v.MJO_Complet = 1
),
jours AS (       -- jours calendaires disponibles pour l'année étudiée
    SELECT Mois, JourDuMois FROM j WHERE An = @Annee
),
refj AS (        -- référence par jour calendaire : moyenne des autres années
    SELECT Mois, JourDuMois, AVG(Temp) AS TempRef
    FROM j
    WHERE An <> @Annee
    GROUP BY Mois, JourDuMois
),
ma AS (          -- moyenne mensuelle de CHAQUE autre année, sur les mêmes jours que l'année étudiée
    SELECT j.An, j.Mois, AVG(j.Temp) AS TempMois
    FROM j
    JOIN jours u ON u.Mois = j.Mois AND u.JourDuMois = j.JourDuMois
    WHERE j.An <> @Annee
    GROUP BY j.An, j.Mois
),
refm AS (        -- référence mensuelle et sa dispersion d'une année à l'autre
    SELECT Mois, AVG(TempMois) AS TempRef, STDEV(TempMois) AS EcartType, COUNT(*) AS NbAnnees
    FROM ma
    GROUP BY Mois
),
e AS (           -- l'année étudiée, jour par jour, avec son écart au jour calendaire de référence
    SELECT c.Mois, c.Temp, c.Temp - r.TempRef AS Ecart
    FROM j c
    JOIN refj r ON r.Mois = c.Mois AND r.JourDuMois = c.JourDuMois
    WHERE c.An = @Annee
)
SELECT e.Mois,
       COUNT(*)                                                       AS NbJours,
       CAST(AVG(e.Temp) AS DECIMAL(5,2))                              AS TempMoyAnnee,
       CAST(m.TempRef AS DECIMAL(5,2))                                AS TempMoyRef,
       CAST(AVG(e.Temp) - m.TempRef AS DECIMAL(5,2))                  AS EcartC,            -- positif = plus chaud que la moyenne
       CAST(m.EcartType AS DECIMAL(5,2))                              AS EcartTypeInteran,  -- dispersion habituelle de ce mois
       CAST((AVG(e.Temp) - m.TempRef) / NULLIF(m.EcartType, 0) AS DECIMAL(5,2)) AS EcartEnEcartsTypes,
       SUM(CASE WHEN e.Ecart >=  @Seuil THEN 1 ELSE 0 END)            AS NbJoursTresChauds,
       SUM(CASE WHEN e.Ecart <= -@Seuil THEN 1 ELSE 0 END)            AS NbJoursTresFroids
FROM e
JOIN refm m ON m.Mois = e.Mois
GROUP BY e.Mois, m.TempRef, m.EcartType
ORDER BY e.Mois;
