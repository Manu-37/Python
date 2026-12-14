/* =====================================================================
   Req_ProfilHoraireEte.sql — puissance « de fond » de la maison, heure par heure, 2025 contre 2026
   Interrogation seule : relançable à volonté, ne modifie aucune structure.
   Pour chaque heure de la journée (0 à 23), on prend tous les quarts d'heure de la période choisie
   et on cherche la puissance en dessous de laquelle on ne descend que 10 % du temps
   (la consommation permanente : frigos, veilles, pompe ; les pointes de cuisine ou de recharge n'y pèsent pas).
   Si la pompe (250 W) tourne en continu, l'écart 2026 - 2025 doit être d'environ 250 W à TOUTES les heures.
   Si elle ne tournait en 2025 que le jour, l'écart sera d'environ 250 W la nuit et proche de 0 le jour.
   Pour regarder mai-juin : @MoisDebut = 5, @MoisFin = 6 ; septembre : 9 et 9.
   ===================================================================== */
USE DB_Elec;
GO
DECLARE @MoisDebut TINYINT = 7;
DECLARE @MoisFin   TINYINT = 8;

WITH q AS (
    SELECT d.DAT_Annee     AS Annee,
           h.QHE_Heure     AS Heure,
           p.PQU_PuissanceW AS W
    FROM   dbo.T_PuissanceQuart_PQU p
    JOIN   dbo.T_Date_DAT       d ON d.DAT_Id = p.DAT_Id
    JOIN   dbo.T_QuartHeure_QHE h ON h.QHE_Id = p.QHE_Id
    WHERE  d.DAT_Annee IN (2025, 2026)
      AND  d.DAT_Mois BETWEEN @MoisDebut AND @MoisFin
), m AS (
    SELECT DISTINCT Annee, Heure,
           PERCENTILE_CONT(0.10) WITHIN GROUP (ORDER BY W) OVER (PARTITION BY Annee, Heure) AS Plancher
    FROM   q
)
SELECT Heure,
       CAST(MAX(CASE WHEN Annee = 2025 THEN Plancher END) AS INT) AS Plancher2025W,
       CAST(MAX(CASE WHEN Annee = 2026 THEN Plancher END) AS INT) AS Plancher2026W,
       CAST(MAX(CASE WHEN Annee = 2026 THEN Plancher END)
          - MAX(CASE WHEN Annee = 2025 THEN Plancher END) AS INT) AS EcartW
FROM   m
GROUP BY Heure
ORDER BY Heure;
GO
