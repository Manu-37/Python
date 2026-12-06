import datetime as dt

from sysclasses.clsINICommun import clsINICommun


class clsMETEO_INI(clsINICommun):
    """
    Sous-classe INI projet pour METEO_LoadManager (section [METEO] ajoutée au socle clsINICommun).

    Clés de la section [METEO] :
        station_code         = VEIGNE        # STA_Code (clé fonctionnelle) — obligatoire
        station_libelle      = Veigné        # utilisé seulement à la création de la station
        latitude             = 47.28         # idem (degrés décimaux, nord > 0) — obligatoire
        longitude            = 0.73          # idem (degrés décimaux, est > 0)  — obligatoire
        debut_historique     = 2016-01-01    # début du premier chargement (AAAA-MM-JJ)
        delai_archive_jours  = 6             # l'archive (réanalyse) a ~5 jours de retard ; 6 = marge
        alerte_age_jours     = 3             # dernière donnée plus ancienne que ça : error
        fuseau               = Europe/Paris  # fuseau d'heure locale (nom IANA)
        recap_mail           = 1             # 1 = mail récapitulatif à chaque exécution (PROD uniquement)
        email_profil_recap   = ALERTES       # profil [EMAIL_xxx] utilisé pour ce mail
        timeout_secondes     = 60
        nb_tentatives        = 4             # par appel API, avec attente croissante
        pause_secondes       = 2             # attente de base entre tentatives (x2 à chaque essai)
    """

    @property
    def meteo_params(self) -> dict:
        d = self.get_section("METEO")

        for cle in ("station_code", "latitude", "longitude"):
            if not d.get(cle, "").strip():
                raise ValueError(f"Clé '{cle}' absente de la section [METEO].")

        d["station_code"]    = d["station_code"].strip()
        d["station_libelle"] = d.get("station_libelle", "").strip() or d["station_code"]
        d["latitude"]        = float(d["latitude"].replace(",", "."))
        d["longitude"]       = float(d["longitude"].replace(",", "."))
        d["debut_historique"] = dt.date.fromisoformat(d.get("debut_historique", "2016-01-01").strip())

        d["delai_archive_jours"] = int(d.get("delai_archive_jours", 6))
        d["alerte_age_jours"]    = int(d.get("alerte_age_jours", 3))
        d["fuseau"] = d.get("fuseau", "Europe/Paris").strip() or "Europe/Paris"
        d["recap_mail"] = d.get("recap_mail", "1").strip() not in ("0", "", "non", "false")
        d["email_profil_recap"] = (d.get("email_profil_recap", "ALERTES").strip() or "ALERTES").upper()
        d["timeout_secondes"]    = int(d.get("timeout_secondes", 60))
        d["nb_tentatives"]       = int(d.get("nb_tentatives", 4))
        d["pause_secondes"]      = float(d.get("pause_secondes", 2))
        return d
