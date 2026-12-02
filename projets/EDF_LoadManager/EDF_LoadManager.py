"""
EDF_LoadManager.py

Point d'entrée du chargement des exports EDF dans DB_Elec (SQL Server).
Lancé une fois par jour par le planificateur Windows (ou à la main).

Tâches, dans l'ordre (arrêt à la première erreur) :
    1. telecharger : enregistre le dernier export EDF (ZIP) dans T_FichierSource_FIS
    2. charger     : charge les exports non encore journalisés (upsert, journal, rejets)

Options :
    --tache {telecharger,charger}   ne lancer qu'une tâche
    --forcer                        recharger le dernier export même s'il est déjà journalisé
    --dry-run                       analyse + contrôles d'un ZIP, sans connexion à DB_Elec
    --zip CHEMIN                    ZIP à analyser en dry-run (défaut : dernier export du dossier de téléchargements)

Pas de verrou PID : une seule exécution par jour.
Les alertes passent par clsLOG (mail à partir du niveau critical).
"""

import argparse
import sys
from pathlib import Path

# --------------------------------------------------
# Bootstrap du chemin Python
# Doit être fait AVANT tout import projet
# --------------------------------------------------
_SCRIPT_DIR = Path(__file__).resolve().parent          # .../projets/EDF_LoadManager
_PYTHON_DIR = _SCRIPT_DIR.parent.parent                # .../Python
if str(_PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(_PYTHON_DIR))
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

# --------------------------------------------------
# Imports projet (après ajout au sys.path)
# --------------------------------------------------
from sysclasses.cste_chemins  import init_chemins
from sysclasses.AppBootstrap  import AppBootstrap
from clsEDF_INI               import clsEDF_INI
from clsEDF_Telechargeur      import clsEDF_Telechargeur
from clsEDF_Loader            import clsEDF_Loader

# --------------------------------------------------
# Constantes projet
# --------------------------------------------------
PROJET_NOM = "EDF_LoadManager"
PROJET_VER = "0.1.0"
INI_FILE   = str(_SCRIPT_DIR / "Config" / "EDF_LoadManager.ini")

# Les tâches, dans l'ordre d'exécution. (nom CLI, classe)
TACHES = (
    ("telecharger", clsEDF_Telechargeur),
    ("charger",     clsEDF_Loader),
)


def _lire_arguments():
    ap = argparse.ArgumentParser(description="Charge les exports EDF dans DB_Elec.")
    ap.add_argument("--tache", choices=[nom for nom, _ in TACHES], default=None)
    ap.add_argument("--forcer", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--zip", default=None)
    return ap.parse_args()


def _resoudre_pa(engine, pa_numero: str, log):
    lignes = engine.execute_select("SELECT PA_Id FROM dbo.T_PA_PA WHERE PA_Numero = ?;", (pa_numero,))
    if not lignes:
        log.critical(f"EDF_LoadManager | Point d'accès '{pa_numero}' absent de T_PA_PA.")
        return None
    return lignes[0]["PA_Id"]


def _dry_run(args, params, log) -> bool:
    """Analyse et contrôles d'un ZIP, sans toucher à la base."""
    if args.zip:
        contenu = Path(args.zip).read_bytes()
    else:
        trouve = clsEDF_Telechargeur(None, None, params).trouver_zip()
        if trouve is None:
            return False
        chemin, contenu, _ = trouve
        log.info(f"EDF_LoadManager | dry-run sur {chemin}")
    try:
        clsEDF_Loader(None, None, params).analyser(contenu)
    except Exception as e:
        log.critical(f"EDF_LoadManager | dry-run : export inexploitable : {e}")
        return False
    log.info("EDF_LoadManager | dry-run : aucune écriture.")
    return True


def main():
    # --- Chemins ---
    init_chemins(
        app_dir    = _SCRIPT_DIR,
        projet_nom = PROJET_NOM,
        projet_ver = PROJET_VER
    )
    args = _lire_arguments()
    log  = None

    try:
        # --- Bootstrap framework (incontournable, avant toute logique métier) ---
        bootstrap = AppBootstrap(INI_FILE, clsEDF_INI, mode="console")
        log    = bootstrap.oLog
        params = bootstrap.oIni.edf_params

        log.debug("EDF_LoadManager | Démarrage.")

        if args.dry_run:
            if not _dry_run(args, params, log):
                sys.exit(1)
            return

        # --- Base ELEC : nom et type fournis par la classe-ancre ---
        from db.db_elec.clsElec import clsElec
        from sysclasses.clsDBAManager import clsDBAManager

        engine = clsDBAManager().get_db(clsElec._DB_SYMBOLIC_NAME, db_type=clsElec._DB_TYPE)
        if engine is None:
            log.critical("EDF_LoadManager | Connexion à la base ELEC impossible — fin.")
            sys.exit(1)

        pa_id = _resoudre_pa(engine, params["pa_numero"], log)
        if pa_id is None:
            sys.exit(1)

        # --- Tâches ---
        for nom, classe in TACHES:
            if args.tache and args.tache != nom:
                continue
            log.info(f"EDF_LoadManager | Tâche : {nom}")
            tache = classe(engine, pa_id, params)
            if nom == "charger":
                resultat = tache.executer(forcer=args.forcer)
            else:
                resultat = tache.executer()
            if not resultat["succes"]:
                log.error(f"EDF_LoadManager | Tâche '{nom}' en échec : {resultat.get('erreur')} — arrêt.")
                sys.exit(1)

        log.debug("EDF_LoadManager | Traitement terminé.")

    except RuntimeError:
        # AppBootstrap lève RuntimeError en mode console sur erreur fatale —
        # la notification (log critical ou stderr) a déjà été faite en interne.
        sys.exit(1)

    except SystemExit:
        raise

    except Exception as e:
        # Filet de sécurité — capture toute exception imprévue
        if log:
            log.critical(f"EDF_LoadManager | Exception fatale : {e}")
        else:
            print(f"[ERREUR FATALE] {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
