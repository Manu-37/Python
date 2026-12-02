import datetime as dt
import os
import re
import zipfile
from abc import ABC, abstractmethod
from decimal import Decimal, InvalidOperation

from sysclasses.clsLOG import clsLOG


class clsEDF_Fichier(ABC):
    """
    Classe abstraite commune aux cinq fichiers CSV d'un export EDF.

    Une sous-classe = un fichier EDF. Elle sait :
        - se retrouver dans un ZIP (PREFIXE_CSV)              -> depuis_zip()
        - analyser son contenu, sans accès base               -> parser()
        - se charger en base (MERGE) à partir de SQL_*        -> charger()

    Si EDF change le format d'un fichier, seule la sous-classe concernée est modifiée.

    Résultat de parser() :
        self.lues    : nombre de lignes de données lues
        self.lignes  : lignes retenues (tuples, dans l'ordre des colonnes de SQL_INS, sans PA_Id ni FIS_Id)
        self.rejets  : [(ligne brute, motif)] — alimente T_Rejet_REJ
        self.controle: texte de contrôle (JIM_ControleEcart), ou None
    """

    TYPE_DONNEE = None      # 'quart' | 'jour' | 'index' | 'pmax' | 'mensuel'  (T_JournalImport_JIM)
    PREFIXE_CSV = None      # début du nom du CSV dans le ZIP, en minuscules

    # SQL de chargement (table temporaire #Stg + MERGE). None = fichier non chargé (contrôle seul).
    SQL_STG   = None
    SQL_INS   = None
    SQL_MERGE = None

    # Bornes de la dimension T_Date_DAT
    DATE_MIN = dt.date(2023, 1, 1)
    DATE_MAX = dt.date(2035, 12, 31)

    NATURES = {"Réelle": "Réelle", "Recalculée": "Recalculée"}

    RE_DATE  = re.compile(r"^\d\d/\d\d/\d{4}$")
    RE_MOIS  = re.compile(r"^\d\d/\d{4}$")
    RE_ANNEE = re.compile(r"^\d{4}$")
    RE_HEURE = re.compile(r"^\d\d:\d\d:\d\d$")

    def __init__(self, nom_csv: str, texte: str):
        self._log     = clsLOG()
        self.nom_csv  = nom_csv
        self.texte    = texte
        self.lues     = 0
        self.lignes   = []
        self.rejets   = []
        self.controle = None

    # ------------------------------------------------------------------
    # Extraction depuis un ZIP
    # ------------------------------------------------------------------

    @staticmethod
    def decoder(octets: bytes) -> str:
        for encodage in ("utf-8-sig", "cp1252"):
            try:
                return octets.decode(encodage)
            except UnicodeDecodeError:
                continue
        return octets.decode("cp1252", errors="replace")

    @classmethod
    def _membre(cls, zf: zipfile.ZipFile):
        for info in zf.infolist():
            base = os.path.basename(info.filename).lower()
            if base.startswith(cls.PREFIXE_CSV) and base.endswith(".csv"):
                return info
        return None

    @classmethod
    def existe_dans(cls, zf: zipfile.ZipFile) -> bool:
        return cls._membre(zf) is not None

    @classmethod
    def depuis_zip(cls, zf: zipfile.ZipFile):
        """Retourne une instance (texte décodé) ou None si le CSV est absent du ZIP."""
        info = cls._membre(zf)
        if info is None:
            return None
        return cls(os.path.basename(info.filename), cls.decoder(zf.read(info)))

    # ------------------------------------------------------------------
    # À implémenter
    # ------------------------------------------------------------------

    @abstractmethod
    def parser(self) -> None:
        """Remplit lues, lignes, rejets (et controle si le fichier se contrôle seul)."""

    # ------------------------------------------------------------------
    # Périmètre
    # ------------------------------------------------------------------

    def _dates(self) -> list:
        """Dates des lignes retenues (par défaut : première colonne)."""
        return [l[0] for l in self.lignes]

    @property
    def periode(self):
        dates = self._dates()
        return (min(dates), max(dates)) if dates else (None, None)

    # ------------------------------------------------------------------
    # Utilitaires de parsing
    # ------------------------------------------------------------------

    @staticmethod
    def nombre(texte: str) -> Decimal:
        return Decimal(texte.replace("\u00a0", "").replace(" ", "").replace(",", "."))

    @staticmethod
    def date_fr(texte: str) -> dt.date:
        return dt.datetime.strptime(texte, "%d/%m/%Y").date()

    @classmethod
    def dans_dimension(cls, jour: dt.date) -> bool:
        return cls.DATE_MIN <= jour <= cls.DATE_MAX

    # ------------------------------------------------------------------
    # Chargement
    # ------------------------------------------------------------------

    def charger(self, engine, pa_id: int, fis_id: int) -> tuple:
        """
        Charge self.lignes via #Stg puis MERGE. À appeler dans la transaction de l'appelant.
        Retourne (insérées, modifiées). (0, 0) si le fichier n'a pas de SQL de chargement.
        """
        if not self.SQL_MERGE:
            return 0, 0

        engine.execute_non_query("IF OBJECT_ID('tempdb..#Act') IS NULL CREATE TABLE #Act (Act NVARCHAR(10) NOT NULL);")
        engine.execute_non_query("DELETE FROM #Act;")
        engine.execute_non_query("DROP TABLE IF EXISTS #Stg;")
        engine.execute_non_query(self.SQL_STG)
        if self.lignes:
            engine.execute_many(self.SQL_INS, [(pa_id, *l, fis_id) for l in self.lignes])
        engine.execute_non_query(self.SQL_MERGE)
        nb = {r["Act"]: r["N"] for r in engine.execute_select("SELECT Act, COUNT(*) AS N FROM #Act GROUP BY Act;")}
        engine.execute_non_query("DROP TABLE #Stg;")
        return nb.get("INSERT", 0), nb.get("UPDATE", 0)
