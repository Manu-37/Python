import datetime as dt
from zoneinfo import ZoneInfo

from clsEDF_Fichier import clsEDF_Fichier

FUSEAU = ZoneInfo("Europe/Paris")
UTC    = dt.timezone.utc


class clsEDF_Puissance(clsEDF_Fichier):
    """
    Fichier mes-puissances-atteintes-30min : puissance moyenne par intervalle (30 puis 15 min).
    Table cible : T_PuissanceQuart_PQU (grain : le quart d'heure).

    Constats sur les exports réels :
      - chaque bloc est une date ; ses lignes sont en ordre DÉCROISSANT ;
      - l'horodatage est la FIN de l'intervalle ; 00:00:00 désigne minuit de fin de journée
        (24:00), listé en tête de bloc. Vérifié par régression des index HC/HP ;
      - le pas (30 ou 15 min) est déduit de chaque bloc (étiquettes :15 / :45) ;
      - heure doublée d'automne : les étiquettes 02:00 et 02:30 apparaissent deux fois ; en ordre
        chronologique la première est en heure d'été (UTC+2), la seconde en heure d'hiver ;
      - points hors grille (secondes non nulles, minutes hors quart d'heure) : rejetés.

    Valeurs 30 min : réparties sur 2 quarts d'heure (puissance supposée constante),
    PQU_DonneeQuartReelle = 0. Vraies mesures 15 min : = 1.
    Horodatage stocké = DÉBUT d'intervalle.
    """

    TYPE_DONNEE = "quart"
    PREFIXE_CSV = "mes-puissances-atteintes-30min"

    SQL_STG = """CREATE TABLE #Stg (PA_Id INT NOT NULL, PQU_TsUtc DATETIME2(0) NOT NULL, PQU_TsLocal DATETIME2(0) NOT NULL,
        DAT_Id DATE NOT NULL, QHE_Id TINYINT NOT NULL, PQU_PuissanceW INT NOT NULL, PQU_DonneeQuartReelle BIT NOT NULL,
        PQU_Nature NVARCHAR(12) NOT NULL, FIS_Id INT NOT NULL, PRIMARY KEY (PA_Id, PQU_TsUtc));"""
    SQL_INS = """INSERT INTO #Stg (PA_Id, PQU_TsUtc, PQU_TsLocal, DAT_Id, QHE_Id, PQU_PuissanceW, PQU_DonneeQuartReelle,
        PQU_Nature, FIS_Id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);"""
    SQL_MERGE = """MERGE dbo.T_PuissanceQuart_PQU AS T USING #Stg AS S ON T.PA_Id = S.PA_Id AND T.PQU_TsUtc = S.PQU_TsUtc
        WHEN MATCHED AND NOT (T.PQU_DonneeQuartReelle = 1 AND S.PQU_DonneeQuartReelle = 0)
             AND NOT (T.PQU_Nature = N'Réelle' AND S.PQU_Nature = N'Recalculée')
             AND (T.PQU_PuissanceW <> S.PQU_PuissanceW OR T.PQU_DonneeQuartReelle <> S.PQU_DonneeQuartReelle
                  OR T.PQU_Nature <> S.PQU_Nature)
          THEN UPDATE SET T.PQU_PuissanceW = S.PQU_PuissanceW, T.PQU_DonneeQuartReelle = S.PQU_DonneeQuartReelle,
               T.PQU_Nature = S.PQU_Nature, T.FIS_Id = S.FIS_Id
        WHEN NOT MATCHED BY TARGET
          THEN INSERT (PA_Id, PQU_TsUtc, PQU_TsLocal, DAT_Id, QHE_Id, PQU_PuissanceW, PQU_DonneeQuartReelle,
               PQU_Nature, FIS_Id)
               VALUES (S.PA_Id, S.PQU_TsUtc, S.PQU_TsLocal, S.DAT_Id, S.QHE_Id, S.PQU_PuissanceW,
               S.PQU_DonneeQuartReelle, S.PQU_Nature, S.FIS_Id)
        OUTPUT $action INTO #Act (Act);"""

    def __init__(self, nom_csv, texte):
        super().__init__(nom_csv, texte)
        self.pas_par_jour = {}      # {date de bloc: 15 | 30}
        self.nb_blocs     = 0

    @property
    def jours_pas_15(self) -> list:
        return sorted(j for j, p in self.pas_par_jour.items() if p == 15)

    def _dates(self) -> list:
        return [l[2] for l in self.lignes]

    @staticmethod
    def _vers_utc(local_naif: dt.datetime, precedent):
        """Heure locale (naïve) -> UTC. En cas d'heure doublée, la première occurrence
        chronologique est en heure d'été ; on prend la seconde si la première ne fait pas avancer."""
        candidat = local_naif.replace(tzinfo=FUSEAU, fold=0).astimezone(UTC)
        if precedent is not None and candidat <= precedent:
            candidat = local_naif.replace(tzinfo=FUSEAU, fold=1).astimezone(UTC)
        return candidat

    def parser(self) -> None:
        """
        Lignes : (ts_utc, ts_local, date_locale, quart_id, puissance_w, quart_reel 0/1, nature).

        Le jour d'un point n'est PAS déduit de l'en-tête de bloc seul : en ordre chronologique
        (inverse du fichier), le jour avance d'un cran quand l'heure retombe de plus de 2 h
        (passage de 23:45 à 00:00). Les blocs au pas de 15 min se terminent ainsi par 00:00 et
        00:15 du jour SUIVANT ; ce décalage par rapport aux blocs au pas de 30 min est sans effet
        sur les horodatages reconstitués.
        """
        blocs, courant = [], None
        for brute in self.texte.splitlines():
            p = brute.split(";")
            if self.RE_DATE.match(p[0]):
                courant = self.date_fr(p[0])
                blocs.append((courant, []))
            elif self.RE_HEURE.match(p[0]) and courant is not None:
                blocs[-1][1].append((brute, p[0], p[1] if len(p) > 1 else "", p[2].strip() if len(p) > 2 else ""))
        self.nb_blocs = len(blocs)

        vus = set()
        valides_par_jour = {}
        for jour, lignes in blocs:                         # passe 1 : validation et pas de chaque bloc
            valides = []
            for brute, heure, valeur, nature_txt in lignes:
                self.lues += 1
                etiquette = "%s %s" % (jour.strftime("%d/%m/%Y"), brute)
                hh, mm, ss = (int(x) for x in heure.split(":"))
                if ss != 0 or mm % 15 != 0 or hh > 23:
                    self.rejets.append((etiquette, "hors grille"))
                    continue
                nature = self.NATURES.get(nature_txt)
                if nature is None:
                    self.rejets.append((etiquette, "nature inconnue"))
                    continue
                try:
                    w = int(round(self.nombre(valeur)))
                except Exception:
                    self.rejets.append((etiquette, "valeur absente ou non numérique"))
                    continue
                if w < 0:
                    self.rejets.append((etiquette, "valeur négative"))
                    continue
                valides.append((etiquette, hh, mm, w, nature))
            if valides:
                valides_par_jour[jour] = valides
                quarts = sum(1 for _, _, mm, _, _ in valides if mm in (15, 45))
                self.pas_par_jour[jour] = 15 if quarts >= 0.25 * len(valides) else 30

        for jour, valides in valides_par_jour.items():     # passe 2 : horodatage exact
            pas_bloc = self.pas_par_jour[jour]
            valides = list(reversed(valides))              # fichier décroissant -> ordre chronologique
            jour_courant, t_prec, precedent = jour, None, None
            for etiquette, hh, mm, w, nature in valides:
                t = hh * 60 + mm
                if t_prec is not None and t < t_prec - 120:
                    jour_courant += dt.timedelta(days=1)
                t_prec = t
                pas = pas_bloc
                if pas_bloc == 30 and mm in (15, 45):
                    # point isolé sur la grille 15 min dans un bloc au pas de 30 min : légitime seulement
                    # s'il ouvre l'ère 15 min (juste après minuit, bloc suivant au pas de 15 min)
                    if jour_courant > jour and self.pas_par_jour.get(jour + dt.timedelta(days=1)) == 15:
                        pas = 15
                    else:
                        self.rejets.append((etiquette, "hors grille"))
                        continue
                fin_utc = self._vers_utc(dt.datetime.combine(jour_courant, dt.time(hh, mm)), precedent)
                precedent = fin_utc
                if pas == 15:
                    quarts = [(fin_utc - dt.timedelta(minutes=15), 1)]
                else:
                    quarts = [(fin_utc - dt.timedelta(minutes=30), 0), (fin_utc - dt.timedelta(minutes=15), 0)]
                for debut_utc, reel in quarts:
                    local = debut_utc.astimezone(FUSEAU).replace(tzinfo=None)
                    if not self.dans_dimension(local.date()):
                        self.rejets.append((etiquette, "date hors dimension"))
                        continue
                    cle = debut_utc.replace(tzinfo=None)
                    if cle in vus:
                        self.rejets.append((etiquette, "doublon"))
                        continue
                    vus.add(cle)
                    self.lignes.append((cle, local, local.date(),
                                        (local.hour * 60 + local.minute) // 15, w, reel, nature))
