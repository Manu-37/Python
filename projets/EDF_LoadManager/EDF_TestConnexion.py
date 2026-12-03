"""
EDF_TestConnexion.py

Test de connexion à la base ELEC (SQL Server) via le framework, et de la classe clsSQL_MSSQL.
Ne modifie aucune donnée : la seule écriture est une table temporaire, annulée à la fin.

Étapes :
    1. Connexion (AppBootstrap + clsDBAManager.get_db)            -> moteur choisi, tunnel éventuel
    2. Identité de la session (base par défaut, login, version)   -> execute_select sans paramètre
    3. Lecture de T_PA_PA                                         -> execute_select
    4. Lecture avec paramètre '?'                                 -> placeholder
    5. Schémas et relations                                       -> list_schemas / list_relations
    6. Métadonnées de T_PA_PA                                     -> get_table_metadata
    7. Table temporaire + execute_many (types du chargeur)        -> fast_executemany, rollback

Usage :  python EDF_TestConnexion.py
Les résultats sont écrits avec log.always() : visibles quel que soit le niveau de log du .ini.
Le .ini n'a pas besoin de pa_numero pour ce test.
"""

import datetime as dt
import sys
from decimal import Decimal
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
_PYTHON_DIR = _SCRIPT_DIR.parent.parent
for _p in (_PYTHON_DIR, _SCRIPT_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from sysclasses.cste_chemins  import init_chemins
from sysclasses.AppBootstrap  import AppBootstrap
from clsEDF_INI               import clsEDF_INI

PROJET_NOM = "EDF_LoadManager"
PROJET_VER = "0.1.0"
INI_FILE   = str(_SCRIPT_DIR / "Config" / "EDF_LoadManager.ini")

# Repli si l'import de clsElec échoue (chemin du package à vérifier)
DB_NOM_DEFAUT  = "ELEC"
DB_TYPE_DEFAUT = "MSSQL"


class _Test:
    """Exécute les étapes une par une : un échec n'empêche pas les suivantes."""

    def __init__(self, log):
        self.log     = log
        self.engine  = None
        self.resumee = []

    def etape(self, nom, fonction):
        self.log.always(f"--- {nom}")
        try:
            fonction()
            self.resumee.append((nom, True, ""))
            self.log.always(f"    OK")
        except Exception as e:
            self.resumee.append((nom, False, str(e)))
            self.log.always(f"    ÉCHEC : {type(e).__name__} : {e}")

    # ------------------------------------------------------------------

    def connexion(self):
        try:
            from db.db_elec.clsElec import clsElec
            nom, type_db = clsElec._DB_SYMBOLIC_NAME, clsElec._DB_TYPE
            self.log.always(f"    constantes lues dans clsElec : nom={nom} type={type_db}")
        except Exception as e:
            nom, type_db = DB_NOM_DEFAUT, DB_TYPE_DEFAUT
            self.log.always(f"    import de clsElec impossible ({e}) — repli : nom={nom} type={type_db}")

        from sysclasses.clsDBAManager import clsDBAManager
        self.engine = clsDBAManager().get_db(nom, db_type=type_db)
        if self.engine is None:
            raise RuntimeError("get_db a retourné None (voir les messages d'erreur ci-dessus).")
        self.log.always(f"    moteur : {type(self.engine).__name__}")
        tunnel = getattr(self.engine, "_ssh_tunnel", None)
        self.log.always(f"    tunnel SSH : {'oui' if tunnel else 'non (connexion directe)'}")

    def identite(self):
        r = self.engine.execute_select(
            "SELECT DB_NAME() AS base, @@SERVERNAME AS serveur, SUSER_SNAME() AS login_sql, "
            "CAST(SERVERPROPERTY('ProductVersion') AS NVARCHAR(50)) AS version_sql;")[0]
        for k, v in r.items():
            self.log.always(f"    {k:12s} = {v}")
        if str(r["base"]).lower() != "db_elec":
            raise RuntimeError(f"Base par défaut = {r['base']} (attendu : DB_Elec).")

    def lire_pa(self):
        lignes = self.engine.execute_select("SELECT PA_Id, PA_Numero FROM dbo.T_PA_PA ORDER BY PA_Id;")
        self.log.always(f"    {len(lignes)} enregistrement(s) dans T_PA_PA")
        for l in lignes:
            self.log.always(f"    PA_Id={l['PA_Id']}  PA_Numero={l['PA_Numero']}")

    def lire_param(self):
        r = self.engine.execute_select(
            f"SELECT COUNT(*) AS n FROM dbo.T_PA_PA WHERE PA_Id >= {self.engine.placeholder};", (1,))
        self.log.always(f"    placeholder = '{self.engine.placeholder}', lignes avec PA_Id >= 1 : {r[0]['n']}")

    def schemas(self):
        self.log.always(f"    schémas : {self.engine.list_schemas()}")
        rel = self.engine.list_relations("dbo")
        self.log.always(f"    dbo : {len(rel)} relation(s)")
        for r in rel:
            self.log.always(f"      {r['rel_type']:5s} {r['rel_nom']}")

    def metadonnees(self):
        meta = self.engine.get_table_metadata("dbo", "T_PA_PA")
        for c in meta.rows if hasattr(meta, "rows") else []:
            self.log.always(
                f"    {c['name']:12s} {c['db_type']:10s} -> {c['canonical_type']} "
                f"pk={c['is_pk']} identity={c['is_identity']} nullable={c['nullable']} max={c['max_length']}")
        if not hasattr(meta, "rows"):
            self.log.always(f"    objet retourné : {meta!r} (attribut 'rows' non exposé par clsTableMetadata)")

    def execute_many(self):
        """Mêmes types que le chargeur : INT, DATE, DECIMAL, DATETIME2, BIT, TINYINT, NVARCHAR."""
        e = self.engine
        e.begin()
        try:
            e.execute_non_query(
                "CREATE TABLE #TestMany (i INT, d DATE, k DECIMAL(9,3), t DATETIME2(0), b BIT, q TINYINT, n NVARCHAR(12));")
            lignes = [
                (1, dt.date(2026, 11, 30), Decimal("12.345"), dt.datetime(2026, 11, 30, 23, 15), 1, 95, "Réelle"),
                (2, dt.date(2026, 12, 1),  Decimal("0.000"),  dt.datetime(2026, 12, 1, 0, 0),   0, 0,  "Recalculée"),
                (3, dt.date(2026, 12, 2),  Decimal("1234.5"), dt.datetime(2026, 12, 2, 12, 30), 1, 48, "Réelle"),
            ]
            n = e.execute_many("INSERT INTO #TestMany VALUES (?, ?, ?, ?, ?, ?, ?);", lignes)
            r = e.execute_select("SELECT COUNT(*) AS n, SUM(k) AS somme, MIN(n) AS min_n FROM #TestMany;")[0]
            self.log.always(f"    {n} lignes envoyées, relues : n={r['n']} somme_k={r['somme']} min_n={r['min_n']}")
            if r["n"] != 3 or r["somme"] != Decimal("1246.845"):
                raise RuntimeError(f"Relecture inattendue : {r}")
        finally:
            e.rollback()
            self.log.always("    rollback effectué (table temporaire annulée)")

    # ------------------------------------------------------------------

    def bilan(self) -> bool:
        self.log.always("=== BILAN")
        for nom, ok, err in self.resumee:
            self.log.always(f"    {'OK   ' if ok else 'ÉCHEC'}  {nom}{'' if ok else ' — ' + err}")
        return all(ok for _, ok, _ in self.resumee)


def main():
    init_chemins(app_dir=_SCRIPT_DIR, projet_nom=PROJET_NOM, projet_ver=PROJET_VER)
    try:
        bootstrap = AppBootstrap(INI_FILE, clsEDF_INI, mode="console")
    except RuntimeError:
        sys.exit(1)      # notification déjà faite par AppBootstrap
    log = bootstrap.oLog

    t = _Test(log)
    t.etape("1. Connexion à la base ELEC", t.connexion)
    if t.engine is not None:
        t.etape("2. Identité de la session",              t.identite)
        t.etape("3. Lecture de T_PA_PA",                  t.lire_pa)
        t.etape("4. Lecture avec paramètre",              t.lire_param)
        t.etape("5. Schémas et relations",                t.schemas)
        t.etape("6. Métadonnées de T_PA_PA",              t.metadonnees)
        t.etape("7. Table temporaire + execute_many",     t.execute_many)

    ok = t.bilan()
    try:
        from sysclasses.clsDBAManager import clsDBAManager
        clsDBAManager().close_all()
    except Exception:
        pass
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
