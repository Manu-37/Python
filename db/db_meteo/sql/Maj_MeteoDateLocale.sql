USE DB_Meteo;
GO
/* Migration : ajout de MHE_TsLocal et MHE_DateLocale (heure locale Europe/Paris), puis vue sans conversion de fuseau.
   Idempotente. La conversion UTC -> local est faite ici UNE fois par AT TIME ZONE ; ensuite c'est le chargeur
   (zoneinfo) qui renseigne les nouvelles lignes. */
IF COL_LENGTH('dbo.T_MeteoHeure_MHE', 'MHE_TsLocal') IS NULL
    ALTER TABLE dbo.T_MeteoHeure_MHE ADD MHE_TsLocal DATETIME2(0) NULL, MHE_DateLocale DATE NULL;
GO
UPDATE dbo.T_MeteoHeure_MHE
SET MHE_TsLocal    = CAST(MHE_TsUtc AT TIME ZONE 'UTC' AT TIME ZONE 'Romance Standard Time' AS DATETIME2(0)),
    MHE_DateLocale = CAST(MHE_TsUtc AT TIME ZONE 'UTC' AT TIME ZONE 'Romance Standard Time' AS DATE)
WHERE MHE_TsLocal IS NULL OR MHE_DateLocale IS NULL;
GO
ALTER TABLE dbo.T_MeteoHeure_MHE ALTER COLUMN MHE_TsLocal    DATETIME2(0) NOT NULL;
ALTER TABLE dbo.T_MeteoHeure_MHE ALTER COLUMN MHE_DateLocale DATE         NOT NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_MHE_STA_Id_DateLocale' AND object_id = OBJECT_ID('dbo.T_MeteoHeure_MHE'))
    CREATE INDEX IX_MHE_STA_Id_DateLocale ON dbo.T_MeteoHeure_MHE (STA_Id, MHE_DateLocale) INCLUDE (MHE_TemperatureC);
GO
CREATE OR ALTER VIEW dbo.V_MeteoJour_MJO AS
SELECT STA_Id,
       MHE_DateLocale                            AS MJO_Jour,
       COUNT(*)                                  AS MJO_NbHeures,
       DATEDIFF(HOUR,
                CAST(MHE_DateLocale AS DATETIME2) AT TIME ZONE 'Romance Standard Time',
                CAST(DATEADD(DAY, 1, MHE_DateLocale) AS DATETIME2) AT TIME ZONE 'Romance Standard Time') AS MJO_NbHeuresAttendues,
       CASE WHEN COUNT(*) = DATEDIFF(HOUR,
                CAST(MHE_DateLocale AS DATETIME2) AT TIME ZONE 'Romance Standard Time',
                CAST(DATEADD(DAY, 1, MHE_DateLocale) AS DATETIME2) AT TIME ZONE 'Romance Standard Time')
            THEN 1 ELSE 0 END                    AS MJO_Complet,
       CAST(AVG(MHE_TemperatureC) AS DECIMAL(5,2)) AS MJO_TemperatureMoyC,
       MIN(MHE_TemperatureC)                     AS MJO_TemperatureMinC,
       MAX(MHE_TemperatureC)                     AS MJO_TemperatureMaxC,
       CAST(CASE WHEN AVG(MHE_TemperatureC) < 18 THEN 18 - AVG(MHE_TemperatureC) ELSE 0 END AS DECIMAL(5,2)) AS MJO_DegresJours18
FROM dbo.T_MeteoHeure_MHE
GROUP BY STA_Id, MHE_DateLocale;
GO

-- Contrôle 1 : 95 736 lignes toutes renseignées (0 attendu)
SELECT COUNT(*) AS SansHeureLocale FROM dbo.T_MeteoHeure_MHE WHERE MHE_TsLocal IS NULL OR MHE_DateLocale IS NULL;
-- Contrôle 2 : jours incomplets, attendu 2 (01/01/2016 et le dernier jour)
SELECT MJO_Jour, MJO_NbHeures, MJO_NbHeuresAttendues FROM dbo.V_MeteoJour_MJO WHERE MJO_Complet = 0 ORDER BY MJO_Jour;
