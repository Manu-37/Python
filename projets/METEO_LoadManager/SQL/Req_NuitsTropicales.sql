/* Nuits chaudes et séries de nuits consécutives, à DEUX seuils.
   @Seuil     (20 °C) : nuit « tropicale » / « chaude » au sens courant et de Météo-France.
   @SeuilFort (23 °C) : seuil plus sévère, à ajuster (Météo-France parle de « nuits très chaudes » à des seuils plus élevés).
   NUIT de la date D = de @HeureDebut (heure locale) le soir de D jusqu'à @HeureFin le matin de D+1.
   Ex. nuit du 14/07 = du 14/07 à 21h au 15/07 à 07h. Une nuit n'est retenue que si presque toutes ses heures
   sont présentes (les nuits aux bords de la période de données, tronquées, sont écartées).
   Résultat 1 : par année, nombre de nuits et plus longue série, pour chaque seuil.
   Résultat 2 : séries d'au moins @LongueurMin nuits consécutives, par seuil, de la plus longue à la plus courte. */
USE DB_Meteo;
GO
-- Lot séparé : supprime les tables temporaires d'une exécution précédente AVANT la compilation du lot principal
-- (sinon SSMS compile le lot avec l'ancienne structure de #Serie, restée dans la session, et refuse la colonne Niveau).
DROP TABLE IF EXISTS #Nuit;
DROP TABLE IF EXISTS #Serie;
GO
DECLARE @Seuil        DECIMAL(4,1) = 20.0;
DECLARE @SeuilFort    DECIMAL(4,1) = 23.0;
DECLARE @HeureDebut   INT = 21;              -- début de la nuit (heure locale, soir)
DECLARE @HeureFin     INT = 7;               -- fin de la nuit (heure locale, matin, exclue)
DECLARE @LongueurMin  INT = 2;               -- longueur minimale des séries listées dans le résultat 2
DECLARE @NbHeuresMin  INT = (24 - @HeureDebut) + @HeureFin - 1;   -- tolère une heure manquante (changement d'heure)

SELECT NuitDe, MIN(Temp) AS TempMin, COUNT(*) AS NbHeures
INTO #Nuit
FROM (
    SELECT CASE WHEN DATEPART(HOUR, m.MHE_TsLocal) >= @HeureDebut
                THEN m.MHE_DateLocale
                ELSE DATEADD(DAY, -1, m.MHE_DateLocale) END AS NuitDe,   -- date du SOIR où la nuit commence
           m.MHE_TemperatureC AS Temp
    FROM dbo.T_MeteoHeure_MHE m
    JOIN dbo.T_Station_STA s ON s.STA_Id = m.STA_Id AND s.STA_Code = N'VEIGNE'
    WHERE DATEPART(HOUR, m.MHE_TsLocal) >= @HeureDebut
       OR DATEPART(HOUR, m.MHE_TsLocal) <  @HeureFin
) h
GROUP BY NuitDe
HAVING COUNT(*) >= @NbHeuresMin;

-- Séries de nuits consécutives, par seuil (technique « îlots » : date - rang est constant sur une série)
WITH t AS (
    SELECT 1 AS Niveau, NuitDe, ROW_NUMBER() OVER (ORDER BY NuitDe) AS Rang FROM #Nuit WHERE TempMin >= @Seuil
    UNION ALL
    SELECT 2 AS Niveau, NuitDe, ROW_NUMBER() OVER (ORDER BY NuitDe) AS Rang FROM #Nuit WHERE TempMin >= @SeuilFort
)
SELECT Niveau, MIN(NuitDe) AS Debut, MAX(NuitDe) AS Fin, COUNT(*) AS NbNuits
INTO #Serie
FROM t
GROUP BY Niveau, DATEADD(DAY, -Rang, NuitDe);

-- Résultat 1 : par année
SELECT n.An,
       n.NbNuits                                   AS NbNuitsMesurees,
       n.NbNuitsSeuil                              AS NbNuitsTropicales,
       ISNULL(s1.PlusLongueSerie, 0)               AS PlusLongueSerie,
       n.NbNuitsFortes                             AS NbNuitsSeuilFort,
       ISNULL(s2.PlusLongueSerie, 0)               AS PlusLongueSerieSeuilFort
FROM (SELECT YEAR(NuitDe) AS An, COUNT(*) AS NbNuits,
             SUM(CASE WHEN TempMin >= @Seuil     THEN 1 ELSE 0 END) AS NbNuitsSeuil,
             SUM(CASE WHEN TempMin >= @SeuilFort THEN 1 ELSE 0 END) AS NbNuitsFortes
      FROM #Nuit GROUP BY YEAR(NuitDe)) n
LEFT JOIN (SELECT YEAR(Debut) AS An, MAX(NbNuits) AS PlusLongueSerie FROM #Serie WHERE Niveau = 1 GROUP BY YEAR(Debut)) s1 ON s1.An = n.An
LEFT JOIN (SELECT YEAR(Debut) AS An, MAX(NbNuits) AS PlusLongueSerie FROM #Serie WHERE Niveau = 2 GROUP BY YEAR(Debut)) s2 ON s2.An = n.An
ORDER BY n.An;

-- Résultat 2 : séries d'au moins @LongueurMin nuits, par seuil, les plus longues d'abord
SELECT CASE Niveau WHEN 1 THEN @Seuil ELSE @SeuilFort END AS SeuilC,
       Debut, Fin, NbNuits
FROM #Serie
WHERE NbNuits >= @LongueurMin
ORDER BY Niveau, NbNuits DESC, Debut;
