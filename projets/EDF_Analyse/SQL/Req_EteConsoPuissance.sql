/* =====================================================================
   Req_EteConsoPuissance.sql — l'été (avril à octobre) : qu'est-ce qui a changé d'une année à l'autre ?
   Interrogation seule : relançable à volonté, ne modifie aucune structure.
   Prérequis : vues V_ConsoJourMeteo_CJM et V_ConsoJourDepuisIndex_CJI présentes dans DB_Elec.
   Pas de chauffage en été : les écarts viennent des personnes à la maison, de la piscine, des voitures...
   ===================================================================== */
USE DB_Elec;
GO

/* ---------- Requête 1 : consommation moyenne PAR JOUR, mois par mois, année par année ----------
   Les années d'un même mois sont côte à côte pour comparer.
   ConsoJourKwh   = toute la journée.
   ConsoJourHpKwh = heures pleines seules (6 h - 22 h) : les voitures, chargées en heures creuses, en sont absentes.
   NbJours        = nombre de jours retenus (un mois en cours ou incomplet se voit ici).
   TempMoyC       = température moyenne du mois (un été plus chaud change peu de choses ici, mais cela se vérifie). */
SELECT d.DAT_Mois AS Mois,
       d.DAT_Annee AS Annee,
       COUNT(*)    AS NbJours,
       CAST(AVG(c.CJO_ConsoKwh) AS DECIMAL(6,1)) AS ConsoJourKwh,
       CAST(AVG(CAST(i.CJI_HpBleuKwh + i.CJI_HpBlancKwh + i.CJI_HpRougeKwh AS DECIMAL(9,3))) AS DECIMAL(6,1)) AS ConsoJourHpKwh,
       CAST(AVG(c.MJO_TemperatureMoyC) AS DECIMAL(4,1)) AS TempMoyC
FROM   dbo.V_ConsoJourMeteo_CJM c
JOIN   dbo.T_Date_DAT d ON d.DAT_Id = c.DAT_Id
LEFT JOIN dbo.V_ConsoJourDepuisIndex_CJI i
       ON i.PA_Id = c.PA_Id AND i.CJI_DateConso = c.DAT_Id
WHERE  d.DAT_Mois BETWEEN 4 AND 10
GROUP BY d.DAT_Mois, d.DAT_Annee
ORDER BY d.DAT_Mois, d.DAT_Annee;
GO

/* ---------- Requête 2 : la puissance « de fond » de la maison, mois par mois ----------
   Pour chaque mois, on prend tous les quarts d'heure d'une plage horaire et on cherche la puissance
   en dessous de laquelle on ne descend que 10 % du temps : c'est ce que la maison consomme en permanence
   (frigos, box, veilles, et la pompe de filtration quand elle tourne).
   Les recharges de voitures, ponctuelles, n'y pèsent pas.
   PlancherNuitW = plage 02 h - 06 h (la pompe n'y apparaît que si elle tourne la nuit).
   PlancherJourW = plage 10 h - 16 h (la pompe y apparaît aussi quand elle ne tourne que quelques heures le jour).
   Avant le 28/10/2026 les valeurs sont des moyennes sur 30 minutes : sans importance pour ce calcul. */
WITH q AS (
    SELECT d.DAT_Annee AS Annee,
           d.DAT_Mois  AS Mois,
           CASE WHEN h.QHE_Heure BETWEEN 2  AND 5  THEN 'Nuit'
                WHEN h.QHE_Heure BETWEEN 10 AND 15 THEN 'Jour' END AS Plage,
           p.PQU_PuissanceW AS W
    FROM   dbo.T_PuissanceQuart_PQU p
    JOIN   dbo.T_Date_DAT      d ON d.DAT_Id = p.DAT_Id
    JOIN   dbo.T_QuartHeure_QHE h ON h.QHE_Id = p.QHE_Id
    WHERE  d.DAT_Mois BETWEEN 4 AND 10
), m AS (
    SELECT DISTINCT Annee, Mois, Plage,
           PERCENTILE_CONT(0.10) WITHIN GROUP (ORDER BY W) OVER (PARTITION BY Annee, Mois, Plage) AS Plancher
    FROM   q
    WHERE  Plage IS NOT NULL
)
SELECT Mois, Annee,
       CAST(MAX(CASE WHEN Plage = 'Nuit' THEN Plancher END) AS INT) AS PlancherNuitW,
       CAST(MAX(CASE WHEN Plage = 'Jour' THEN Plancher END) AS INT) AS PlancherJourW
FROM   m
GROUP BY Mois, Annee
ORDER BY Mois, Annee;
GO
