from collections import defaultdict

from clsEDF_Fichier import clsEDF_Fichier


class clsEDF_PuissanceMax(clsEDF_Fichier):
    """
    Fichier ma-puissance-max : trois sections (quotidienne, mensuelle, annuelle).
    Table cible : T_PmaxJour_PMJ (section quotidienne uniquement).
    Les sections mensuelle et annuelle ne sont pas chargées : elles servent de contrôle
    sur les valeurs quotidiennes du même fichier (self.controle).
    """

    TYPE_DONNEE = "pmax"
    PREFIXE_CSV = "ma-puissance-max"

    SQL_STG = """CREATE TABLE #Stg (PA_Id INT NOT NULL, DAT_Id DATE NOT NULL, PMJ_PmaxVa INT NOT NULL, FIS_Id INT NOT NULL,
        PRIMARY KEY (PA_Id, DAT_Id));"""
    SQL_INS = "INSERT INTO #Stg (PA_Id, DAT_Id, PMJ_PmaxVa, FIS_Id) VALUES (?, ?, ?, ?);"
    SQL_MERGE = """MERGE dbo.T_PmaxJour_PMJ AS T USING #Stg AS S ON T.PA_Id = S.PA_Id AND T.DAT_Id = S.DAT_Id
        WHEN MATCHED AND T.PMJ_PmaxVa <> S.PMJ_PmaxVa
          THEN UPDATE SET T.PMJ_PmaxVa = S.PMJ_PmaxVa, T.FIS_Id = S.FIS_Id
        WHEN NOT MATCHED BY TARGET
          THEN INSERT (PA_Id, DAT_Id, PMJ_PmaxVa, FIS_Id) VALUES (S.PA_Id, S.DAT_Id, S.PMJ_PmaxVa, S.FIS_Id)
        OUTPUT $action INTO #Act (Act);"""

    def __init__(self, nom_csv, texte):
        super().__init__(nom_csv, texte)
        self.mensuelle = {}     # {(année, mois): VA}
        self.annuelle  = {}     # {année: VA}
        self.nb_ecarts = 0

    def parser(self) -> None:
        """Lignes : (date, puissance max en VA)."""
        section = None
        for brute in self.texte.splitlines():
            t = brute.strip().lower()
            if t == "puissance max quotidienne":
                section = "jour"
            elif t == "puissance max mensuelle":
                section = "mois"
            elif t == "puissance max annuelle":
                section = "annee"
            p = brute.split(";")
            if len(p) < 2:
                continue
            try:
                if section == "jour" and self.RE_DATE.match(p[0]):
                    self.lues += 1
                    jour = self.date_fr(p[0])
                    if self.dans_dimension(jour):
                        self.lignes.append((jour, int(self.nombre(p[1]))))
                    else:
                        self.rejets.append((brute, "date hors dimension"))
                elif section == "mois" and self.RE_MOIS.match(p[0]):
                    m, a = p[0].split("/")
                    self.mensuelle[(int(a), int(m))] = int(self.nombre(p[1]))
                elif section == "annee" and self.RE_ANNEE.match(p[0]):
                    self.annuelle[int(p[0])] = int(self.nombre(p[1]))
            except Exception:
                self.rejets.append((brute, "valeur non numérique"))
        self._controler()

    def _controler(self) -> None:
        """Maximum des valeurs quotidiennes comparé aux sections mensuelle et annuelle."""
        par_mois, par_annee = defaultdict(int), defaultdict(int)
        for jour, va in self.lignes:
            par_mois[(jour.year, jour.month)]  = max(par_mois[(jour.year, jour.month)], va)
            par_annee[jour.year]               = max(par_annee[jour.year], va)
        ecarts = ["%02d/%d %s vs %s" % (m, a, par_mois.get((a, m)), v)
                  for (a, m), v in sorted(self.mensuelle.items()) if par_mois.get((a, m)) != v]
        ecarts += ["%d %s vs %s" % (a, par_annee.get(a), v)
                   for a, v in sorted(self.annuelle.items()) if par_annee.get(a) != v]
        self.nb_ecarts = len(ecarts)
        self.controle = "%d mois et %d années comparés, %d écart(s)%s" % (
            len(self.mensuelle), len(self.annuelle), len(ecarts),
            (" : " + " ; ".join(ecarts[:4])) if ecarts else "")
