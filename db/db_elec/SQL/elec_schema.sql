/* =====================================================================
   Base « électricité » — schéma elec — SQL Server 2025
   Socle : fichiers sources bruts + faits + dimensions + rejets.
   À exécuter UNE fois sur une base vide (script de création, pas de DROP).

   Conventions
   - Grain de la table de faits de puissance : le QUART D'HEURE (15 min).
   - Les valeurs 30 min historiques sont réparties sur 2 quarts d'heure
     (puissance supposée constante) : donnee_quart_reelle = 0.
     Les vraies mesures 15 min (depuis le 28/10/2026) : donnee_quart_reelle = 1.
     => Toute analyse fine (pointes, variations, percentiles) doit filtrer
        sur donnee_quart_reelle = 1. Les agrégats >= 30 min sont exacts.
   - Horodatage = DÉBUT d'intervalle (hypothèse cohérente avec 00:00..23:30
     par jour dans le fichier ; à confirmer sur les premières lignes chargées).
   - ts_utc = clé technique unique (résout l'heure doublée de l'automne),
     ts_local = heure telle que lue dans le fichier. Le calcul de ts_utc se
     fait dans le chargeur (le fichier ne donne pas de décalage UTC ;
     fichier en ordre décroissant => lève l'ambiguïté du changement d'heure).
   - Règle d'upsert des chargeurs : une ligne « Recalculée » est remplacée par
     une ligne « Réelle » ; on ne dégrade jamais Réelle -> Recalculée.
     Idem donnee_quart_reelle : 0 -> 1 autorisé, jamais 1 -> 0.
   - Non chargés comme données : conso mensuelle et puissance max annuelle
     (agrégats dérivés) ; ils servent de CONTRÔLE de réconciliation
     (résultat dans import_log.controle_ecart).
   ===================================================================== */
SET NOCOUNT ON;
GO

IF SCHEMA_ID(N'elec') IS NULL EXEC (N'CREATE SCHEMA elec AUTHORIZATION dbo;');
GO

/* ---------- 1. Fichiers sources (un ZIP par téléchargement, max 1 par jour) ---------- */
CREATE TABLE elec.fichier_source (
    fichier_id          INT IDENTITY(1,1)  NOT NULL
        CONSTRAINT PK_fichier_source PRIMARY KEY,
    date_telechargement DATE               NOT NULL
        CONSTRAINT UQ_fichier_source_date UNIQUE,
    nom_fichier         NVARCHAR(260)      NOT NULL,
    taille_octets       BIGINT             NOT NULL,
    sha256              BINARY(32)         NOT NULL,   -- calculé par le chargeur
    contenu             VARBINARY(MAX)     NOT NULL,   -- le ZIP tel que reçu
    date_import         DATETIME2(0)       NOT NULL
        CONSTRAINT DF_fichier_source_import DEFAULT SYSUTCDATETIME()
);
CREATE INDEX IX_fichier_source_sha256 ON elec.fichier_source (sha256);
GO

/* ---------- 2. Journal d'import (un enregistrement par CSV du ZIP) ---------- */
CREATE TABLE elec.import_log (
    import_id        INT IDENTITY(1,1) NOT NULL CONSTRAINT PK_import_log PRIMARY KEY,
    fichier_id       INT               NOT NULL
        CONSTRAINT FK_import_log_fichier REFERENCES elec.fichier_source (fichier_id),
    nom_csv          NVARCHAR(260)     NOT NULL,
    type_donnee      VARCHAR(10)       NOT NULL
        CONSTRAINT CK_import_log_type CHECK (type_donnee IN ('quart','jour','index','pmax','mensuel')),
    lignes_lues      INT               NOT NULL,
    lignes_chargees  INT               NOT NULL,
    lignes_rejetees  INT               NOT NULL,
    periode_debut    DATE              NULL,
    periode_fin      DATE              NULL,
    controle_ecart   NVARCHAR(400)     NULL,
    date_import      DATETIME2(0)      NOT NULL
        CONSTRAINT DF_import_log_date DEFAULT SYSUTCDATETIME()
);
GO

/* ---------- 3. Rejets (rien n'est supprimé en silence) ---------- */
CREATE TABLE elec.rejet (
    rejet_id    BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_rejet PRIMARY KEY,
    fichier_id  INT                  NOT NULL
        CONSTRAINT FK_rejet_fichier REFERENCES elec.fichier_source (fichier_id),
    nom_csv     NVARCHAR(260)        NOT NULL,
    ligne_brute NVARCHAR(1000)       NOT NULL,
    motif       NVARCHAR(200)        NOT NULL   -- ex. 'hors grille', 'doublon', 'valeur non numérique'
);
GO

/* ---------- 4. Dimensions ---------- */
CREATE TABLE elec.dim_date (
    date_id          DATE        NOT NULL CONSTRAINT PK_dim_date PRIMARY KEY,
    annee            SMALLINT    NOT NULL,
    mois             TINYINT     NOT NULL,
    jour             TINYINT     NOT NULL,
    jour_semaine_iso TINYINT     NOT NULL,   -- 1 = lundi ... 7 = dimanche
    est_weekend      BIT         NOT NULL
    -- à enrichir plus tard : couleur Tempo, jour férié, saison...
);
GO

CREATE TABLE elec.dim_quart_heure (
    quart_id      TINYINT NOT NULL CONSTRAINT PK_dim_quart PRIMARY KEY,  -- 0..95
    heure         TINYINT NOT NULL,
    minute        TINYINT NOT NULL,
    demi_heure_id TINYINT NOT NULL                                       -- 0..47
);
GO

INSERT INTO elec.dim_date (date_id, annee, mois, jour, jour_semaine_iso, est_weekend)
SELECT d.date_id, YEAR(d.date_id), MONTH(d.date_id), DAY(d.date_id), w.n,
       CASE WHEN w.n >= 6 THEN 1 ELSE 0 END
FROM (SELECT DATEADD(DAY, CAST(value AS INT), CAST('2023-01-01' AS DATE)) AS date_id
      FROM GENERATE_SERIES(0, 4747)) AS d                 -- 2023-01-01 .. 2035-12-31
CROSS APPLY (SELECT DATEDIFF(DAY, '19000101', d.date_id) % 7 + 1 AS n) AS w;  -- 1900-01-01 = lundi
GO

INSERT INTO elec.dim_quart_heure (quart_id, heure, minute, demi_heure_id)
SELECT CAST(value AS TINYINT), CAST(value / 4 AS TINYINT),
       CAST((value % 4) * 15 AS TINYINT), CAST(value / 2 AS TINYINT)
FROM GENERATE_SERIES(0, 95);
GO

/* ---------- 5. Fait : puissance moyenne au quart d'heure ---------- */
CREATE TABLE elec.fait_puissance_quart (
    ts_utc              DATETIME2(0)  NOT NULL
        CONSTRAINT PK_fait_puissance_quart PRIMARY KEY CLUSTERED,
    ts_local            DATETIME2(0)  NOT NULL,
    date_locale         DATE          NOT NULL
        CONSTRAINT FK_fpq_date  REFERENCES elec.dim_date (date_id),
    quart_local         TINYINT       NOT NULL
        CONSTRAINT FK_fpq_quart REFERENCES elec.dim_quart_heure (quart_id),
    puissance_w         INT           NOT NULL
        CONSTRAINT CK_fpq_puissance CHECK (puissance_w >= 0),
    donnee_quart_reelle BIT           NOT NULL,   -- 1 = vraie mesure 15 min ; 0 = répartie depuis une demi-heure
    nature              NVARCHAR(12)  NOT NULL
        CONSTRAINT CK_fpq_nature CHECK (nature IN (N'Réelle', N'Recalculée')),
    fichier_id          INT           NOT NULL
        CONSTRAINT FK_fpq_fichier REFERENCES elec.fichier_source (fichier_id),
    energie_kwh AS (CAST(puissance_w AS DECIMAL(12,5)) / 4000) PERSISTED   -- W x 0,25 h / 1000
);
CREATE INDEX IX_fpq_date ON elec.fait_puissance_quart (date_locale)
    INCLUDE (quart_local, puissance_w, donnee_quart_reelle);
GO

/* ---------- 6. Faits journaliers ---------- */
CREATE TABLE elec.fait_conso_jour (
    date_locale DATE          NOT NULL CONSTRAINT PK_fait_conso_jour PRIMARY KEY
        CONSTRAINT FK_fcj_date REFERENCES elec.dim_date (date_id),
    conso_kwh   DECIMAL(9,3)  NOT NULL,
    nature      NVARCHAR(12)  NOT NULL
        CONSTRAINT CK_fcj_nature CHECK (nature IN (N'Réelle', N'Recalculée')),
    fichier_id  INT           NOT NULL
        CONSTRAINT FK_fcj_fichier REFERENCES elec.fichier_source (fichier_id)
);
GO

CREATE TABLE elec.fait_index_jour (
    date_releve DATE          NOT NULL CONSTRAINT PK_fait_index_jour PRIMARY KEY
        CONSTRAINT FK_fij_date REFERENCES elec.dim_date (date_id),
    type_index  NVARCHAR(60)  NOT NULL,
    hc_bleu     INT           NOT NULL,
    hp_bleu     INT           NOT NULL,
    hc_blanc    INT           NOT NULL,
    hp_blanc    INT           NOT NULL,
    hc_rouge    INT           NOT NULL,
    hp_rouge    INT           NOT NULL,
    fichier_id  INT           NOT NULL
        CONSTRAINT FK_fij_fichier REFERENCES elec.fichier_source (fichier_id)
);
GO

CREATE TABLE elec.fait_pmax_jour (
    date_locale DATE  NOT NULL CONSTRAINT PK_fait_pmax_jour PRIMARY KEY
        CONSTRAINT FK_fpm_date REFERENCES elec.dim_date (date_id),
    pmax_va     INT   NOT NULL,     -- puissance apparente (VA), pas comparable aux W moyens
    fichier_id  INT   NOT NULL
        CONSTRAINT FK_fpm_fichier REFERENCES elec.fichier_source (fichier_id)
);
GO

/* ---------- 7. Vues ---------- */

-- Demi-heure canonique : exacte sur tout l'historique (agrégation des 2 quarts d'heure).
CREATE VIEW elec.v_puissance_demi_heure
AS
SELECT  c.ts_utc_demi,
        MIN(f.ts_local)                        AS ts_local_demi,
        MIN(f.date_locale)                     AS date_locale,
        AVG(CAST(f.puissance_w AS DECIMAL(12,2))) AS puissance_moy_w,
        SUM(f.energie_kwh)                     AS energie_kwh,
        MIN(CAST(f.donnee_quart_reelle AS INT)) AS tout_en_quart_reel,
        COUNT(*)                               AS nb_quarts          -- attendu : 2
FROM    elec.fait_puissance_quart AS f
CROSS APPLY (SELECT DATEADD(MINUTE, -(DATEPART(MINUTE, f.ts_utc) % 30), f.ts_utc) AS ts_utc_demi) AS c
GROUP BY c.ts_utc_demi;
GO

-- Consommation journalière déduite des index (index du jour D = relevé de minuit,
-- donc D - (D-1) = consommation du jour D-1). Seulement si les deux jours sont consécutifs.
CREATE VIEW elec.v_conso_jour_depuis_index
AS
WITH t AS (
    SELECT date_releve,
           hc_bleu + hp_bleu + hc_blanc + hp_blanc + hc_rouge + hp_rouge AS total_kwh,
           hc_bleu, hp_bleu, hc_blanc, hp_blanc, hc_rouge, hp_rouge
    FROM   elec.fait_index_jour
), u AS (
    SELECT *,
           LAG(date_releve) OVER (ORDER BY date_releve) AS date_prec,
           LAG(total_kwh)   OVER (ORDER BY date_releve) AS total_prec,
           LAG(hc_bleu)  OVER (ORDER BY date_releve) AS hc_bleu_prec,
           LAG(hp_bleu)  OVER (ORDER BY date_releve) AS hp_bleu_prec,
           LAG(hc_blanc) OVER (ORDER BY date_releve) AS hc_blanc_prec,
           LAG(hp_blanc) OVER (ORDER BY date_releve) AS hp_blanc_prec,
           LAG(hc_rouge) OVER (ORDER BY date_releve) AS hc_rouge_prec,
           LAG(hp_rouge) OVER (ORDER BY date_releve) AS hp_rouge_prec
    FROM t
)
SELECT date_prec                    AS date_conso,
       total_kwh   - total_prec     AS conso_kwh,
       hc_bleu  - hc_bleu_prec      AS hc_bleu_kwh,
       hp_bleu  - hp_bleu_prec      AS hp_bleu_kwh,
       hc_blanc - hc_blanc_prec     AS hc_blanc_kwh,
       hp_blanc - hp_blanc_prec     AS hp_blanc_kwh,
       hc_rouge - hc_rouge_prec     AS hc_rouge_kwh,
       hp_rouge - hp_rouge_prec     AS hp_rouge_kwh
FROM   u
WHERE  date_prec IS NOT NULL
  AND  DATEDIFF(DAY, date_prec, date_releve) = 1;
GO
