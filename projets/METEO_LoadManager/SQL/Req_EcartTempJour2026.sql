/* Écart de température JOURNALIÈRE entre l'année @Annee et la moyenne des AUTRES années, pour chaque jour.
   Température du jour = moyenne des 24 températures horaires du jour local (Europe/Paris).
   Référence du jour (ex. 30/11) = moyenne de ces températures journalières sur les autres années.
   Résultat trié par écart absolu décroissant : les plus grosses anomalies en tête.
   Source : V_MeteoJour_MJO ; seuls les jours complets sont retenus (MJO_Complet = 1). */
USE DB_Meteo;
GO
DECLARE @Annee INT = 2026;

WITH j AS (      -- une température moyenne par jour local
    SELECT v.MJO_Jour                  AS Jour,
           YEAR(v.MJO_Jour)            AS An,
           MONTH(v.MJO_Jour)           AS Mois,
           DAY(v.MJO_Jour)             AS JourDuMois,
           v.MJO_TemperatureMoyC       AS Temp
    FROM dbo.V_MeteoJour_MJO v
    JOIN dbo.T_Station_STA s ON s.STA_Id = v.STA_Id AND s.STA_Code = N'VEIGNE'
    WHERE v.MJO_Complet = 1
),
ref AS (         -- référence : moyenne des autres années pour le même jour du calendrier
    SELECT Mois, JourDuMois,
           AVG(Temp)   AS TempRef,
           STDEV(Temp) AS EcartTypeRef,     -- dispersion habituelle de ce jour (NULL s'il n'y a qu'une année)
           COUNT(*)    AS NbAnnees
    FROM j
    WHERE An <> @Annee
    GROUP BY Mois, JourDuMois
)
SELECT c.Jour,
       CAST(c.Temp AS DECIMAL(5,2))              AS TempJour,
       CAST(r.TempRef AS DECIMAL(5,2))           AS TempMoyRef,
       CAST(c.Temp - r.TempRef AS DECIMAL(5,2))  AS EcartC,            -- positif = plus chaud que la moyenne
       CAST(r.EcartTypeRef AS DECIMAL(5,2))      AS EcartTypeRef,      -- repère : un écart >> écart-type est exceptionnel
       r.NbAnnees
FROM j c
JOIN ref r ON r.Mois = c.Mois AND r.JourDuMois = c.JourDuMois
WHERE c.An = @Annee
ORDER BY ABS(c.Temp - r.TempRef) DESC;
