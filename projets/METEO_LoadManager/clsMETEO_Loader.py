import datetime as dt
from zoneinfo import ZoneInfo

from sysclasses.clsLOG import clsLOG

from clsMETEO_OpenMeteo import clsMETEO_OpenMeteo


class clsMETEO_Loader:
    """
    Tâche « chargement » des températures horaires dans DB_Meteo.

    PRINCIPE : rattrapage depuis le dernier chargement. Chaque exécution repart de la dernière
    heure DÉFINITIVE en base (ou du début de l'historique au premier chargement) : PC éteint
    trois semaines, la première exécution suivante comble le trou ; une exécution à vide est sans effet.

    Deux sources, deux statuts :
      - archive (réanalyse, ~5 j de retard)   -> MHE_Definitive = 1, par tranches d'un an maximum
      - prévisions/analyses (derniers jours)  -> MHE_Definitive = 0, jusqu'à HIER (UTC) seulement
    Une valeur définitive n'est jamais dégradée en provisoire ; une provisoire est remplacée par la définitive.

    Une transaction par tranche : si l'API ou la base lâche à mi-parcours, ce qui est écrit reste
    acquis et l'exécution suivante reprend là. Une heure sans valeur à la source n'est pas écrite.
    """

    TAILLE_TRANCHE_JOURS = 366
    TEMP_MIN, TEMP_MAX   = -40.0, 50.0       # plausibilité (°C)

    SQL_MERGE = (
        "MERGE dbo.T_MeteoHeure_MHE AS t "
        "USING #Mhe AS s ON t.STA_Id = s.STA_Id AND t.MHE_TsUtc = s.MHE_TsUtc "
        "WHEN MATCHED AND ( "
        "      (t.MHE_Definitive = 0 AND (s.MHE_Definitive = 1 OR t.MHE_TemperatureC <> s.MHE_TemperatureC)) "
        "   OR (t.MHE_Definitive = 1 AND s.MHE_Definitive = 1 AND t.MHE_TemperatureC <> s.MHE_TemperatureC) ) "
        "THEN UPDATE SET MHE_TemperatureC = s.MHE_TemperatureC, MHE_Definitive = s.MHE_Definitive, "
        "                MHE_DateImport = SYSUTCDATETIME() "
        "WHEN NOT MATCHED BY TARGET THEN "
        "INSERT (STA_Id, MHE_TsUtc, MHE_TsLocal, MHE_DateLocale, MHE_TemperatureC, MHE_Definitive) "
        "VALUES (s.STA_Id, s.MHE_TsUtc, s.MHE_TsLocal, s.MHE_DateLocale, s.MHE_TemperatureC, s.MHE_Definitive) "
        "OUTPUT $action INTO #Act(Action);"
    )

    def __init__(self, engine, params: dict):
        self._log    = clsLOG()
        self._engine = engine
        self._params = params
        self._api    = clsMETEO_OpenMeteo(params)
        self._fuseau = ZoneInfo(params["fuseau"])   # Windows : nécessite le paquet 'tzdata' (pip install tzdata)

    @staticmethod
    def vers_local(ts_utc: dt.datetime, fuseau) -> tuple:
        """UTC naïf -> (heure locale naïve, date locale). Deux heures UTC distinctes peuvent donner
        la même heure locale (retour à l'heure d'hiver) : c'est pourquoi la clé reste l'UTC."""
        loc = ts_utc.replace(tzinfo=dt.timezone.utc).astimezone(fuseau).replace(tzinfo=None)
        return loc, loc.date()

    # ------------------------------------------------------------------
    # Planification (pure : aucun accès base ni réseau)
    # ------------------------------------------------------------------

    @staticmethod
    def planifier(aujourdhui: dt.date, derniere_definitive, debut_historique: dt.date,
                  delai_archive: int, depuis: dt.date = None, taille: int = 366) -> list:
        """
        Retourne la liste ordonnée des fenêtres à charger : [(mode, debut, fin)], dates UTC incluses.

        aujourdhui           date UTC du jour
        derniere_definitive  datetime/date de la dernière heure définitive en base, ou None
        depuis               force le début (option --depuis)
        """
        fin_archive = aujourdhui - dt.timedelta(days=delai_archive)
        if depuis is not None:
            debut = depuis
        elif derniere_definitive is not None:
            # On repart du jour de la dernière heure définitive : il a pu être chargé incomplet.
            debut = derniere_definitive.date() if isinstance(derniere_definitive, dt.datetime) else derniere_definitive
        else:
            debut = debut_historique

        fenetres = []
        d = debut
        while d <= fin_archive:
            f = min(d + dt.timedelta(days=taille - 1), fin_archive)
            fenetres.append(("archive", d, f))
            d = f + dt.timedelta(days=1)

        # Provisoire : du lendemain de l'archive jusqu'à HIER seulement (pas d'heures futures).
        prov_debut = max(debut, fin_archive + dt.timedelta(days=1))
        prov_fin   = aujourdhui - dt.timedelta(days=1)
        if prov_debut <= prov_fin:
            fenetres.append(("previsions", prov_debut, prov_fin))
        return fenetres

    # ------------------------------------------------------------------
    # Exécution
    # ------------------------------------------------------------------

    def executer(self, depuis: dt.date = None, dry_run: bool = False) -> dict:
        """
        Retourne un compte rendu complet (utilisé par le mail récapitulatif) :
        succes, erreur, type_erreur, stats (insérées, modifiées, sans valeur, hors plage),
        fenetres (détail par fenêtre), derniere_definitive_avant, derniere_donnee.
        """
        p   = self._params
        eng = self._engine
        res = {"succes": False, "erreur": None, "type_erreur": None, "dry_run": dry_run,
               "stats": {"inserees": 0, "modifiees": 0, "sans_valeur": 0, "hors_plage": 0},
               "fenetres": [], "derniere_definitive_avant": None, "derniere_donnee": None}
        try:
            sta_id, lat, lon = self._resoudre_station()
            derniere = eng.execute_select(
                "SELECT MAX(MHE_TsUtc) AS Dernier FROM dbo.T_MeteoHeure_MHE "
                "WHERE STA_Id = ? AND MHE_Definitive = 1;", (sta_id,))[0]["Dernier"]
            res["derniere_definitive_avant"] = derniere
            aujourdhui = dt.datetime.now(dt.timezone.utc).date()

            fenetres = self.planifier(aujourdhui, derniere, p["debut_historique"],
                                      p["delai_archive_jours"], depuis, self.TAILLE_TRANCHE_JOURS)
            self._log.info(f"METEO loader | station {p['station_code']} : dernière heure définitive = "
                           f"{derniere or 'aucune (premier chargement)'} ; {len(fenetres)} fenêtre(s) à charger.")
            if dry_run:
                for mode, d, f in fenetres:
                    self._log.info(f"METEO loader | dry-run : {mode:10s} {d} -> {f}")
                res["succes"] = True
                return res

            for mode, debut, fin in fenetres:
                res["fenetres"].append(self._charger_fenetre(sta_id, lat, lon, mode, debut, fin, res["stats"]))

            self._log.info("METEO loader | terminé : " + ", ".join(f"{k}={v}" for k, v in res["stats"].items()))
            res["derniere_donnee"] = self._verifier_fraicheur(sta_id)
            res["succes"] = True
            return res

        except Exception as e:
            try:
                eng.rollback()
            except Exception:
                pass
            self._log.error(f"METEO loader | Arrêt sur erreur (le déjà chargé est conservé) : {e}")
            res["erreur"], res["type_erreur"] = str(e), type(e).__name__
            return res

    # ------------------------------------------------------------------

    def _resoudre_station(self):
        """Retourne (STA_Id, latitude, longitude) ; crée la station depuis l'ini si elle n'existe pas."""
        p, eng = self._params, self._engine
        sel = ("SELECT STA_Id, STA_Latitude, STA_Longitude FROM dbo.T_Station_STA WHERE STA_Code = ?;")
        lignes = eng.execute_select(sel, (p["station_code"],))
        if not lignes:
            eng.begin()
            eng.insert("dbo", "T_Station_STA",
                       ["STA_Code", "STA_Libelle", "STA_Latitude", "STA_Longitude", "STA_Source"],
                       [p["station_code"], p["station_libelle"], p["latitude"], p["longitude"],
                        "Open-Meteo (ERA5 / ERA5-Land)"])
            eng.commit()
            self._log.info(f"METEO loader | station '{p['station_code']}' créée.")
            lignes = eng.execute_select(sel, (p["station_code"],))
        s = lignes[0]
        lat, lon = float(s["STA_Latitude"]), float(s["STA_Longitude"])
        if abs(lat - p["latitude"]) > 1e-4 or abs(lon - p["longitude"]) > 1e-4:
            self._log.warning(f"METEO loader | coordonnées de l'ini ({p['latitude']}, {p['longitude']}) "
                              f"différentes de la base ({lat}, {lon}) : la base fait foi.")
        return s["STA_Id"], lat, lon

    def _charger_fenetre(self, sta_id, lat, lon, mode, debut, fin, total):
        eng = self._engine
        definitive = 1 if mode == "archive" else 0
        brut = self._api.lire(mode, lat, lon, debut, fin)

        lignes, sans_valeur, hors_plage = [], 0, 0
        for ts, temp in brut:
            if temp is None:
                sans_valeur += 1
            elif not (self.TEMP_MIN <= temp <= self.TEMP_MAX):
                hors_plage += 1
            else:
                loc, jour = self.vers_local(ts, self._fuseau)
                lignes.append((sta_id, ts, loc, jour, round(float(temp), 2), definitive))
        if hors_plage:
            self._log.warning(f"METEO loader | {mode} {debut}->{fin} : {hors_plage} valeur(s) hors plage ignorée(s).")

        ins = maj = 0
        eng.begin()
        eng.execute_non_query("DROP TABLE IF EXISTS #Mhe;")
        eng.execute_non_query("DROP TABLE IF EXISTS #Act;")
        eng.execute_non_query("CREATE TABLE #Mhe (STA_Id INT NOT NULL, MHE_TsUtc DATETIME2(0) NOT NULL, "
                              "MHE_TsLocal DATETIME2(0) NOT NULL, MHE_DateLocale DATE NOT NULL, "
                              "MHE_TemperatureC DECIMAL(5,2) NOT NULL, MHE_Definitive BIT NOT NULL);")
        eng.execute_non_query("CREATE TABLE #Act (Action NVARCHAR(10));")
        eng.execute_many("INSERT INTO #Mhe (STA_Id, MHE_TsUtc, MHE_TsLocal, MHE_DateLocale, MHE_TemperatureC, MHE_Definitive) "
                         "VALUES (?, ?, ?, ?, ?, ?);", lignes)
        eng.execute_non_query(self.SQL_MERGE)
        for r in eng.execute_select("SELECT Action, COUNT(*) AS N FROM #Act GROUP BY Action;"):
            if r["Action"] == "INSERT":
                ins = r["N"]
            elif r["Action"] == "UPDATE":
                maj = r["N"]
        eng.execute_non_query("DROP TABLE #Mhe;")
        eng.execute_non_query("DROP TABLE #Act;")
        eng.commit()

        total["inserees"]    += ins
        total["modifiees"]   += maj
        total["sans_valeur"] += sans_valeur
        total["hors_plage"]  += hors_plage
        self._log.info(f"METEO loader | {mode:10s} {debut} -> {fin} : reçues={len(brut)} "
                       f"insérées={ins} modifiées={maj} sans valeur={sans_valeur}")
        return {"mode": mode, "debut": debut, "fin": fin, "recues": len(brut),
                "inserees": ins, "modifiees": maj, "sans_valeur": sans_valeur}

    def _verifier_fraicheur(self, sta_id):
        dernier = self._engine.execute_select(
            "SELECT MAX(MHE_TsUtc) AS Dernier FROM dbo.T_MeteoHeure_MHE WHERE STA_Id = ?;", (sta_id,))[0]["Dernier"]
        if dernier is None:
            self._log.error("METEO loader | Aucune donnée en base après chargement.")
            return None
        age = (dt.datetime.utcnow() - dernier).days
        if age > self._params["alerte_age_jours"]:
            self._log.error(f"METEO loader | Dernière donnée du {dernier:%d/%m/%Y %H:%M} UTC : "
                            f"{age} jours de retard (seuil {self._params['alerte_age_jours']}).")
        return dernier
