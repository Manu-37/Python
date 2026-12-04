import datetime as dt
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from sysclasses.clsLOG import clsLOG


class clsMETEO_OpenMeteo:
    """
    Client Open-Meteo (températures horaires à 2 m), sans dépendance externe (urllib).

    Deux points d'accès :
        "archive"    : réanalyse ERA5 / ERA5-Land, ~5 jours de retard  -> valeurs DÉFINITIVES
        "previsions" : meilleure estimation récente (analyses), jusqu'à 92 jours en arrière
                       -> valeurs PROVISOIRES

    L'heure est demandée en UTC (timezone=GMT) : l'heure retournée est le DÉBUT de l'heure.
    Open-Meteo : usage gratuit non commercial, citation de la source recommandée (open-meteo.com).
    """

    URLS = {
        "archive":    "https://archive-api.open-meteo.com/v1/archive",
        "previsions": "https://api.open-meteo.com/v1/forecast",
    }

    def __init__(self, params: dict):
        self._log    = clsLOG()
        self._params = params

    def lire(self, mode: str, latitude: float, longitude: float, debut: dt.date, fin: dt.date) -> list:
        """
        Retourne [(datetime UTC naïf, température °C ou None)] pour debut..fin inclus.
        Lève RuntimeError si l'API reste en échec après les tentatives.
        """
        q = urllib.parse.urlencode({
            "latitude":   f"{latitude:.5f}",
            "longitude":  f"{longitude:.5f}",
            "hourly":     "temperature_2m",
            "timezone":   "GMT",
            "start_date": debut.isoformat(),
            "end_date":   fin.isoformat(),
        })
        url = f"{self.URLS[mode]}?{q}"
        return self.decoder(self._appeler(url))

    # ------------------------------------------------------------------

    @staticmethod
    def decoder(texte: str) -> list:
        """Décode la réponse JSON de l'API (testable sans réseau)."""
        data = json.loads(texte)
        if isinstance(data, dict) and data.get("error"):
            raise RuntimeError(f"Open-Meteo : {data.get('reason', 'erreur inconnue')}")
        heures = data["hourly"]["time"]
        temps  = data["hourly"]["temperature_2m"]
        if len(heures) != len(temps):
            raise RuntimeError("Open-Meteo : listes 'time' et 'temperature_2m' de longueurs différentes.")
        return [(dt.datetime.strptime(h, "%Y-%m-%dT%H:%M"), t) for h, t in zip(heures, temps)]

    def _appeler(self, url: str) -> str:
        p = self._params
        attente = p["pause_secondes"]
        derniere = None
        for essai in range(1, p["nb_tentatives"] + 1):
            try:
                self._log.debug(f"METEO API | essai {essai} : {url}")
                req = urllib.request.Request(url, headers={"User-Agent": "METEO_LoadManager"})
                with urllib.request.urlopen(req, timeout=p["timeout_secondes"]) as r:
                    return r.read().decode("utf-8")
            except urllib.error.HTTPError as e:
                derniere = f"HTTP {e.code} {e.reason}"
                corps = e.read().decode("utf-8", "replace")[:300]
                # 4xx hors 429 : requête refusée, inutile de réessayer
                if 400 <= e.code < 500 and e.code != 429:
                    raise RuntimeError(f"Open-Meteo : {derniere} — {corps}")
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                derniere = str(e)
            self._log.warning(f"METEO API | essai {essai}/{p['nb_tentatives']} en échec : {derniere}")
            if essai < p["nb_tentatives"]:
                time.sleep(attente)
                attente *= 2
        raise RuntimeError(f"Open-Meteo injoignable après {p['nb_tentatives']} tentatives : {derniere}")
