USE DB_Meteo;
GO
-- Correctif : MJO_NbHeures < 24 signalait à tort les jours de changement d'heure.
CREATE OR ALTER VIEW dbo.V_MeteoJour_MJO AS
SELECT STA_Id,
       MJO_Jour,
       COUNT(*)                                  AS MJO_NbHeures,
       DATEDIFF(HOUR,
                CAST(MJO_Jour AS DATETIME2) AT TIME ZONE 'Romance Standard Time',
                CAST(DATEADD(DAY, 1, MJO_Jour) AS DATETIME2) AT TIME ZONE 'Romance Standard Time') AS MJO_NbHeuresAttendues,
       CASE WHEN COUNT(*) = DATEDIFF(HOUR,
                CAST(MJO_Jour AS DATETIME2) AT TIME ZONE 'Romance Standard Time',
                CAST(DATEADD(DAY, 1, MJO_Jour) AS DATETIME2) AT TIME ZONE 'Romance Standard Time')
            THEN 1 ELSE 0 END                    AS MJO_Complet,
       CAST(AVG(MHE_TemperatureC) AS DECIMAL(5,2)) AS MJO_TemperatureMoyC,
       MIN(MHE_TemperatureC)                     AS MJO_TemperatureMinC,
       MAX(MHE_TemperatureC)                     AS MJO_TemperatureMaxC,
       CAST(CASE WHEN AVG(MHE_TemperatureC) < 18 THEN 18 - AVG(MHE_TemperatureC) ELSE 0 END AS DECIMAL(5,2)) AS MJO_DegresJours18
FROM (
    SELECT STA_Id, MHE_TemperatureC,
           CAST(MHE_TsUtc AT TIME ZONE 'UTC' AT TIME ZONE 'Romance Standard Time' AS DATE) AS MJO_Jour
    FROM dbo.T_MeteoHeure_MHE
) h
GROUP BY STA_Id, MJO_Jour;
GO
-- Contrôle : attendu = 2 jours incomplets au total (01/01/2016 et 03/12/2026), aucun autre.
SELECT MJO_Jour, MJO_NbHeures, MJO_NbHeuresAttendues FROM dbo.V_MeteoJour_MJO WHERE MJO_Complet = 0 ORDER BY MJO_Jour;
