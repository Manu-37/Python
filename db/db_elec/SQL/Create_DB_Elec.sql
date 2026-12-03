/* =====================================================================
   DB_Elec — schéma dbo — SQL Server 2025
   Socle : point d'accès + abonnements et tarifs + fichiers sources bruts + faits
           + dimensions + rejets.
   À exécuter UNE fois (script de création, pas de DROP).

   NOMMAGE (camel case, triplets)
   - Objet : préfixe de type + nom (+ triplet pour les tables et les vues)
       DB_ base | S_ schéma (non utilisé : tout est en dbo, à séparer plus tard
       si le besoin se fait sentir) | T_ table | V_ vue | IX_ index | FK_ clé étrangère
       CST_ contrainte (CHECK / UNIQUE, interprétation à confirmer)
       PK_ clé primaire et DF_ valeur par défaut : préfixes PROVISOIRES
   - Colonne de table : <TRIPLET>_<Nom> ; une clé étrangère porte le triplet
     de la table d'origine (ex. PA_Id, FIS_Id, DAT_Id).
   - Colonne de vue : nom de la colonne d'origine tel quel ; une colonne
     calculée porte le triplet de la vue.
   - Triplets : PA (doublet) PointAcces | ABO Abonnement | FIS FichierSource
                JIM JournalImport | REJ Rejet | DAT Date | QHE QuartHeure
                PQU PuissanceQuart | CJO ConsoJour | IJO IndexJour
                PMJ PmaxJour | OPT OptionTarifaire | TAR Tarif (prix du kWh)
                TAB TarifAbonnement | PDH (vue) PuissanceDemiHeure
                CJI (vue) ConsoJourDepuisIndex
   - Index : IX_<colonne(s)> ; FK : FK_<triplet enfant>_<triplet parent>
     (déclarées explicitement, sans CASCADE).
   - Tables de référence : clé primaire = entier auto-incrémenté (<TRIPLET>_Id) ;
     clé fonctionnelle = contrainte UNIQUE SÉPARÉE (CST_<TRIPLET>_<colonnes>, composée si besoin).
     Jamais confondues, sauf dans les tables de liaison.

   POINT D'ACCÈS
   - Toute donnée liée à une consommation (fichiers, faits, abonnements)
     est rattachée à T_PA_PA : plusieurs points de livraison possibles
     (résidence secondaire, étude pour un proche...).
   - PA_Id = clé technique auto-incrémentée ; PA_Numero = identifiant
     fonctionnel du point (unique). Les exports EDF ne contiennent pas
     ce numéro dans leurs lignes : le chargeur le reçoit en paramètre.
   - Les clés primaires des faits incluent donc PA_Id.

   CONVENTIONS DE DONNÉES
   - Grain de T_PuissanceQuart_PQU : le QUART D'HEURE.
     Valeurs 30 min historiques réparties sur 2 quarts d'heure (puissance
     supposée constante) : PQU_DonneeQuartReelle = 0.
     Vraies mesures 15 min (depuis le 28/10/2026) : = 1.
     Toute analyse fine (pointes, variations, percentiles) filtre sur = 1 ;
     les agrégats >= 30 min sont exacts dans les deux cas.
   - Horodatage stocké = DÉBUT d'intervalle. EDF fournit la FIN d'intervalle (00:00:00 =
     minuit de fin de journée) : le chargeur la convertit (constat vérifié sur les index HC/HP).
   - PQU_TsUtc = clé technique (résout l'heure doublée de l'automne) ;
     PQU_TsLocal = heure lue dans le fichier. L'UTC est calculé par le
     chargeur (fichier en ordre décroissant => lève l'ambiguïté).
   - Upsert des chargeurs : « Recalculée » remplacée par « Réelle », jamais
     l'inverse ; PQU_DonneeQuartReelle 0 -> 1 autorisé, jamais 1 -> 0.
   - Conso mensuelle et puissance max annuelle : non chargées (agrégats
     dérivés) ; servent de CONTRÔLE (JIM_ControleEcart).
   - Couleur Tempo : DAT_CouleurTempo = couleur du jour Tempo qui DÉMARRE à 06:00 à cette date (Maj_CouleurTempo.sql).
   ===================================================================== */
SET NOCOUNT ON;
GO

IF DB_ID(N'DB_Elec') IS NULL CREATE DATABASE DB_Elec;   -- collation du serveur par défaut
GO
USE DB_Elec;
GO

/* ---------- 0. Point d'accès / point de livraison ---------- */
CREATE TABLE dbo.T_PA_PA (
    PA_Id      INT IDENTITY(1,1) NOT NULL,
    PA_Numero  VARCHAR(30)       NOT NULL,   -- identifiant fonctionnel du point
    CONSTRAINT PK_PA PRIMARY KEY (PA_Id),
    CONSTRAINT CST_PA_Numero UNIQUE (PA_Numero)
);
GO

/* ---------- 0b. Référence : option tarifaire (Tempo, Base, HC/HP...) ---------- */
CREATE TABLE dbo.T_OptionTarifaire_OPT (
    OPT_Id       INT IDENTITY(1,1) NOT NULL,
    OPT_Code     NVARCHAR(40)      NOT NULL,   -- clé fonctionnelle (ex. TEMPO)
    OPT_Libelle  NVARCHAR(80)      NOT NULL,
    CONSTRAINT PK_OPT PRIMARY KEY (OPT_Id),
    CONSTRAINT CST_OPT_Code UNIQUE (OPT_Code)
);
GO

/* ---------- 0c. Abonnements (historisés : puissance souscrite, option) ---------- */
CREATE TABLE dbo.T_Abonnement_ABO (
    ABO_Id                  INT IDENTITY(1,1) NOT NULL,
    PA_Id                   INT               NOT NULL,
    OPT_Id                  INT               NOT NULL,   -- option tarifaire
    ABO_DateDebut           DATE              NOT NULL,
    ABO_DateFin             DATE              NULL,       -- NULL = abonnement en cours
    ABO_PuissanceSouscriteKva DECIMAL(5,1)    NOT NULL,
    ABO_Commentaire         NVARCHAR(200)     NULL,
    CONSTRAINT PK_ABO PRIMARY KEY (ABO_Id),
    CONSTRAINT CST_ABO_PaDateDebut UNIQUE (PA_Id, ABO_DateDebut),
    CONSTRAINT CST_ABO_Puissance CHECK (ABO_PuissanceSouscriteKva > 0),
    CONSTRAINT CST_ABO_Dates CHECK (ABO_DateFin IS NULL OR ABO_DateFin >= ABO_DateDebut),
    CONSTRAINT FK_ABO_PA FOREIGN KEY (PA_Id)
        REFERENCES dbo.T_PA_PA (PA_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_ABO_OPT FOREIGN KEY (OPT_Id)
        REFERENCES dbo.T_OptionTarifaire_OPT (OPT_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

/* ---------- 0d. Tarifs : prix du kWh (dépendent de l'option et de la date, pas de la puissance) ---------- */
CREATE TABLE dbo.T_Tarif_TAR (
    TAR_Id          INT IDENTITY(1,1) NOT NULL,
    OPT_Id          INT               NOT NULL,
    TAR_DateDebut   DATE              NOT NULL,   -- 1er jour d'application de la grille
    TAR_BleuHcTtc   DECIMAL(7,4)      NOT NULL,   -- € TTC par kWh
    TAR_BleuHpTtc   DECIMAL(7,4)      NOT NULL,
    TAR_BlancHcTtc  DECIMAL(7,4)      NOT NULL,
    TAR_BlancHpTtc  DECIMAL(7,4)      NOT NULL,
    TAR_RougeHcTtc  DECIMAL(7,4)      NOT NULL,
    TAR_RougeHpTtc  DECIMAL(7,4)      NOT NULL,
    TAR_Source      NVARCHAR(200)     NULL,
    TAR_Commentaire NVARCHAR(200)     NULL,
    CONSTRAINT PK_TAR PRIMARY KEY (TAR_Id),
    CONSTRAINT CST_TAR_OptionDateDebut UNIQUE (OPT_Id, TAR_DateDebut),
    CONSTRAINT CST_TAR_Prix CHECK (TAR_BleuHcTtc > 0 AND TAR_BleuHpTtc > 0 AND TAR_BlancHcTtc > 0
        AND TAR_BlancHpTtc > 0 AND TAR_RougeHcTtc > 0 AND TAR_RougeHpTtc > 0),
    CONSTRAINT FK_TAR_OPT FOREIGN KEY (OPT_Id)
        REFERENCES dbo.T_OptionTarifaire_OPT (OPT_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

/* ---------- 0e. Tarifs : abonnement mensuel (dépend de l'option, de la puissance et de la date) ---------- */
CREATE TABLE dbo.T_TarifAbonnement_TAB (
    TAB_Id           INT IDENTITY(1,1) NOT NULL,
    OPT_Id           INT               NOT NULL,
    TAB_PuissanceKva DECIMAL(5,1)      NOT NULL,   -- comme ABO_PuissanceSouscriteKva
    TAB_DateDebut    DATE              NOT NULL,
    TAB_MensuelTtc   DECIMAL(6,2)      NOT NULL,   -- € TTC par mois
    TAB_Source       NVARCHAR(200)     NULL,
    TAB_Commentaire  NVARCHAR(200)     NULL,
    CONSTRAINT PK_TAB PRIMARY KEY (TAB_Id),
    CONSTRAINT CST_TAB_OptionPuissanceDateDebut UNIQUE (OPT_Id, TAB_PuissanceKva, TAB_DateDebut),
    CONSTRAINT CST_TAB_Puissance CHECK (TAB_PuissanceKva > 0),
    CONSTRAINT CST_TAB_Mensuel CHECK (TAB_MensuelTtc > 0),
    CONSTRAINT FK_TAB_OPT FOREIGN KEY (OPT_Id)
        REFERENCES dbo.T_OptionTarifaire_OPT (OPT_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

/* ---------- 1. Fichiers sources (un ZIP par téléchargement et par point, max 1 par jour) ---------- */
CREATE TABLE dbo.T_FichierSource_FIS (
    FIS_Id                 INT IDENTITY(1,1) NOT NULL,
    PA_Id                  INT               NOT NULL,
    FIS_DateTelechargement DATE              NOT NULL,
    FIS_NomFichier         NVARCHAR(260)     NOT NULL,
    FIS_TailleOctets       BIGINT            NOT NULL,
    FIS_Sha256             BINARY(32)        NOT NULL,   -- calculé par le chargeur
    FIS_Contenu            VARBINARY(MAX)    NOT NULL,   -- le ZIP tel que reçu
    FIS_DateImport         DATETIME2(0)      NOT NULL
        CONSTRAINT DF_FIS_DateImport DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_FIS PRIMARY KEY (FIS_Id),
    CONSTRAINT CST_FIS_PaDateTelechargement UNIQUE (PA_Id, FIS_DateTelechargement),
    CONSTRAINT FK_FIS_PA FOREIGN KEY (PA_Id)
        REFERENCES dbo.T_PA_PA (PA_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
CREATE INDEX IX_FIS_Sha256 ON dbo.T_FichierSource_FIS (FIS_Sha256);
GO

/* ---------- 2. Journal d'import (un enregistrement par CSV du ZIP) ---------- */
CREATE TABLE dbo.T_JournalImport_JIM (
    JIM_Id              INT IDENTITY(1,1) NOT NULL,
    FIS_Id              INT               NOT NULL,
    JIM_NomCsv          NVARCHAR(260)     NOT NULL,
    JIM_TypeDonnee      VARCHAR(10)       NOT NULL,
    JIM_LignesLues      INT               NOT NULL,
    JIM_LignesChargees  INT               NOT NULL,
    JIM_LignesRejetees  INT               NOT NULL,
    JIM_PeriodeDebut    DATE              NULL,
    JIM_PeriodeFin      DATE              NULL,
    JIM_ControleEcart   NVARCHAR(400)     NULL,
    JIM_DateImport      DATETIME2(0)      NOT NULL
        CONSTRAINT DF_JIM_DateImport DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_JIM PRIMARY KEY (JIM_Id),
    CONSTRAINT CST_JIM_TypeDonnee CHECK (JIM_TypeDonnee IN ('quart','jour','index','pmax','mensuel')),
    CONSTRAINT FK_JIM_FIS FOREIGN KEY (FIS_Id)
        REFERENCES dbo.T_FichierSource_FIS (FIS_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

/* ---------- 3. Rejets (rien n'est supprimé en silence) ---------- */
CREATE TABLE dbo.T_Rejet_REJ (
    REJ_Id         BIGINT IDENTITY(1,1) NOT NULL,
    FIS_Id         INT                  NOT NULL,
    REJ_NomCsv     NVARCHAR(260)        NOT NULL,
    REJ_LigneBrute NVARCHAR(1000)       NOT NULL,
    REJ_Motif      NVARCHAR(200)        NOT NULL,   -- ex. 'hors grille', 'doublon', 'valeur non numérique'
    CONSTRAINT PK_REJ PRIMARY KEY (REJ_Id),
    CONSTRAINT FK_REJ_FIS FOREIGN KEY (FIS_Id)
        REFERENCES dbo.T_FichierSource_FIS (FIS_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

/* ---------- 4. Dimensions ---------- */
CREATE TABLE dbo.T_Date_DAT (
    DAT_Id             DATE      NOT NULL,   -- la date elle-même sert de clé
    DAT_Annee          SMALLINT  NOT NULL,
    DAT_Semestre       TINYINT   NOT NULL,   -- 1 = janv-juin, 2 = juil-déc
    DAT_Trimestre      TINYINT   NOT NULL,   -- 1 à 4
    DAT_Mois           TINYINT   NOT NULL,
    DAT_Jour           TINYINT   NOT NULL,
    DAT_JourSemaineIso TINYINT   NOT NULL,   -- 1 = lundi ... 7 = dimanche
    DAT_EstWeekend     BIT       NOT NULL,
    DAT_SemaineIso     TINYINT   NOT NULL,   -- 1..53
    DAT_AnneeIso       SMALLINT  NOT NULL,   -- année de la semaine ISO (diffère de DAT_Annee autour du 1er janvier)
    DAT_SemestreTempo  TINYINT   NOT NULL,   -- 1 = 01/04 au 31/10 ; 2 = 01/11 au 31/03
    DAT_SaisonTempo    SMALLINT  NOT NULL,   -- année de début de la saison Tempo (01/09 au 31/08)
    DAT_CouleurTempo   TINYINT   NOT NULL    -- 1 = bleu, 2 = blanc, 3 = rouge, 0 = inconnu
        CONSTRAINT DF_DAT_CouleurTempo DEFAULT 0,
    CONSTRAINT PK_DAT PRIMARY KEY (DAT_Id),
    CONSTRAINT CST_DAT_CouleurTempo CHECK (DAT_CouleurTempo BETWEEN 0 AND 3)
);
GO

CREATE TABLE dbo.T_QuartHeure_QHE (
    QHE_Id           TINYINT NOT NULL,   -- 0..95
    QHE_Heure        TINYINT NOT NULL,
    QHE_Minute       TINYINT NOT NULL,
    QHE_DemiHeureId  TINYINT NOT NULL,   -- 0..47
    CONSTRAINT PK_QHE PRIMARY KEY (QHE_Id)
);
GO

INSERT INTO dbo.T_Date_DAT
       (DAT_Id, DAT_Annee, DAT_Semestre, DAT_Trimestre, DAT_Mois, DAT_Jour,
        DAT_JourSemaineIso, DAT_EstWeekend, DAT_SemaineIso, DAT_AnneeIso,
        DAT_SemestreTempo, DAT_SaisonTempo)
SELECT d.dt,
       YEAR(d.dt),
       (MONTH(d.dt) - 1) / 6 + 1,
       (MONTH(d.dt) - 1) / 3 + 1,
       MONTH(d.dt),
       DAY(d.dt),
       w.n,
       CASE WHEN w.n >= 6 THEN 1 ELSE 0 END,
       DATEPART(ISO_WEEK, d.dt),
       YEAR(DATEADD(DAY, 26 - DATEPART(ISO_WEEK, d.dt), d.dt)),
       CASE WHEN MONTH(d.dt) BETWEEN 4 AND 10 THEN 1 ELSE 2 END,
       CASE WHEN MONTH(d.dt) >= 9 THEN YEAR(d.dt) ELSE YEAR(d.dt) - 1 END
FROM (SELECT DATEADD(DAY, CAST(value AS INT), CAST('2023-01-01' AS DATE)) AS dt
      FROM GENERATE_SERIES(0, 4747)) AS d                      -- 2023-01-01 .. 2035-12-31
CROSS APPLY (SELECT DATEDIFF(DAY, '19000101', d.dt) % 7 + 1 AS n) AS w;   -- 1900-01-01 = lundi
GO

INSERT INTO dbo.T_QuartHeure_QHE (QHE_Id, QHE_Heure, QHE_Minute, QHE_DemiHeureId)
SELECT CAST(value AS TINYINT), CAST(value / 4 AS TINYINT),
       CAST((value % 4) * 15 AS TINYINT), CAST(value / 2 AS TINYINT)
FROM GENERATE_SERIES(0, 95);
GO

/* ---------- 5. Fait : puissance moyenne au quart d'heure ---------- */
CREATE TABLE dbo.T_PuissanceQuart_PQU (
    PA_Id                  INT           NOT NULL,
    PQU_TsUtc              DATETIME2(0)  NOT NULL,
    PQU_TsLocal            DATETIME2(0)  NOT NULL,
    DAT_Id                 DATE          NOT NULL,   -- date locale
    QHE_Id                 TINYINT       NOT NULL,   -- quart d'heure local
    PQU_PuissanceW         INT           NOT NULL,
    PQU_DonneeQuartReelle  BIT           NOT NULL,   -- 1 = vraie mesure 15 min ; 0 = répartie depuis une demi-heure
    PQU_Nature             NVARCHAR(12)  NOT NULL,
    FIS_Id                 INT           NOT NULL,
    PQU_EnergieKwh AS (CAST(PQU_PuissanceW AS DECIMAL(12,5)) / 4000) PERSISTED,   -- W x 0,25 h / 1000
    CONSTRAINT PK_PQU PRIMARY KEY CLUSTERED (PA_Id, PQU_TsUtc),
    CONSTRAINT CST_PQU_PuissanceW CHECK (PQU_PuissanceW >= 0),
    CONSTRAINT CST_PQU_Nature CHECK (PQU_Nature IN (N'Réelle', N'Recalculée')),
    CONSTRAINT FK_PQU_PA FOREIGN KEY (PA_Id)
        REFERENCES dbo.T_PA_PA (PA_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_PQU_DAT FOREIGN KEY (DAT_Id)
        REFERENCES dbo.T_Date_DAT (DAT_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_PQU_QHE FOREIGN KEY (QHE_Id)
        REFERENCES dbo.T_QuartHeure_QHE (QHE_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_PQU_FIS FOREIGN KEY (FIS_Id)
        REFERENCES dbo.T_FichierSource_FIS (FIS_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
CREATE INDEX IX_PQU_PA_Id_DAT_Id ON dbo.T_PuissanceQuart_PQU (PA_Id, DAT_Id)
    INCLUDE (QHE_Id, PQU_PuissanceW, PQU_DonneeQuartReelle);
GO

/* ---------- 6. Faits journaliers ---------- */
CREATE TABLE dbo.T_ConsoJour_CJO (
    PA_Id         INT           NOT NULL,
    DAT_Id        DATE          NOT NULL,
    CJO_ConsoKwh  DECIMAL(9,3)  NOT NULL,
    CJO_Nature    NVARCHAR(12)  NOT NULL,
    FIS_Id        INT           NOT NULL,
    CONSTRAINT PK_CJO PRIMARY KEY (PA_Id, DAT_Id),
    CONSTRAINT CST_CJO_Nature CHECK (CJO_Nature IN (N'Réelle', N'Recalculée')),
    CONSTRAINT FK_CJO_PA FOREIGN KEY (PA_Id)
        REFERENCES dbo.T_PA_PA (PA_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_CJO_DAT FOREIGN KEY (DAT_Id)
        REFERENCES dbo.T_Date_DAT (DAT_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_CJO_FIS FOREIGN KEY (FIS_Id)
        REFERENCES dbo.T_FichierSource_FIS (FIS_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

CREATE TABLE dbo.T_IndexJour_IJO (
    PA_Id         INT           NOT NULL,
    DAT_Id        DATE          NOT NULL,   -- date du relevé (index de minuit)
    IJO_TypeIndex NVARCHAR(60)  NOT NULL,
    IJO_HcBleu    INT           NOT NULL,
    IJO_HpBleu    INT           NOT NULL,
    IJO_HcBlanc   INT           NOT NULL,
    IJO_HpBlanc   INT           NOT NULL,
    IJO_HcRouge   INT           NOT NULL,
    IJO_HpRouge   INT           NOT NULL,
    FIS_Id        INT           NOT NULL,
    CONSTRAINT PK_IJO PRIMARY KEY (PA_Id, DAT_Id),
    CONSTRAINT FK_IJO_PA FOREIGN KEY (PA_Id)
        REFERENCES dbo.T_PA_PA (PA_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_IJO_DAT FOREIGN KEY (DAT_Id)
        REFERENCES dbo.T_Date_DAT (DAT_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_IJO_FIS FOREIGN KEY (FIS_Id)
        REFERENCES dbo.T_FichierSource_FIS (FIS_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

CREATE TABLE dbo.T_PmaxJour_PMJ (
    PA_Id      INT   NOT NULL,
    DAT_Id     DATE  NOT NULL,
    PMJ_PmaxVa INT   NOT NULL,     -- puissance apparente (VA), pas comparable aux W moyens
    FIS_Id     INT   NOT NULL,
    CONSTRAINT PK_PMJ PRIMARY KEY (PA_Id, DAT_Id),
    CONSTRAINT FK_PMJ_PA FOREIGN KEY (PA_Id)
        REFERENCES dbo.T_PA_PA (PA_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_PMJ_DAT FOREIGN KEY (DAT_Id)
        REFERENCES dbo.T_Date_DAT (DAT_Id) ON DELETE NO ACTION ON UPDATE NO ACTION,
    CONSTRAINT FK_PMJ_FIS FOREIGN KEY (FIS_Id)
        REFERENCES dbo.T_FichierSource_FIS (FIS_Id) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

/* ---------- 7. Vues (triplet propre ; colonnes d'origine inchangées, colonnes calculées en <triplet de la vue>_) ---------- */

-- Demi-heure canonique : exacte sur tout l'historique (agrégation des 2 quarts d'heure).
CREATE VIEW dbo.V_PuissanceDemiHeure_PDH
AS
SELECT  f.PA_Id,
        c.PDH_TsUtcDemi,
        MIN(f.PQU_TsLocal)                            AS PDH_TsLocalDemi,
        MIN(f.DAT_Id)                                 AS DAT_Id,
        AVG(CAST(f.PQU_PuissanceW AS DECIMAL(12,2)))  AS PDH_PuissanceMoyW,
        SUM(f.PQU_EnergieKwh)                         AS PDH_EnergieKwh,
        MIN(CAST(f.PQU_DonneeQuartReelle AS INT))     AS PDH_ToutEnQuartReel,
        COUNT(*)                                      AS PDH_NbQuarts          -- attendu : 2
FROM    dbo.T_PuissanceQuart_PQU AS f
CROSS APPLY (SELECT DATEADD(MINUTE, -(DATEPART(MINUTE, f.PQU_TsUtc) % 30), f.PQU_TsUtc) AS PDH_TsUtcDemi) AS c
GROUP BY f.PA_Id, c.PDH_TsUtcDemi;
GO

-- Conso journalière déduite des index : l'index daté D est le relevé de minuit,
-- donc D - (D-1) = consommation du jour D-1. Uniquement si les deux jours sont consécutifs.
CREATE VIEW dbo.V_ConsoJourDepuisIndex_CJI
AS
WITH t AS (
    SELECT PA_Id, DAT_Id,
           IJO_HcBleu + IJO_HpBleu + IJO_HcBlanc + IJO_HpBlanc + IJO_HcRouge + IJO_HpRouge AS TotalKwh,
           IJO_HcBleu, IJO_HpBleu, IJO_HcBlanc, IJO_HpBlanc, IJO_HcRouge, IJO_HpRouge
    FROM   dbo.T_IndexJour_IJO
), u AS (
    SELECT *,
           LAG(DAT_Id)      OVER (PARTITION BY PA_Id ORDER BY DAT_Id) AS DatePrec,
           LAG(TotalKwh)    OVER (PARTITION BY PA_Id ORDER BY DAT_Id) AS TotalPrec,
           LAG(IJO_HcBleu)  OVER (PARTITION BY PA_Id ORDER BY DAT_Id) AS HcBleuPrec,
           LAG(IJO_HpBleu)  OVER (PARTITION BY PA_Id ORDER BY DAT_Id) AS HpBleuPrec,
           LAG(IJO_HcBlanc) OVER (PARTITION BY PA_Id ORDER BY DAT_Id) AS HcBlancPrec,
           LAG(IJO_HpBlanc) OVER (PARTITION BY PA_Id ORDER BY DAT_Id) AS HpBlancPrec,
           LAG(IJO_HcRouge) OVER (PARTITION BY PA_Id ORDER BY DAT_Id) AS HcRougePrec,
           LAG(IJO_HpRouge) OVER (PARTITION BY PA_Id ORDER BY DAT_Id) AS HpRougePrec
    FROM t
)
SELECT PA_Id,
       DatePrec                        AS CJI_DateConso,
       TotalKwh    - TotalPrec         AS CJI_ConsoKwh,
       IJO_HcBleu  - HcBleuPrec        AS CJI_HcBleuKwh,
       IJO_HpBleu  - HpBleuPrec        AS CJI_HpBleuKwh,
       IJO_HcBlanc - HcBlancPrec       AS CJI_HcBlancKwh,
       IJO_HpBlanc - HpBlancPrec       AS CJI_HpBlancKwh,
       IJO_HcRouge - HcRougePrec       AS CJI_HcRougeKwh,
       IJO_HpRouge - HpRougePrec       AS CJI_HpRougeKwh
FROM   u
WHERE  DatePrec IS NOT NULL
  AND  DATEDIFF(DAY, DatePrec, DAT_Id) = 1;
GO
