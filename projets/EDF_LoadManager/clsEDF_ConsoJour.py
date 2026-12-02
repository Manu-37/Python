from clsEDF_Fichier import clsEDF_Fichier


class clsEDF_ConsoJour(clsEDF_Fichier):
    """
    Fichier ma-conso-quotidienne : jj/mm/aaaa;kWh;Nature
    Table cible : T_ConsoJour_CJO
    Règle : 'Recalculée' ne remplace jamais 'Réelle' ; 'Réelle' remplace 'Recalculée'.
    """

    TYPE_DONNEE = "jour"
    PREFIXE_CSV = "ma-conso-quotidienne"

    SQL_STG = """CREATE TABLE #Stg (PA_Id INT NOT NULL, DAT_Id DATE NOT NULL, CJO_ConsoKwh DECIMAL(9,3) NOT NULL,
        CJO_Nature NVARCHAR(12) NOT NULL, FIS_Id INT NOT NULL, PRIMARY KEY (PA_Id, DAT_Id));"""
    SQL_INS = "INSERT INTO #Stg (PA_Id, DAT_Id, CJO_ConsoKwh, CJO_Nature, FIS_Id) VALUES (?, ?, ?, ?, ?);"
    SQL_MERGE = """MERGE dbo.T_ConsoJour_CJO AS T USING #Stg AS S ON T.PA_Id = S.PA_Id AND T.DAT_Id = S.DAT_Id
        WHEN MATCHED AND NOT (T.CJO_Nature = N'Réelle' AND S.CJO_Nature = N'Recalculée')
             AND (T.CJO_ConsoKwh <> S.CJO_ConsoKwh OR T.CJO_Nature <> S.CJO_Nature)
          THEN UPDATE SET T.CJO_ConsoKwh = S.CJO_ConsoKwh, T.CJO_Nature = S.CJO_Nature, T.FIS_Id = S.FIS_Id
        WHEN NOT MATCHED BY TARGET
          THEN INSERT (PA_Id, DAT_Id, CJO_ConsoKwh, CJO_Nature, FIS_Id)
               VALUES (S.PA_Id, S.DAT_Id, S.CJO_ConsoKwh, S.CJO_Nature, S.FIS_Id)
        OUTPUT $action INTO #Act (Act);"""

    def __init__(self, nom_csv, texte):
        super().__init__(nom_csv, texte)
        self.conso_par_jour = {}      # {date: kWh} — utilisé par clsEDF_Controles

    def parser(self) -> None:
        """Lignes : (date, kWh, nature)."""
        for brute in self.texte.splitlines():
            p = brute.split(";")
            if not self.RE_DATE.match(p[0]) or len(p) < 3:
                continue
            self.lues += 1
            nature = self.NATURES.get(p[2].strip())
            try:
                kwh  = self.nombre(p[1])
                jour = self.date_fr(p[0])
            except Exception:
                self.rejets.append((brute, "valeur non numérique"))
                continue
            if nature is None:
                self.rejets.append((brute, "nature inconnue"))
            elif not self.dans_dimension(jour):
                self.rejets.append((brute, "date hors dimension"))
            else:
                self.lignes.append((jour, kwh, nature))
        self.conso_par_jour = {j: k for j, k, _ in self.lignes}
