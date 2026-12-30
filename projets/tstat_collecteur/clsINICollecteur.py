from sysclasses.clsINICommun import clsINICommun


class clsINICollecteur(clsINICommun):
    """
    Sous-classe INI projet pour tstat_collecteur.
    Ajoute la lecture de la section [COLLECTEUR] au socle clsINICommun.

    Sections attendues dans tstat_collecteur.ini :
        [ENVIRONNEMENT]  — type d'env, path vers security.ini  (clsINICommun)
        [LOG]            — configuration du journal             (clsINICommun)
        [EMAIL_ALERTES]  — profil email pour critical()         (clsINICommun)
        [COLLECTEUR]     — fréquences et retry                  (ici)

    Clés INI section [COLLECTEUR] :
        freq_charge          = 300    # secondes entre deux collectes en charge
        freq_conduite        = 300    # secondes entre deux collectes hors charge
        seuil_retry_secondes = 600    # freq minimale pour activer le retry
        retry_tentatives     = 3
        retry_delai          = 30
        retry_max_echecs     = 5
        retry_rappel_echecs  = 30
    """

    @property
    def collecteur_params(self) -> dict:
        """
        Retourne les paramètres du collecteur avec typage et valeurs par défaut.

        Fréquences actives :
            freq_charge   : intervalle si véhicule en charge
                            Courte pour ne pas rater Complete/Stopped.
            freq_conduite : intervalle pour tout le reste (conduite, garé)
                            Le véhicule s'endort de lui-même si inactif.

        Retry :
            seuil_retry_secondes : fréquence minimale pour activer le retry
                                   si freq_courante <= seuil → pas de retry
            retry_tentatives     : nombre total de tentatives (si retry actif)
            retry_delai          : secondes entre chaque tentative
            retry_max_echecs     : nombre d'échecs consécutifs avant email alerte
            retry_rappel_echecs  : rappel email tous les N échecs ensuite
                                   (30 = 1 h avec un cron toutes les 2 min)
        """
        d = self.get_section("COLLECTEUR")

        # --- Fréquences actives ---
        d["freq_charge"]   = int(d.get("freq_charge",   300))
        d["freq_conduite"] = int(d.get("freq_conduite", 300))

        # --- Retry ---
        d["seuil_retry_secondes"] = int(d.get("seuil_retry_secondes", 600))
        d["retry_tentatives"]     = int(d.get("retry_tentatives",       3))
        d["retry_delai"]          = int(d.get("retry_delai",           30))
        d["retry_max_echecs"]     = int(d.get("retry_max_echecs",       5))
        d["retry_rappel_echecs"]  = int(d.get("retry_rappel_echecs",   30))

        return d