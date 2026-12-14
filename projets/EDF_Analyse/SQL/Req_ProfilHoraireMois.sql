/* =====================================================================
   Req_ProfilHoraireMois.sql — puissance « de fond » heure par heure, mois par mois, pour UNE année
   Interrogation seule : relançable à volonté, ne modifie aucune structure.
   Pour chaque heure (0 à 23) et chaque mois d'août à novembre, on prend tous les quarts d'heure
   et on cherche la puissance en dessous de laquelle on ne descend que 10 % du temps
   (consommation permanente ; les pointes de cuisine ou de recharge n'y pèsent pas).
   Une pompe de 250 W qui tourne aux mêmes heures chaque jour se voit comme une marche d'escalier de 250 W :
   - filtration 24 h sur 24 : marche sur les 24 heures ;
   - 12 h par jour : marche sur 12 heures seulement ; 8 h par jour : sur 8 heures.
   Limite : une heure n'apparaît « avec pompe » que si la pompe y tourne au moins 90 % des jours du mois.
   Cette requête MESURE : elle ne suppose aucun réglage du timer. Les durées de filtration dont on se souvient
   (grosso modo 24 h en été et début septembre, environ 12 h en octobre, environ 8 h en novembre) ne servent
   qu'à vérifier que ce que montre la mesure est plausible, pas à la calibrer.
   Lancer avec @Annee = 2026, puis avec @Annee = 2025.
   ===================================================================== */
USE DB_Elec;
GO
DECLARE @Annee SMALLINT = 2026;

WITH q AS (
    SELECT d.DAT_Mois      AS Mois,
           h.QHE_Heure     AS Heure,
           p.PQU_PuissanceW AS W
    FROM   dbo.T_PuissanceQuart_PQU p
    JOIN   dbo.T_Date_DAT       d ON d.DAT_Id = p.DAT_Id
    JOIN   dbo.T_QuartHeure_QHE h ON h.QHE_Id = p.QHE_Id
    WHERE  d.DAT_Annee = @Annee
      AND  d.DAT_Mois BETWEEN 8 AND 11
), m AS (
    SELECT DISTINCT Mois, Heure,
           PERCENTILE_CONT(0.10) WITHIN GROUP (ORDER BY W) OVER (PARTITION BY Mois, Heure) AS Plancher
    FROM   q
)
SELECT Heure,
       CAST(MAX(CASE WHEN Mois = 8  THEN Plancher END) AS INT) AS AoutW,
       CAST(MAX(CASE WHEN Mois = 9  THEN Plancher END) AS INT) AS SeptembreW,
       CAST(MAX(CASE WHEN Mois = 10 THEN Plancher END) AS INT) AS OctobreW,
       CAST(MAX(CASE WHEN Mois = 11 THEN Plancher END) AS INT) AS NovembreW
FROM   m
GROUP BY Heure
ORDER BY Heure;
GO
