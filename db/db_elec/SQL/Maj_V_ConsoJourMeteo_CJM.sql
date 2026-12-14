/* =====================================================================
   Vue V_ConsoJourMeteo_CJM — consommation journalière × température (DB_Elec lit DB_Meteo)
   DDL seul : les requêtes d'analyse sont dans Req_ConsoMeteoHiver.sql (projet d'analyse).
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
JOIN DB_Meteo.dbo.T_Station_STA s
  ON s.STA_Id = m.STA_Id
 AND s.STA_Code = N'VEIGNE';
GO
