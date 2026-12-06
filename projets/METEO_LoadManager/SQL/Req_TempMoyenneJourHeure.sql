/* Température moyenne de chaque (jour, heure) de l'année, sur toutes les années disponibles.
   Heure LOCALE (Europe/Paris) : "05:00" = l'heure de la montre, été comme hiver. */
USE DB_Meteo;
GO
WITH h AS (
    SELECT MONTH(m.MHE_DateLocale)     AS Mois,
           DAY(m.MHE_DateLocale)       AS Jour,
           DATEPART(HOUR, m.MHE_TsLocal) AS Heure,
           m.MHE_TemperatureC
    FROM dbo.T_MeteoHeure_MHE m
    JOIN dbo.T_Station_STA s ON s.STA_Id = m.STA_Id AND s.STA_Code = N'VEIGNE'
)
SELECT RIGHT('0' + CAST(Mois AS VARCHAR(2)), 2) + '/' + RIGHT('0' + CAST(Jour AS VARCHAR(2)), 2)
         + ' ' + RIGHT('0' + CAST(Heure AS VARCHAR(2)), 2) + ':00' AS JourHeure,   -- ex. 11/30 05:00
       CAST(AVG(MHE_TemperatureC) AS DECIMAL(5,2))                   AS TempMoyC,
       COUNT(*)                                                      AS NbMesures   -- nombre d'années prises en compte
FROM h
GROUP BY Mois, Jour, Heure
ORDER BY Mois, Jour, Heure;
