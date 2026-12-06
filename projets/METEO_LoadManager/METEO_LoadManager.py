"""
METEO_LoadManager.py

Point d'entrée du chargement des températures horaires (Open-Meteo) dans DB_Meteo (SQL Server).
Lancé une fois par jour par le planificateur Windows (ou à la main).

L'exécution est un RATTRAPAGE : elle repart de la dernière donnée définitive en base.
PC éteint pendant des jours -> le trou est comblé à la première exécution suivante.
Premier lancement sur une base vide -> chargement de tout l'historique (debut_historique de l'ini).

Options :
    --depuis AAAA-MM-JJ   ignore la reprise automatique et recharge à partir de cette date (UTC)
    --dry-run             affiche les fenêtres qui seraient chargées, sans appel API ni écriture
                          (lit tout de même la base pour connaître la dernière donnée)

Pas de verrou PID. Les alertes passent par clsLOG (mail à partir du niveau critical).
"""

import argparse
import datetime as dt
import sys
import time
from pathlib import Path

# --------------------------------------------------
# Bootstrap du chemin Python (AVANT tout import projet)
# --------------------------------------------------
_SCRIPT_DIR = Path(__file__).resolve().parent          # .../projets/METEO_LoadManager
_PYTHON_DIR = _SCRIPT_DIR.parent.parent                # .../Python
if str(_PYTHON_DIR) not in sys.path:
    sys.path.insert(0, str(_PYTHON_DIR))
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from sysclasses.cste_chemins import init_chemins
from sysclasses.AppBootstrap import AppBootstrap
from clsMETEO_INI            import clsMETEO_INI
from clsMETEO_Loader         import clsMETEO_Loader
from clsMETEO_Recap          import clsMETEO_Recap

PROJET_NOM = "METEO_LoadManager"
PROJET_VER = "0.1.0"
INI_FILE   = str(_SCRIPT_DIR / "Config" / "METEO_LoadManager.ini")


def _lire_arguments():
    ap = argparse.ArgumentParser(description="Charge les températures horaires dans DB_Meteo.")
    ap.add_argument("--depuis", type=dt.date.fromisoformat, default=None, help="AAAA-MM-JJ")
    ap.add_argument("--dry-run", action="store_true")
    return ap.parse_args()


def _envoyer_recap(bootstrap, log, params, resultat, debut, duree_s):
    """Mail récapitulatif de l'exécution (PROD uniquement, jamais bloquant)."""
    if not params["recap_mail"]:
        return
    if bootstrap.oIni.env_params.get("type", "").upper() != "PROD":
        log.debug("METEO_LoadManager | Mail récapitulatif non envoyé (environnement différent de PROD).")
        return
    try:
        sujet, corps = clsMETEO_Recap.composer(resultat, params, debut, duree_s)
        from sysclasses.clsEmailManager import clsEmailManager
        clsEmailManager().envoyer(profil=params["email_profil_recap"], sujet=sujet, corps=corps)
        log.info("METEO_LoadManager | Mail récapitulatif envoyé.")
    except Exception as e:
        log.warning(f"METEO_LoadManager | Mail récapitulatif non envoyé : {e}")


def main():
    init_chemins(app_dir=_SCRIPT_DIR, projet_nom=PROJET_NOM, projet_ver=PROJET_VER)
    args = _lire_arguments()
    log  = None

    try:
        bootstrap = AppBootstrap(INI_FILE, clsMETEO_INI, mode="console")
        log    = bootstrap.oLog
        params = bootstrap.oIni.meteo_params

        log.debug("METEO_LoadManager | Démarrage.")

        # --- Base METEO : nom et type fournis par la classe-ancre ---
        from db.db_meteo.clsMeteo import clsMeteo
        from sysclasses.clsDBAManager import clsDBAManager

        engine = clsDBAManager().get_db(clsMeteo._DB_SYMBOLIC_NAME, db_type=clsMeteo._DB_TYPE)
        if engine is None:
            log.critical("METEO_LoadManager | Connexion à la base METEO impossible — fin.")
            sys.exit(1)

        debut_exec = dt.datetime.now()
        t0 = time.monotonic()
        resultat = clsMETEO_Loader(engine, params).executer(depuis=args.depuis, dry_run=args.dry_run)
        if not args.dry_run:
            _envoyer_recap(bootstrap, log, params, resultat, debut_exec, time.monotonic() - t0)
        if not resultat["succes"]:
            log.error(f"METEO_LoadManager | Chargement en échec : {resultat.get('erreur')}")
            sys.exit(1)

        log.debug("METEO_LoadManager | Traitement terminé.")

    except RuntimeError:
        sys.exit(1)
    except SystemExit:
        raise
    except Exception as e:
        if log:
            log.critical(f"METEO_LoadManager | Exception fatale : {e}")
        else:
            print(f"[ERREUR FATALE] {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
