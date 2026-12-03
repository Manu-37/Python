/* =====================================================================
   Maj_CouleurTempo.sql — contrôle de DAT_CouleurTempo + vue du jour Tempo d'un quart d'heure.
   La couleur elle-même est calculée par le chargeur (clsEDF_Loader._couleurs_depuis_index), à chaque
   chargement. Pour un rattrapage : python EDF_LoadManager.py --forcer
   Règle : jour Tempo D = 06:00 (D) -> 06:00 (D+1) ; entre l'index de minuit de D et celui de D+1,
   HP = couleur de D (un seul compteur bouge), HC matin = couleur de D-1, HC soir = couleur de D.
   Index manquants : intervalle entre deux index présents ; au besoin, le HC du matin du jour suivant
   donne la couleur du dernier jour de l'intervalle.
   ===================================================================== */
USE DB_Elec;
GO

-- Contrôle : répartition (attendu sur 3 ans : ~900 bleus, ~129 blancs, ~66 rouges ; le reste = 0)
SELECT DAT_CouleurTempo, COUNT(*) AS n
FROM dbo.T_Date_DAT d
WHERE d.DAT_Id BETWEEN (SELECT MIN(DAT_Id) FROM dbo.T_IndexJour_IJO) AND (SELECT MAX(DAT_Id) FROM dbo.T_IndexJour_IJO)
GROUP BY DAT_CouleurTempo ORDER BY DAT_CouleurTempo;
GO

/* Jour Tempo d'un quart d'heure : celui qui démarre à 06:00. Avant 06:00, c'est la veille.
   Nommage : V_<Nom>_<triplet de la vue> ; les colonnes calculées portent le triplet de la vue. */
DROP VIEW IF EXISTS dbo.V_PuissanceQuart_Tempo;      -- ancien nom, sans triplet
GO
CREATE OR ALTER VIEW dbo.V_PuissanceQuartTempo_PQT AS
SELECT q.*,
       CAST(DATEADD(HOUR, -6, q.PQU_TsLocal) AS DATE) AS PQT_JourTempo,
       t.DAT_CouleurTempo                              AS PQT_CouleurTempo
FROM dbo.T_PuissanceQuart_PQU q
JOIN dbo.T_Date_DAT t ON t.DAT_Id = CAST(DATEADD(HOUR, -6, q.PQU_TsLocal) AS DATE);
GO
