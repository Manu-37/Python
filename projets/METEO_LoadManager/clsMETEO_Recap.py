import datetime as dt


class clsMETEO_Recap:
    """
    Compose le mail récapitulatif d'une exécution de METEO_LoadManager :
    résultat, lignes ajoutées / modifiées, dernière donnée en base et, en cas d'échec,
    la cause probable déduite du message d'erreur. Aucun accès base ni réseau (testable seul).
    """

    @staticmethod
    def cause_probable(type_erreur: str, message: str) -> str:
        m = (message or "").lower()
        t = (type_erreur or "").lower()
        if "http 429" in m or "too many" in m:
            return "Quota Open-Meteo dépassé (trop d'appels). Le prochain lancement reprendra sans perte."
        if "http 5" in m:
            return "Service Open-Meteo en panne ou surchargé (erreur serveur 5xx). Sans action : le prochain lancement rattrape."
        if "injoignable" in m or "timed out" in m or "getaddrinfo" in m or "name resolution" in m \
                or "urlerror" in t or "timeouterror" in t or "connectionerror" in t:
            return "Réseau ou service Open-Meteo indisponible (PC hors réseau, pare-feu, panne). Le prochain lancement rattrape."
        if "http 4" in m:
            return "Requête refusée par Open-Meteo (dates ou paramètres refusés, ou changement de l'API). À examiner."
        if "login failed" in m or "login timeout" in m or "08001" in m or "hyt00" in m \
                or "tcp provider" in m or "connexion" in m or "connection" in m:
            return "Base DB_Meteo injoignable : instance SQL arrêtée, port ou identifiants du registre incorrects, ou réseau."
        if "permission" in m or "denied" in m or "refus" in m:
            return "Droits insuffisants sur DB_Meteo pour le login du chargeur."
        if "deadlock" in m or "1205" in m:
            return "Verrou SQL (deadlock) : un autre traitement utilisait la table. Relancer."
        if "primary key" in m or "duplicate" in m or "2627" in m:
            return "Violation de clé : doublon à l'insertion (anomalie du chargeur ou de la source). À examiner."
        if "zoneinfo" in t or "time zone" in m or "tzdata" in m:
            return "Fuseau horaire introuvable : installer le paquet Python 'tzdata' (pip install tzdata)."
        if "hourly" in m or "temperature_2m" in m or "keyerror" in t or "jsondecodeerror" in t:
            return "Réponse d'Open-Meteo dans un format inattendu (l'API a peut-être changé)."
        return "Cause non identifiée : voir le journal (dossier logs) pour le détail."

    @classmethod
    def composer(cls, res: dict, params: dict, debut: dt.datetime, duree_s: float) -> tuple:
        """Retourne (sujet, corps) en texte brut."""
        st = res["stats"]
        ok = res["succes"]
        nom = f"METEO_LoadManager / station {params['station_code']}"
        etat = "TERMINÉ NORMALEMENT" if ok else "ÉCHEC"
        sujet = (f"[METEO] OK — {st['inserees']} ajoutées, {st['modifiees']} modifiées" if ok
                 else f"[METEO] ÉCHEC — {cls.cause_probable(res['type_erreur'], res['erreur']).split('.')[0]}")

        l = [f"Traitement  : {nom}",
             f"Lancé le    : {debut:%d/%m/%Y à %H:%M:%S} (durée {duree_s:.1f} s)",
             f"Résultat    : {etat}", ""]
        l += [f"Lignes ajoutées            : {st['inserees']}",
              f"Lignes modifiées           : {st['modifiees']}   (provisoire -> définitif, ou valeur corrigée)",
              f"Heures sans valeur source  : {st['sans_valeur']}",
              f"Valeurs hors plage ignorées: {st['hors_plage']}", ""]
        if res["fenetres"]:
            l.append("Fenêtres chargées :")
            for w in res["fenetres"]:
                lib = "archive (définitif)" if w["mode"] == "archive" else "prévisions (provisoire)"
                l.append(f"  - {lib:24s} {w['debut']} -> {w['fin']} : reçues {w['recues']}, "
                         f"ajoutées {w['inserees']}, modifiées {w['modifiees']}")
            l.append("")
        if res["derniere_definitive_avant"] is not None:
            l.append(f"Dernière heure définitive avant le lancement : {res['derniere_definitive_avant']:%d/%m/%Y %H:%M} UTC")
        if res["derniere_donnee"] is not None:
            age = (dt.datetime.utcnow() - res["derniere_donnee"]).total_seconds() / 3600
            l.append(f"Dernière donnée en base                      : {res['derniere_donnee']:%d/%m/%Y %H:%M} UTC (il y a {age:.0f} h)")
            if (dt.datetime.utcnow() - res["derniere_donnee"]).days > params["alerte_age_jours"]:
                l.append(f"ATTENTION : données plus anciennes que le seuil de {params['alerte_age_jours']} jour(s).")
        if not ok:
            l += ["", "Erreur        : " + str(res["erreur"]),
                  "Type          : " + str(res["type_erreur"]),
                  "Cause probable: " + cls.cause_probable(res["type_erreur"], res["erreur"]),
                  "", "Ce qui a déjà été chargé est conservé (une transaction par fenêtre) ;",
                  "le prochain lancement reprend à partir de la dernière donnée définitive."]
        return sujet, "\n".join(l)
