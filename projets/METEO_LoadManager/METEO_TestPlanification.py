"""
METEO_TestPlanification.py — test hors ligne (sans base ni réseau) de la logique de rattrapage
et du décodage de la réponse Open-Meteo.
"""
import datetime as dt
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
_PYTHON_DIR = _SCRIPT_DIR.parent.parent
for p in (_PYTHON_DIR, _SCRIPT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from clsMETEO_Loader     import clsMETEO_Loader
from clsMETEO_OpenMeteo  import clsMETEO_OpenMeteo
from clsMETEO_Recap      import clsMETEO_Recap

D = dt.date
plan = clsMETEO_Loader.planifier
AUJ  = D(2026, 12, 3)
nb_ko = 0


def verifier(titre, obtenu, attendu):
    global nb_ko
    ok = obtenu == attendu
    nb_ko += 0 if ok else 1
    print(("OK  " if ok else "KO  ") + titre)
    if not ok:
        print("    obtenu :", obtenu, "\n    attendu:", attendu)


# 1. Base vide : tout l'historique, par tranches de 366 jours, puis les prévisions jusqu'à hier
f = plan(AUJ, None, D(2016, 1, 1), 6)
verifier("premier chargement : début", f[0], ("archive", D(2016, 1, 1), D(2016, 12, 31)))
verifier("premier chargement : fin archive", f[-2], ("archive", f[-2][1], D(2026, 11, 27)))
verifier("premier chargement : prévisions", f[-1], ("previsions", D(2026, 11, 28), D(2026, 12, 2)))
verifier("premier chargement : tranches contiguës",
         all(f[i + 1][1] == f[i][2] + dt.timedelta(days=1) for i in range(len(f) - 1)), True)

# 2. Exécution quotidienne : la dernière heure définitive est celle du 26/11 23:00
f = plan(AUJ, dt.datetime(2026, 11, 26, 23), D(2016, 1, 1), 6)
verifier("quotidien", f, [("archive", D(2026, 11, 26), D(2026, 11, 27)),
                          ("previsions", D(2026, 11, 28), D(2026, 12, 2))])

# 3. Même jour, deuxième exécution (rien de nouveau côté archive) : idempotent
f = plan(AUJ, dt.datetime(2026, 11, 27, 23), D(2016, 1, 1), 6)
verifier("relance le même jour", f, [("archive", D(2026, 11, 27), D(2026, 11, 27)),
                                     ("previsions", D(2026, 11, 28), D(2026, 12, 2))])

# 4. Vacances de trois semaines : le trou est comblé
f = plan(AUJ, dt.datetime(2026, 11, 5, 23), D(2016, 1, 1), 6)
verifier("trois semaines d'absence", f, [("archive", D(2026, 11, 5), D(2026, 11, 27)),
                                         ("previsions", D(2026, 11, 28), D(2026, 12, 2))])

# 5. Forçage depuis une date
f = plan(AUJ, dt.datetime(2026, 11, 26, 23), D(2016, 1, 1), 6, depuis=D(2026, 1, 1))
verifier("--depuis 2026-01-01", f[0], ("archive", D(2026, 1, 1), D(2026, 11, 27)))

# 6. --depuis très récent : uniquement des prévisions
f = plan(AUJ, dt.datetime(2026, 11, 26, 23), D(2016, 1, 1), 6, depuis=D(2026, 12, 1))
verifier("--depuis récent", f, [("previsions", D(2026, 12, 1), D(2026, 12, 2))])

# 7. Jamais d'heure future : la dernière fenêtre s'arrête à hier
verifier("pas de futur", all(w[2] <= AUJ - dt.timedelta(days=1) for w in plan(AUJ, None, D(2016, 1, 1), 6)), True)

# 8. Décodage de la réponse API (valeur manquante incluse)
rep = '{"hourly":{"time":["2026-11-30T22:00","2026-11-30T23:00","2026-12-01T00:00"],"temperature_2m":[4.3,null,-0.5]}}'
verifier("décodage API", clsMETEO_OpenMeteo.decoder(rep),
         [(dt.datetime(2026, 11, 30, 22), 4.3), (dt.datetime(2026, 11, 30, 23), None), (dt.datetime(2026, 12, 1), -0.5)])

# 9. Heure locale : changements d'heure 2026
from zoneinfo import ZoneInfo
P = ZoneInfo("Europe/Paris")
vl = clsMETEO_Loader.vers_local
verifier("local hiver", vl(dt.datetime(2026, 1, 15, 10), P), (dt.datetime(2026, 1, 15, 11), D(2026, 1, 15)))
verifier("local été", vl(dt.datetime(2026, 7, 15, 10), P), (dt.datetime(2026, 7, 15, 12), D(2026, 7, 15)))
verifier("passage à minuit local", vl(dt.datetime(2026, 12, 2, 23), P), (dt.datetime(2026, 12, 3, 0), D(2026, 12, 3)))
verifier("retour heure d'hiver : 2 heures UTC -> même heure locale",
         vl(dt.datetime(2026, 10, 25, 0), P)[0] == vl(dt.datetime(2026, 10, 25, 1), P)[0] == dt.datetime(2026, 10, 25, 2), True)
verifier("jour d'été = 23 heures locales",
         len({vl(dt.datetime(2026, 3, 28, 23) + dt.timedelta(hours=h), P)[0] for h in range(24)
              if vl(dt.datetime(2026, 3, 28, 23) + dt.timedelta(hours=h), P)[1] == D(2026, 3, 29)}), 23)

# 10. Mail récapitulatif : causes probables et composition
cp = clsMETEO_Recap.cause_probable
verifier("cause : quota", "Quota" in cp("RuntimeError", "Open-Meteo : HTTP 429 Too Many Requests"), True)
verifier("cause : réseau", "Réseau" in cp("RuntimeError", "Open-Meteo injoignable après 4 tentatives : timed out"), True)
verifier("cause : base", "DB_Meteo injoignable" in cp("OperationalError", "[08001] Login timeout expired"), True)
verifier("cause : tzdata", "tzdata" in cp("ZoneInfoNotFoundError", "No time zone found with key Europe/Paris"), True)
res_ok = {"succes": True, "erreur": None, "type_erreur": None, "stats": {"inserees": 24, "modifiees": 24, "sans_valeur": 0, "hors_plage": 0},
          "fenetres": [{"mode": "archive", "debut": D(2026, 11, 28), "fin": D(2026, 11, 29), "recues": 48, "inserees": 0, "modifiees": 24, "sans_valeur": 0}],
          "derniere_definitive_avant": dt.datetime(2026, 11, 28, 23), "derniere_donnee": dt.datetime.utcnow() - dt.timedelta(hours=14)}
prm = {"station_code": "VEIGNE", "alerte_age_jours": 3}
sj, co = clsMETEO_Recap.composer(res_ok, prm, dt.datetime(2026, 12, 5, 10, 0), 11.7)
verifier("recap OK : sujet", sj, "[METEO] OK — 24 ajoutées, 24 modifiées")
verifier("recap OK : corps", "TERMINÉ NORMALEMENT" in co and "Lignes modifiées" in co, True)
res_ko = dict(res_ok, succes=False, erreur="Open-Meteo : HTTP 503 Service Unavailable", type_erreur="RuntimeError")
sj, co = clsMETEO_Recap.composer(res_ko, prm, dt.datetime(2026, 12, 5, 10, 0), 3.0)
verifier("recap KO : sujet", sj.startswith("[METEO] ÉCHEC"), True)
verifier("recap KO : cause", "Cause probable" in co and "5xx" in co, True)

print("\n" + ("TOUT EST OK" if nb_ko == 0 else f"{nb_ko} test(s) en échec"))
sys.exit(1 if nb_ko else 0)
