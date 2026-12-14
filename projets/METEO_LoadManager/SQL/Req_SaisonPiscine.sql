-- =====================================================================================
-- Req_SaisonPiscine.sql
-- "Saisons piscine" : périodes consécutives où la moyenne glissante (7 jours centrés) de la
-- température maximale journalière atteint le seuil. Plusieurs saisons par année possibles.
-- Aucune fusion de saisons proches pour l'instant (second temps).
-- Paramètres : @Seuil (°C), @DureeMin (nb de jours minimum pour afficher une saison).
-- La fenêtre de lissage (3 jours avant, 3 après) est écrite en dur : ROWS n'accepte pas de variable.
-- Effet du lissage : début et fin sont "floutés" d'environ ±3 jours par rapport aux valeurs brutes.
-- Résultats : 1 détail des saisons (avec contrôle sur les jours bruts), 2 synthèse par année,
--             3 trous entre saisons d'une même année (avec contrôle sur les jours bruts).
-- =====================================================================================
USE DB_Meteo;
GO
-- Lot séparé : suppression des tables temporaires d'une exécution précédente
DROP TABLE IF EXISTS #Brut;
DROP TABLE IF EXISTS #Jour;
DROP TABLE IF EXISTS #Saison;
GO
DECLARE @Seuil    DECIMAL(5,2) = 27.0;
DECLARE @DureeMin INT          = 3;

-- 0) Tmax brute journalière (jours complets uniquement)
SELECT m.MJO_Jour AS Jour, m.MJO_TemperatureMaxC AS TmaxBrut
INTO   #Brut
FROM   dbo.V_MeteoJour_MJO m
JOIN   dbo.T_Station_STA    s ON s.STA_Id = m.STA_Id
WHERE  s.STA_Code = N'VEIGNE'
  AND  m.MJO_Complet = 1;

-- 1) Tmax journalière lissée. Fenêtre incomplète ou contenant un trou dans les dates => NULL, jour écarté.
SELECT Jour, TmaxLissee
INTO   #Jour
FROM (
    SELECT Jour,
           CASE WHEN COUNT(*) OVER (ORDER BY Jour ROWS BETWEEN 3 PRECEDING AND 3 FOLLOWING) = 7
                 AND DATEDIFF(DAY,
                              MIN(Jour) OVER (ORDER BY Jour ROWS BETWEEN 3 PRECEDING AND 3 FOLLOWING),
                              MAX(Jour) OVER (ORDER BY Jour ROWS BETWEEN 3 PRECEDING AND 3 FOLLOWING)) = 6
                THEN AVG(TmaxBrut) OVER (ORDER BY Jour ROWS BETWEEN 3 PRECEDING AND 3 FOLLOWING)
           END AS TmaxLissee
    FROM   #Brut
) x
WHERE TmaxLissee IS NOT NULL;

-- 2) Saisons = îlots de jours consécutifs au-dessus du seuil (jour - rang = constante dans un îlot)
WITH t AS (
    SELECT Jour, TmaxLissee, ROW_NUMBER() OVER (ORDER BY Jour) AS Rang
    FROM   #Jour
    WHERE  TmaxLissee >= @Seuil
)
SELECT MIN(Jour) AS Debut,
       MAX(Jour) AS Fin,
       COUNT(*)  AS NbJours,
       CAST(AVG(TmaxLissee) AS DECIMAL(5,1)) AS TmaxLisseeMoy
INTO   #Saison
FROM   t
GROUP BY DATEADD(DAY, -Rang, Jour);

-- Résultat 1 : le détail des saisons
-- NbJoursBrutsSousSeuil : jours de la saison dont la Tmax brute (non lissée) est sous le seuil
-- (si 0 ou presque, la saison est "continue" au sens strict ; le lissage n'a rien caché).
SELECT YEAR(s.Debut) AS An, s.Debut, s.Fin, s.NbJours, s.TmaxLisseeMoy,
       SUM(CASE WHEN b.TmaxBrut < @Seuil THEN 1 ELSE 0 END) AS NbJoursBrutsSousSeuil,
       MIN(b.TmaxBrut)                                      AS TmaxBrutMin
FROM   #Saison s
JOIN   #Brut   b ON b.Jour BETWEEN s.Debut AND s.Fin
WHERE  s.NbJours >= @DureeMin
GROUP BY s.Debut, s.Fin, s.NbJours, s.TmaxLisseeMoy
ORDER BY s.Debut;

-- Résultat 2 : synthèse par année
SELECT YEAR(Debut)   AS An,
       COUNT(*)      AS NbSaisons,
       SUM(NbJours)  AS NbJoursPiscine,
       MAX(NbJours)  AS PlusLongueSaison,
       MIN(Debut)    AS PremierJour,
       MAX(Fin)      AS DernierJour
FROM   #Saison
WHERE  NbJours >= @DureeMin
GROUP BY YEAR(Debut)
ORDER BY An;

-- Résultat 3 : trous entre deux saisons successives d'une même année
-- NbJoursTrou : jours entre les deux saisons ; NbJoursBrutsAuDessus : parmi eux, ceux dont la Tmax
-- brute atteint le seuil (jours "baignables" isolés que le lissage a exclus) ; TmaxBrutMoyTrou : moyenne des Tmax du trou.
WITH s AS (
    SELECT Debut, Fin, LAG(Fin) OVER (ORDER BY Debut) AS FinPrec
    FROM   #Saison
    WHERE  NbJours >= @DureeMin
)
SELECT YEAR(s.Debut) AS An,
       s.FinPrec     AS FinSaisonPrecedente,
       s.Debut       AS DebutSaisonSuivante,
       DATEDIFF(DAY, s.FinPrec, s.Debut) - 1 AS NbJoursTrou,
       (SELECT COUNT(*) FROM #Brut b
         WHERE b.Jour > s.FinPrec AND b.Jour < s.Debut AND b.TmaxBrut >= @Seuil) AS NbJoursBrutsAuDessus,
       (SELECT CAST(AVG(b.TmaxBrut) AS DECIMAL(5,1)) FROM #Brut b
         WHERE b.Jour > s.FinPrec AND b.Jour < s.Debut) AS TmaxBrutMoyTrou
FROM   s
WHERE  s.FinPrec IS NOT NULL
  AND  YEAR(s.FinPrec) = YEAR(s.Debut)
ORDER BY s.Debut;

