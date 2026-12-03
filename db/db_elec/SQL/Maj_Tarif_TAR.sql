/* =====================================================================
   Maj_Tarif_TAR.sql — migration vers le modèle tarifs + peuplement Tempo (TTC) depuis le 01/08/2023.
   Pour une base DÉJÀ créée avec l'ancien Create_DB_Elec.sql (T_Abonnement_ABO.ABO_OptionTarifaire en texte).
   Une base neuve créée avec le nouveau Create_DB_Elec.sql n'a besoin que du peuplement (étapes 5 à 7).
   Rejouable.

   Modèle (aucune donnée stockée deux fois) :
     T_OptionTarifaire_OPT  référence : OPT_Id (identity) + OPT_Code (UNIQUE) + libellé
     T_Abonnement_ABO       contrat d'un point d'accès : OPT_Id remplace le texte ABO_OptionTarifaire
     T_Tarif_TAR            prix du kWh : dépend de (option, date de début) — pas de la puissance
     T_TarifAbonnement_TAB  abonnement mensuel : dépend de (option, puissance, date de début)
   Une ligne reste valable jusqu'au jour précédant la suivante (vues V_TarifPeriode_TPE, V_TarifAbonnementPeriode_TAP).

   Décisions de l'utilisateur (02/12/2026) :
     - 01/02/2025 : abonnement retenu = picbleu (251,52 €/an = 20,96 €/mois) ;
     - 01/08/2024 : aucun changement (ni kWh, ni abonnement) : pas de ligne ;
     - 01/11/2024 : seul l'abonnement change (kWh identiques) : ligne TAB uniquement ;
     - 01/08/2025 -> 01/02/2026 : baisse de l'abonnement (23,38 -> 23,07) retenue telle quelle ;
     - 01/08/2026 : appliqué à cette date ; Rouge HP du 01/02/2024 : 0,7562.
   ===================================================================== */
SET NOCOUNT ON;
GO
USE DB_Elec;
GO

/* ---------- 1. Nettoyage : anciennes vues et anciennes versions (sans OPT_Id) des tables de tarifs ---------- */
DROP VIEW IF EXISTS dbo.V_Tarif_Periode;
DROP VIEW IF EXISTS dbo.V_TarifAbonnement_Periode;
GO
IF OBJECT_ID(N'dbo.T_TarifAbonnement_TAB', N'U') IS NOT NULL AND COL_LENGTH(N'dbo.T_TarifAbonnement_TAB', N'OPT_Id') IS NULL
    DROP TABLE dbo.T_TarifAbonnement_TAB;          -- données rechargées plus bas
IF OBJECT_ID(N'dbo.T_Tarif_TAR', N'U') IS NOT NULL AND COL_LENGTH(N'dbo.T_Tarif_TAR', N'OPT_Id') IS NULL
    DROP TABLE dbo.T_Tarif_TAR;                    -- idem
IF OBJECT_ID(N'dbo.T_OptionTarifaire_OPT', N'U') IS NOT NULL AND COL_LENGTH(N'dbo.T_OptionTarifaire_OPT', N'OPT_Id') IS NULL
BEGIN
    IF EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_ABO_OPT')
        ALTER TABLE dbo.T_Abonnement_ABO DROP CONSTRAINT FK_ABO_OPT;
    DROP TABLE dbo.T_OptionTarifaire_OPT;          -- ancienne version (code comme clé primaire)
END
GO

/* ---------- 2. Référence : option tarifaire ---------- */
IF OBJECT_ID(N'dbo.T_OptionTarifaire_OPT', N'U') IS NULL
CREATE TABLE dbo.T_OptionTarifaire_OPT (
    OPT_Id       INT IDENTITY(1,1) NOT NULL,
    OPT_Code     NVARCHAR(40)      NOT NULL,   -- clé fonctionnelle (ex. TEMPO)
    OPT_Libelle  NVARCHAR(80)      NOT NULL,
    CONSTRAINT PK_OPT PRIMARY KEY (OPT_Id),
    CONSTRAINT CST_OPT_Code UNIQUE (OPT_Code)
);
GO

MERGE dbo.T_OptionTarifaire_OPT AS c
USING (VALUES (N'TEMPO', N'EDF Tarif Bleu option Tempo')) AS s (OPT_Code, OPT_Libelle)
ON c.OPT_Code = s.OPT_Code
WHEN MATCHED AND c.OPT_Libelle <> s.OPT_Libelle THEN UPDATE SET OPT_Libelle = s.OPT_Libelle
WHEN NOT MATCHED BY TARGET THEN INSERT (OPT_Code, OPT_Libelle) VALUES (s.OPT_Code, s.OPT_Libelle);
GO

/* ---------- 3. Abonnement : ABO_OptionTarifaire (texte) -> OPT_Id (clé étrangère) ---------- */
IF COL_LENGTH(N'dbo.T_Abonnement_ABO', N'OPT_Id') IS NULL
    ALTER TABLE dbo.T_Abonnement_ABO ADD OPT_Id INT NULL;
GO

IF COL_LENGTH(N'dbo.T_Abonnement_ABO', N'ABO_OptionTarifaire') IS NOT NULL
BEGIN
    -- SQL dynamique : la colonne disparaît à la fin du bloc, le script reste rejouable.
    EXEC sp_executesql N'UPDATE a SET a.OPT_Id = o.OPT_Id
            FROM dbo.T_Abonnement_ABO a
            JOIN dbo.T_OptionTarifaire_OPT o ON o.OPT_Code = a.ABO_OptionTarifaire
            WHERE a.OPT_Id IS NULL';
    IF EXISTS (SELECT 1 FROM dbo.T_Abonnement_ABO WHERE OPT_Id IS NULL)
        THROW 50001, N'T_Abonnement_ABO : une option tarifaire est absente de T_OptionTarifaire_OPT. Ajouter l''option puis relancer ; rien n''a été supprimé.', 1;
    ALTER TABLE dbo.T_Abonnement_ABO ALTER COLUMN OPT_Id INT NOT NULL;
    EXEC sp_executesql N'ALTER TABLE dbo.T_Abonnement_ABO DROP COLUMN ABO_OptionTarifaire';
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_ABO_OPT')
    ALTER TABLE dbo.T_Abonnement_ABO ADD CONSTRAINT FK_ABO_OPT
        FOREIGN KEY (OPT_Id) REFERENCES dbo.T_OptionTarifaire_OPT (OPT_Id)
        ON DELETE NO ACTION ON UPDATE NO ACTION;
GO

/* ---------- 4. Tables de tarifs ---------- */
IF OBJECT_ID(N'dbo.T_Tarif_TAR', N'U') IS NULL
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

IF OBJECT_ID(N'dbo.T_TarifAbonnement_TAB', N'U') IS NULL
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

/* ---------- 5. Peuplement : prix du kWh Tempo (6 grilles) ---------- */
MERGE dbo.T_Tarif_TAR AS c
USING (
  SELECT o.OPT_Id, v.*
  FROM (VALUES
    (N'TEMPO', CAST('2023-08-01' AS DATE), 0.1056, 0.1369, 0.1246, 0.1654, 0.1328, 0.7324,
       N'Grille EDF du 01/08/2023', NULL),
    (N'TEMPO', '2024-02-01', 0.1296, 0.1609, 0.1486, 0.1894, 0.1568, 0.7562,
       N'Grille EDF du 01/02/2024', N'Rouge HP 0,7562 (un site donnait 0,7564) ; valable jusqu''au 31/01/2025'),
    (N'TEMPO', '2025-02-01', 0.1288, 0.1552, 0.1447, 0.1792, 0.1518, 0.6586,
       N'picbleu et Selectra', NULL),
    (N'TEMPO', '2025-08-01', 0.1232, 0.1494, 0.1391, 0.1730, 0.1460, 0.6468,
       N'picbleu et Selectra', NULL),
    (N'TEMPO', '2026-02-01', 0.1325, 0.1612, 0.1499, 0.1871, 0.1575, 0.7060,
       N'Grille EDF du 01/02/2026', NULL),
    (N'TEMPO', '2026-08-01', 0.1356, 0.1654, 0.1536, 0.1921, 0.1615, 0.7295,
       N'Grille EDF du 01/08/2026', N'Page EDF : nouvelles souscriptions ; appliqué à cette date (décision)')
  ) AS v (OPT_Code, TAR_DateDebut, TAR_BleuHcTtc, TAR_BleuHpTtc, TAR_BlancHcTtc, TAR_BlancHpTtc,
          TAR_RougeHcTtc, TAR_RougeHpTtc, TAR_Source, TAR_Commentaire)
  JOIN dbo.T_OptionTarifaire_OPT o ON o.OPT_Code = v.OPT_Code
) AS s
ON c.OPT_Id = s.OPT_Id AND c.TAR_DateDebut = s.TAR_DateDebut
WHEN MATCHED AND (   c.TAR_BleuHcTtc  <> s.TAR_BleuHcTtc  OR c.TAR_BleuHpTtc  <> s.TAR_BleuHpTtc
                  OR c.TAR_BlancHcTtc <> s.TAR_BlancHcTtc OR c.TAR_BlancHpTtc <> s.TAR_BlancHpTtc
                  OR c.TAR_RougeHcTtc <> s.TAR_RougeHcTtc OR c.TAR_RougeHpTtc <> s.TAR_RougeHpTtc
                  OR ISNULL(c.TAR_Source, N'')      <> ISNULL(s.TAR_Source, N'')
                  OR ISNULL(c.TAR_Commentaire, N'') <> ISNULL(s.TAR_Commentaire, N'')) THEN
    UPDATE SET TAR_BleuHcTtc = s.TAR_BleuHcTtc,   TAR_BleuHpTtc = s.TAR_BleuHpTtc,
               TAR_BlancHcTtc = s.TAR_BlancHcTtc, TAR_BlancHpTtc = s.TAR_BlancHpTtc,
               TAR_RougeHcTtc = s.TAR_RougeHcTtc, TAR_RougeHpTtc = s.TAR_RougeHpTtc,
               TAR_Source = s.TAR_Source, TAR_Commentaire = s.TAR_Commentaire
WHEN NOT MATCHED BY TARGET THEN
    INSERT (OPT_Id, TAR_DateDebut, TAR_BleuHcTtc, TAR_BleuHpTtc, TAR_BlancHcTtc, TAR_BlancHpTtc,
            TAR_RougeHcTtc, TAR_RougeHpTtc, TAR_Source, TAR_Commentaire)
    VALUES (s.OPT_Id, s.TAR_DateDebut, s.TAR_BleuHcTtc, s.TAR_BleuHpTtc, s.TAR_BlancHcTtc, s.TAR_BlancHpTtc,
            s.TAR_RougeHcTtc, s.TAR_RougeHpTtc, s.TAR_Source, s.TAR_Commentaire);
GO

/* ---------- 6. Peuplement : abonnement Tempo 12 kVA (7 lignes) ---------- */
MERGE dbo.T_TarifAbonnement_TAB AS c
USING (
  SELECT o.OPT_Id, v.*
  FROM (VALUES
    (N'TEMPO', CAST(12.0 AS DECIMAL(5,1)), CAST('2023-08-01' AS DATE), 19.29, N'Grille EDF du 01/08/2023', NULL),
    (N'TEMPO', 12.0, '2024-02-01', 19.44, N'Grille EDF du 01/02/2024', NULL),
    (N'TEMPO', 12.0, '2024-11-01', 19.56, N'Grille EDF du 01/11/2024', N'Seul l''abonnement change ; pas de ligne au 01/08/2024 (décision)'),
    (N'TEMPO', 12.0, '2025-02-01', 20.96, N'picbleu (251,52 €/an)', N'Non confirmé par une grille EDF (Selectra : 261,88 €/an) ; picbleu retenu (décision)'),
    (N'TEMPO', 12.0, '2025-08-01', 23.38, N'picbleu et Selectra (280,56 €/an)', NULL),
    (N'TEMPO', 12.0, '2026-02-01', 23.07, N'Grille EDF du 01/02/2026 (276,84 €/an)', N'Baisse par rapport au 01/08/2025 : décision de justice (à documenter)'),
    (N'TEMPO', 12.0, '2026-08-01', 23.50, N'Grille EDF du 01/08/2026 (282,00 €/an)', N'Appliqué à cette date (décision)')
  ) AS v (OPT_Code, TAB_PuissanceKva, TAB_DateDebut, TAB_MensuelTtc, TAB_Source, TAB_Commentaire)
  JOIN dbo.T_OptionTarifaire_OPT o ON o.OPT_Code = v.OPT_Code
) AS s
ON c.OPT_Id = s.OPT_Id AND c.TAB_PuissanceKva = s.TAB_PuissanceKva AND c.TAB_DateDebut = s.TAB_DateDebut
WHEN MATCHED AND (   c.TAB_MensuelTtc <> s.TAB_MensuelTtc
                  OR ISNULL(c.TAB_Source, N'')      <> ISNULL(s.TAB_Source, N'')
                  OR ISNULL(c.TAB_Commentaire, N'') <> ISNULL(s.TAB_Commentaire, N'')) THEN
    UPDATE SET TAB_MensuelTtc = s.TAB_MensuelTtc, TAB_Source = s.TAB_Source, TAB_Commentaire = s.TAB_Commentaire
WHEN NOT MATCHED BY TARGET THEN
    INSERT (OPT_Id, TAB_PuissanceKva, TAB_DateDebut, TAB_MensuelTtc, TAB_Source, TAB_Commentaire)
    VALUES (s.OPT_Id, s.TAB_PuissanceKva, s.TAB_DateDebut, s.TAB_MensuelTtc, s.TAB_Source, s.TAB_Commentaire);
GO

/* ---------- 7. Vues : période de validité (DateFin = veille de la ligne suivante ; NULL = en cours) ---------- */
CREATE OR ALTER VIEW dbo.V_TarifPeriode_TPE AS
SELECT t.*,
       DATEADD(DAY, -1, LEAD(t.TAR_DateDebut) OVER (PARTITION BY t.OPT_Id ORDER BY t.TAR_DateDebut)) AS TPE_DateFin
FROM dbo.T_Tarif_TAR t;
GO

CREATE OR ALTER VIEW dbo.V_TarifAbonnementPeriode_TAP AS
SELECT t.*,
       DATEADD(DAY, -1, LEAD(t.TAB_DateDebut) OVER (
            PARTITION BY t.OPT_Id, t.TAB_PuissanceKva ORDER BY t.TAB_DateDebut)) AS TAP_DateFin
FROM dbo.T_TarifAbonnement_TAB t;
GO

/* ---------- Contrôles : attendu 6 lignes, 7 lignes, puis les abonnements avec leur option ---------- */
SELECT o.OPT_Code, v.* FROM dbo.V_TarifPeriode_TPE v JOIN dbo.T_OptionTarifaire_OPT o ON o.OPT_Id = v.OPT_Id ORDER BY o.OPT_Code, v.TAR_DateDebut;
SELECT o.OPT_Code, v.* FROM dbo.V_TarifAbonnementPeriode_TAP v JOIN dbo.T_OptionTarifaire_OPT o ON o.OPT_Id = v.OPT_Id ORDER BY o.OPT_Code, v.TAB_PuissanceKva, v.TAB_DateDebut;
SELECT a.ABO_Id, a.PA_Id, o.OPT_Code, a.ABO_PuissanceSouscriteKva, a.ABO_DateDebut, a.ABO_DateFin
FROM dbo.T_Abonnement_ABO a JOIN dbo.T_OptionTarifaire_OPT o ON o.OPT_Id = a.OPT_Id;
GO
