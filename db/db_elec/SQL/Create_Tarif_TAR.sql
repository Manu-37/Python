/* =====================================================================
   Create_Tarif_TAR.sql — tarifs EDF Tempo (TTC) depuis le 01/08/2023 (couvre le 01/12/2023)
   À lancer APRÈS Create_DB_Elec.sql (T_Abonnement_ABO doit exister). Rejouable.

   Modèle (3 tables, aucune donnée stockée deux fois) :
     T_OptionTarifaire_OPT   référence : code de l'option (TEMPO ; plus tard BASE, HCHP...)
     T_Tarif_TAR             prix du kWh : dépend de (option, date de début). Indépendant de la puissance.
     T_TarifAbonnement_TAB   abonnement mensuel : dépend de (option, puissance, date de début).
   T_Abonnement_ABO (contrat d'un point d'accès) : ABO_OptionTarifaire devient clé étrangère
   vers T_OptionTarifaire_OPT ; l'option et la puissance du contrat désignent la ligne TAB à appliquer
   et la grille TAR de l'option. Une ligne reste valable jusqu'au jour précédant la suivante
   (dates de fin : vues V_Tarif_Periode et V_TarifAbonnement_Periode).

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

/* ---------- 0. Reprise : ancienne version (option + puissance dans T_Tarif_TAR) ---------- */
IF COL_LENGTH(N'dbo.T_Tarif_TAR', N'TAR_OptionTarifaire') IS NOT NULL
BEGIN
    DROP VIEW IF EXISTS dbo.V_Tarif_Periode;
    DROP TABLE dbo.T_Tarif_TAR;       -- les données sont rechargées plus bas
END
GO

/* ---------- 1. Référence : option tarifaire ---------- */
IF OBJECT_ID(N'dbo.T_OptionTarifaire_OPT', N'U') IS NULL
CREATE TABLE dbo.T_OptionTarifaire_OPT (
    OPT_Code     NVARCHAR(40) NOT NULL,     -- même type que ABO_OptionTarifaire
    OPT_Libelle  NVARCHAR(80) NOT NULL,
    CONSTRAINT PK_OPT PRIMARY KEY (OPT_Code)
);
GO

MERGE dbo.T_OptionTarifaire_OPT AS c
USING (VALUES (N'TEMPO', N'EDF Tarif Bleu option Tempo')) AS s (OPT_Code, OPT_Libelle)
ON c.OPT_Code = s.OPT_Code
WHEN MATCHED AND c.OPT_Libelle <> s.OPT_Libelle THEN UPDATE SET OPT_Libelle = s.OPT_Libelle
WHEN NOT MATCHED BY TARGET THEN INSERT (OPT_Code, OPT_Libelle) VALUES (s.OPT_Code, s.OPT_Libelle);
GO

/* ---------- 2. Contrat : ABO_OptionTarifaire -> clé étrangère vers l'option ---------- */
IF NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_ABO_OPT')
    ALTER TABLE dbo.T_Abonnement_ABO ADD CONSTRAINT FK_ABO_OPT
        FOREIGN KEY (ABO_OptionTarifaire) REFERENCES dbo.T_OptionTarifaire_OPT (OPT_Code)
        ON DELETE NO ACTION ON UPDATE NO ACTION;
GO

/* ---------- 3. Prix du kWh (indépendants de la puissance) ---------- */
IF OBJECT_ID(N'dbo.T_Tarif_TAR', N'U') IS NULL
CREATE TABLE dbo.T_Tarif_TAR (
    OPT_Code       NVARCHAR(40)  NOT NULL,
    TAR_DateDebut  DATE          NOT NULL,   -- 1er jour d'application de la grille
    TAR_BleuHcTtc  DECIMAL(7,4)  NOT NULL,   -- € TTC par kWh
    TAR_BleuHpTtc  DECIMAL(7,4)  NOT NULL,
    TAR_BlancHcTtc DECIMAL(7,4)  NOT NULL,
    TAR_BlancHpTtc DECIMAL(7,4)  NOT NULL,
    TAR_RougeHcTtc DECIMAL(7,4)  NOT NULL,
    TAR_RougeHpTtc DECIMAL(7,4)  NOT NULL,
    TAR_Source     NVARCHAR(200) NULL,
    TAR_Commentaire NVARCHAR(200) NULL,
    CONSTRAINT PK_TAR PRIMARY KEY (OPT_Code, TAR_DateDebut),
    CONSTRAINT CST_TAR_Prix CHECK (TAR_BleuHcTtc > 0 AND TAR_BleuHpTtc > 0 AND TAR_BlancHcTtc > 0
        AND TAR_BlancHpTtc > 0 AND TAR_RougeHcTtc > 0 AND TAR_RougeHpTtc > 0),
    CONSTRAINT FK_TAR_OPT FOREIGN KEY (OPT_Code)
        REFERENCES dbo.T_OptionTarifaire_OPT (OPT_Code) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

/* ---------- 4. Abonnement mensuel (dépend de la puissance) ---------- */
IF OBJECT_ID(N'dbo.T_TarifAbonnement_TAB', N'U') IS NULL
CREATE TABLE dbo.T_TarifAbonnement_TAB (
    OPT_Code        NVARCHAR(40)  NOT NULL,
    TAB_PuissanceKva DECIMAL(5,1) NOT NULL,   -- comme ABO_PuissanceSouscriteKva
    TAB_DateDebut   DATE          NOT NULL,
    TAB_MensuelTtc  DECIMAL(6,2)  NOT NULL,   -- € TTC par mois
    TAB_Source      NVARCHAR(200) NULL,
    TAB_Commentaire NVARCHAR(200) NULL,
    CONSTRAINT PK_TAB PRIMARY KEY (OPT_Code, TAB_PuissanceKva, TAB_DateDebut),
    CONSTRAINT CST_TAB_Puissance CHECK (TAB_PuissanceKva > 0),
    CONSTRAINT CST_TAB_Mensuel CHECK (TAB_MensuelTtc > 0),
    CONSTRAINT FK_TAB_OPT FOREIGN KEY (OPT_Code)
        REFERENCES dbo.T_OptionTarifaire_OPT (OPT_Code) ON DELETE NO ACTION ON UPDATE NO ACTION
);
GO

/* ---------- 5. Peuplement : prix du kWh Tempo (6 grilles) ---------- */
MERGE dbo.T_Tarif_TAR AS c
USING (VALUES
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
) AS s (OPT_Code, TAR_DateDebut, TAR_BleuHcTtc, TAR_BleuHpTtc, TAR_BlancHcTtc, TAR_BlancHpTtc,
        TAR_RougeHcTtc, TAR_RougeHpTtc, TAR_Source, TAR_Commentaire)
ON c.OPT_Code = s.OPT_Code AND c.TAR_DateDebut = s.TAR_DateDebut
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
    INSERT (OPT_Code, TAR_DateDebut, TAR_BleuHcTtc, TAR_BleuHpTtc, TAR_BlancHcTtc, TAR_BlancHpTtc,
            TAR_RougeHcTtc, TAR_RougeHpTtc, TAR_Source, TAR_Commentaire)
    VALUES (s.OPT_Code, s.TAR_DateDebut, s.TAR_BleuHcTtc, s.TAR_BleuHpTtc, s.TAR_BlancHcTtc, s.TAR_BlancHpTtc,
            s.TAR_RougeHcTtc, s.TAR_RougeHpTtc, s.TAR_Source, s.TAR_Commentaire);
GO

/* ---------- 6. Peuplement : abonnement Tempo 12 kVA (7 lignes) ---------- */
MERGE dbo.T_TarifAbonnement_TAB AS c
USING (VALUES
  (N'TEMPO', CAST(12.0 AS DECIMAL(5,1)), CAST('2023-08-01' AS DATE), 19.29, N'Grille EDF du 01/08/2023', NULL),
  (N'TEMPO', 12.0, '2024-02-01', 19.44, N'Grille EDF du 01/02/2024', NULL),
  (N'TEMPO', 12.0, '2024-11-01', 19.56, N'Grille EDF du 01/11/2024', N'Seul l''abonnement change ; pas de ligne au 01/08/2024 (décision)'),
  (N'TEMPO', 12.0, '2025-02-01', 20.96, N'picbleu (251,52 €/an)', N'Non confirmé par une grille EDF (Selectra : 261,88 €/an) ; picbleu retenu (décision)'),
  (N'TEMPO', 12.0, '2025-08-01', 23.38, N'picbleu et Selectra (280,56 €/an)', NULL),
  (N'TEMPO', 12.0, '2026-02-01', 23.07, N'Grille EDF du 01/02/2026 (276,84 €/an)', N'Baisse par rapport au 01/08/2025 : décision de justice (à documenter)'),
  (N'TEMPO', 12.0, '2026-08-01', 23.50, N'Grille EDF du 01/08/2026 (282,00 €/an)', N'Appliqué à cette date (décision)')
) AS s (OPT_Code, TAB_PuissanceKva, TAB_DateDebut, TAB_MensuelTtc, TAB_Source, TAB_Commentaire)
ON c.OPT_Code = s.OPT_Code AND c.TAB_PuissanceKva = s.TAB_PuissanceKva AND c.TAB_DateDebut = s.TAB_DateDebut
WHEN MATCHED AND (   c.TAB_MensuelTtc <> s.TAB_MensuelTtc
                  OR ISNULL(c.TAB_Source, N'')      <> ISNULL(s.TAB_Source, N'')
                  OR ISNULL(c.TAB_Commentaire, N'') <> ISNULL(s.TAB_Commentaire, N'')) THEN
    UPDATE SET TAB_MensuelTtc = s.TAB_MensuelTtc, TAB_Source = s.TAB_Source, TAB_Commentaire = s.TAB_Commentaire
WHEN NOT MATCHED BY TARGET THEN
    INSERT (OPT_Code, TAB_PuissanceKva, TAB_DateDebut, TAB_MensuelTtc, TAB_Source, TAB_Commentaire)
    VALUES (s.OPT_Code, s.TAB_PuissanceKva, s.TAB_DateDebut, s.TAB_MensuelTtc, s.TAB_Source, s.TAB_Commentaire);
GO

/* ---------- 7. Vues : période de validité (DateFin = veille de la ligne suivante ; NULL = en cours) ---------- */
CREATE OR ALTER VIEW dbo.V_Tarif_Periode AS
SELECT t.*,
       DATEADD(DAY, -1, LEAD(t.TAR_DateDebut) OVER (PARTITION BY t.OPT_Code ORDER BY t.TAR_DateDebut)) AS TAR_DateFin
FROM dbo.T_Tarif_TAR t;
GO

CREATE OR ALTER VIEW dbo.V_TarifAbonnement_Periode AS
SELECT t.*,
       DATEADD(DAY, -1, LEAD(t.TAB_DateDebut) OVER (
            PARTITION BY t.OPT_Code, t.TAB_PuissanceKva ORDER BY t.TAB_DateDebut)) AS TAB_DateFin
FROM dbo.T_TarifAbonnement_TAB t;
GO

/* ---------- Contrôles : attendu 6 lignes puis 7 lignes, la dernière de chaque série à date de fin NULL ---------- */
SELECT * FROM dbo.V_Tarif_Periode ORDER BY OPT_Code, TAR_DateDebut;
SELECT * FROM dbo.V_TarifAbonnement_Periode ORDER BY OPT_Code, TAB_PuissanceKva, TAB_DateDebut;
GO
