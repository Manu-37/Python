/* Écart, pour chaque (jour, heure), entre la température de l'année @Annee et la moyenne des AUTRES années.
   Heure LOCALE (Europe/Paris). Ex. : 11/30 05:00 -> 2026 = -0.50 ; moyenne 2016-2025 = +3.10 ; écart = -3.60 */
USE DB_Meteo;
GO
DECLARE @Annee INT = 2026;

WITH h AS (      -- une température par (année, jour, heure) ; le jour du retour à l'heure d'hiver, les 2 mesures de 02:00 sont moyennées
    SELECT YEAR(m.MHE_DateLocale)        AS An,
           MONTH(m.MHE_DateLocale)       AS Mois,
           DAY(m.MHE_DateLocale)         AS Jour,
           DATEPART(HOUR, m.MHE_TsLocal) AS Heure,
           AVG(m.MHE_TemperatureC)       AS Temp
    FROM dbo.T_MeteoHeure_MHE m
    JOIN dbo.T_Station_STA s ON s.STA_Id = m.STA_Id AND s.STA_Code = N'VEIGNE'
    GROUP BY YEAR(m.MHE_DateLocale), MONTH(m.MHE_DateLocale), DAY(m.MHE_DateLocale), DATEPART(HOUR, m.MHE_TsLocal)
),
ref AS (         -- référence : moyenne des autres années (l'année étudiée est exclue pour ne pas diluer l'écart)
    SELECT Mois, Jour, Heure, AVG(Temp) AS TempRef, COUNT(*) AS NbAnnees
    FROM h
    WHERE An <> @Annee
    GROUP BY Mois, Jour, Heure
)
SELECT RIGHT('0' + CAST(c.Mois AS VARCHAR(2)), 2) + '/' + RIGHT('0' + CAST(c.Jour AS VARCHAR(2)), 2)
         + ' ' + RIGHT('0' + CAST(c.Heure AS VARCHAR(2)), 2) + ':00' AS JourHeure,
       CAST(c.Temp  AS DECIMAL(5,2))            AS TempAnnee,
       CAST(r.TempRef AS DECIMAL(5,2))          AS TempMoyRef,
       CAST(c.Temp - r.TempRef AS DECIMAL(5,2)) AS EcartC,        -- positif = plus chaud que la moyenne
       r.NbAnnees
FROM h c
JOIN ref r ON r.Mois = c.Mois AND r.Jour = c.Jour AND r.Heure = c.Heure
WHERE c.An = @Annee and c.mois=6 and c.Jour=23
ORDER BY --abs(CAST(c.Temp - r.TempRef AS DECIMAL(5,2))) desc, 
        JourHeure;
