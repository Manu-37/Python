from clsEDF_Fichier import clsEDF_Fichier


class clsEDF_Index(clsEDF_Fichier):
    """
    Fichier mes-index-elec : date;type d'index;6 compteurs (HC/HP × Bleu/Blanc/Rouge).
    Table cible : T_IndexJour_IJO
    La valeur datée D est la lecture de minuit au début du jour D :
    consommation du jour D = index(D+1) − index(D).
    """

    TYPE_DONNEE = "index"
    PREFIXE_CSV = "mes-index-elec"

    SQL_STG = """CREATE TABLE #Stg (PA_Id INT NOT NULL, DAT_Id DATE NOT NULL, IJO_TypeIndex NVARCHAR(60) NOT NULL,
        IJO_HcBleu INT NOT NULL, IJO_HpBleu INT NOT NULL, IJO_HcBlanc INT NOT NULL, IJO_HpBlanc INT NOT NULL,
        IJO_HcRouge INT NOT NULL, IJO_HpRouge INT NOT NULL, FIS_Id INT NOT NULL, PRIMARY KEY (PA_Id, DAT_Id));"""
    SQL_INS = """INSERT INTO #Stg (PA_Id, DAT_Id, IJO_TypeIndex, IJO_HcBleu, IJO_HpBleu, IJO_HcBlanc, IJO_HpBlanc,
        IJO_HcRouge, IJO_HpRouge, FIS_Id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);"""
    SQL_MERGE = """MERGE dbo.T_IndexJour_IJO AS T USING #Stg AS S ON T.PA_Id = S.PA_Id AND T.DAT_Id = S.DAT_Id
        WHEN MATCHED AND (T.IJO_TypeIndex <> S.IJO_TypeIndex OR T.IJO_HcBleu <> S.IJO_HcBleu
             OR T.IJO_HpBleu <> S.IJO_HpBleu OR T.IJO_HcBlanc <> S.IJO_HcBlanc OR T.IJO_HpBlanc <> S.IJO_HpBlanc
             OR T.IJO_HcRouge <> S.IJO_HcRouge OR T.IJO_HpRouge <> S.IJO_HpRouge)
          THEN UPDATE SET T.IJO_TypeIndex = S.IJO_TypeIndex, T.IJO_HcBleu = S.IJO_HcBleu, T.IJO_HpBleu = S.IJO_HpBleu,
               T.IJO_HcBlanc = S.IJO_HcBlanc, T.IJO_HpBlanc = S.IJO_HpBlanc, T.IJO_HcRouge = S.IJO_HcRouge,
               T.IJO_HpRouge = S.IJO_HpRouge, T.FIS_Id = S.FIS_Id
        WHEN NOT MATCHED BY TARGET
          THEN INSERT (PA_Id, DAT_Id, IJO_TypeIndex, IJO_HcBleu, IJO_HpBleu, IJO_HcBlanc, IJO_HpBlanc,
               IJO_HcRouge, IJO_HpRouge, FIS_Id)
               VALUES (S.PA_Id, S.DAT_Id, S.IJO_TypeIndex, S.IJO_HcBleu, S.IJO_HpBleu, S.IJO_HcBlanc,
               S.IJO_HpBlanc, S.IJO_HcRouge, S.IJO_HpRouge, S.FIS_Id)
        OUTPUT $action INTO #Act (Act);"""

    def parser(self) -> None:
        """Lignes : (date, type_index, hc_bleu, hp_bleu, hc_blanc, hp_blanc, hc_rouge, hp_rouge)."""
        for brute in self.texte.splitlines():
            p = brute.split(";")
            if not self.RE_DATE.match(p[0]) or len(p) < 8:
                continue
            self.lues += 1
            try:
                jour    = self.date_fr(p[0])
                valeurs = [int(self.nombre(x)) for x in p[2:8]]
            except Exception:
                self.rejets.append((brute, "valeur non numérique"))
                continue
            if not self.dans_dimension(jour):
                self.rejets.append((brute, "date hors dimension"))
            else:
                self.lignes.append((jour, p[1].strip(), *valeurs))
