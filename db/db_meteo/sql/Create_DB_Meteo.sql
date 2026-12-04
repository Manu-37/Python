/* =====================================================================
   DB_Meteo — schéma dbo — SQL Server 2025
   Températures horaires d'un ou plusieurs points de mesure (source : Open-Meteo, ERA5 / ERA5-Land).
   Base distincte de DB_Elec : la météo décrit un lieu, pas une consommation ; elle a sa source, son rythme
   de chargement et sa durée de vie propres, et pourra servir à d'autres projets (rendement Tesla...).
   DB_Elec lit DB_Meteo (nom en trois parties), jamais l'inverse.
   À exécuter UNE fois (script de création, pas de DROP).

   NOMMAGE : mêmes conventions que DB_Elec (camel case, triplets, PK identity + UNIQUE fonctionnelle
   séparée pour les tables de référence ; faits : clé naturelle composée).
   Triplets : STA Station | MHE MeteoHeure | MJO (vue) MeteoJour

   CONVENTIONS DE DONNÉES
   - MHE_TsUtc = DÉBUT de l'heure, en UTC (l'API est appelée avec timezone=GMT) : c'est la clé, car l'heure
     locale seule n'est pas unique (le jour de retour à l'heure d'hiver, 02:00 local existe deux fois).
     MHE_TsLocal / MHE_DateLocale sont stockées (calculées une fois par le chargeur) pour que les
     regroupements par jour soient de simples recherches par index, sans conversion de fuseau.
   - MHE_Definitive : 0 = valeur provisoire (les ~5 derniers jours, issue des prévisions/analyses),
     1 = valeur de la réanalyse (archive). Un chargement ne dégrade jamais une valeur définitive.
   - Une heure sans valeur à la source n'a pas de ligne (pas de NULL).
   ===================================================================== */
SET NOCOUNT ON;
GO

IF DB_ID(N'DB_Meteo') IS NULL CREATE DATABASE DB_Meteo;   -- collation du serveur par défaut
GO
USE DB_Meteo;
GO

/* ---------- 1. Référence : stations (points de mesure) ---------- */
CREATE TABLE dbo.T_Station_STA (
    STA_Id         INT IDENTITY(1,1) NOT NULL,
    STA_Code       NVARCHAR(40)      NOT NULL,   -- clé fonctionnelle (ex. VEIGNE)
    STA_Libelle    NVARCHAR(100)     NOT NULL,
    STA_Latitude   DECIMAL(8,5)      NOT NULL,   -- degrés décimaux (nord > 0)
    STA_Longitude  DECIMAL(8,5)      NOT NULL,   -- degrés décimaux (est > 0)
    STA_Source     NVARCHAR(100)     NOT NULL,   -- ex. Open-Meteo (ERA5 / ERA5-Land)
    CONSTRAINT PK_STA PRIMARY KEY (STA_Id),
    CONSTRAINT CST_STA_Code UNIQUE (STA_Code),
    CONSTRAINT CST_STA_Latitude  CHECK (STA_Latitude  BETWEEN -90  AND 90),
    CONSTRAINT CST_STA_Longitude CHECK (STA_Longitude BETWEEN -180 AND 180)
);
GO

/* ---------- 2. Faits : températures horaires ---------- */
CREATE TABLE dbo.T_MeteoHeure_MHE (
    STA_Id           INT           NOT NULL,
    MHE_TsUtc        DATETIME2(0)  NOT NULL,   -- début de l'heure, UTC : la CLÉ (sans ambiguïté, natif de l'API)
    MHE_TsLocal      DATETIME2(0)  NOT NULL,   -- même heure en heure locale (Europe/Paris), calculée par le chargeur
    MHE_DateLocale   DATE          NOT NULL,   -- jour local (= date de MHE_TsLocal) : sert aux regroupements
    MHE_TemperatureC DECIMAL(5,2)  NOT NULL,   -- température à 2 m, °C
    MHE_Definitive   BIT           NOT NULL,   -- 1 = réanalyse (archive), 0 = provisoire
    MHE_DateImport   DATETIME2(0)  NOT NULL
        CONSTRAINT DF_MHE_DateImport DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_MHE PRIMARY KEY (STA_Id, MHE_TsUtc),
    CONSTRAINT CST_MHE_Temperature CHECK (MHE_TemperatureC BETWEEN -60 AND 60),
    CONSTRAINT FK_MHE_STA FOREIGN KEY (STA_Id)
        REFERENCES dbo.T_Station_STA (STA_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
CREATE INDEX IX_MHE_STA_Id_DateLocale ON dbo.T_MeteoHeure_MHE (STA_Id, MHE_DateLocale)
    INCLUDE (MHE_TemperatureC);
GO

/* ---------- 3. Vue : jour local (Europe/Paris) ----------
   MJO_NbHeuresAttendues : 23, 24 ou 25 selon le changement d'heure ; MJO_Complet = 1 si toutes les heures sont là.
   (Un jour < 24 h n'est PAS forcément incomplet : le jour de passage à l'heure d'été n'a que 23 h.)
   MJO_DegresJours18 : approximation depuis la moyenne des températures horaires (base 18 °C, chauffage). */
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

/* ---------- 4. Droits (à adapter ; AUCUN mot de passe dans ce script) ----------
   - Chargeur : un login SQL en écriture, déclaré dans le registre (BAS 'METEO'), par ex. UT_Meteo :
         CREATE LOGIN UT_Meteo WITH PASSWORD = N'<à saisir>', CHECK_POLICY = ON;   -- dans master
         CREATE USER UT_Meteo FOR LOGIN UT_Meteo;
         ALTER ROLE db_datareader ADD MEMBER UT_Meteo;  ALTER ROLE db_datawriter ADD MEMBER UT_Meteo;
   - Lecture depuis DB_Elec (jointures en trois parties) : le login d'DB_Elec doit exister ici en lecture :
         CREATE USER UT_Elec FOR LOGIN UT_Elec;  ALTER ROLE db_datareader ADD MEMBER UT_Elec;
   ----------------------------------------------------------------------- */
