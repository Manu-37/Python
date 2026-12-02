from clsEDF_Fichier import clsEDF_Fichier


class clsEDF_ConsoMois(clsEDF_Fichier):
    """
    Fichier ma-conso-mensuelle : mm/aaaa;kWh;Nature
    Aucune table cible : le fichier ne sert qu'au contrôle de la consommation quotidienne
    (somme des jours d'un mois entièrement couvert) — voir clsEDF_Controles.
    """

    TYPE_DONNEE = "mensuel"
    PREFIXE_CSV = "ma-conso-mensuelle"

    def __init__(self, nom_csv, texte):
        super().__init__(nom_csv, texte)
        self.mensuel = {}        # {(année, mois): kWh} — mois en nature 'Réelle'

    def parser(self) -> None:
        for brute in self.texte.splitlines():
            p = brute.split(";")
            if len(p) >= 3 and self.RE_MOIS.match(p[0]) and p[2].strip() == "Réelle":
                try:
                    m, a = p[0].split("/")
                    self.mensuel[(int(a), int(m))] = self.nombre(p[1])
                except Exception:
                    self.rejets.append((brute, "valeur non numérique"))
        self.lues = len(self.mensuel) + len(self.rejets)

    def _dates(self) -> list:
        return []
