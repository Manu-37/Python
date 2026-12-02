from pathlib import Path

from sysclasses.clsINICommun import clsINICommun


class clsEDF_INI(clsINICommun):
    """
    Sous-classe INI projet pour EDF_LoadManager.
    Ajoute la lecture de la section [EDF] au socle clsINICommun.

    Sections attendues dans Config/EDF_LoadManager.ini :
        [ENVIRONNEMENT]  — type d'env, path vers security.ini  (clsINICommun)
        [LOG]            — configuration du journal             (clsINICommun)
        [EMAIL_ALERTES]  — profil email pour critical()         (clsINICommun)
        [EDF]            — paramètres du chargement             (ici)

    Clés INI section [EDF] :
        pa_numero                = ...           # numéro du point d'accès (T_PA_PA.PA_Numero) — obligatoire
        dossier_telechargements  = ...           # défaut : <dossier personnel>/Downloads
        motif_zip                = *.zip         # motif des archives candidates
        alerte_age_jours         = 7             # au-delà : error "pas d'export récent"
        seuil_ecart_quart_pct    = 2             # écart jour (somme des quarts vs conso quotidienne)
        seuil_ecart_mensuel_pct  = 1             # écart mois (somme des jours vs conso mensuelle)
        seuil_rejet_quart_pct    = 2             # au-delà : critical, chargement refusé (format modifié ?)
    """

    @property
    def edf_params(self) -> dict:
        d = self.get_section("EDF")

        d["pa_numero"] = d.get("pa_numero", "").strip()
        if not d["pa_numero"]:
            raise ValueError("Clé 'pa_numero' absente de la section [EDF].")

        brut = d.get("dossier_telechargements", "").strip()
        d["dossier_telechargements"] = Path(brut) if brut else Path.home() / "Downloads"
        d["motif_zip"] = d.get("motif_zip", "*.zip").strip() or "*.zip"

        d["alerte_age_jours"]        = int(d.get("alerte_age_jours", 7))
        d["seuil_ecart_quart_pct"]   = float(d.get("seuil_ecart_quart_pct", 2))
        d["seuil_ecart_mensuel_pct"] = float(d.get("seuil_ecart_mensuel_pct", 1))
        d["seuil_rejet_quart_pct"]   = float(d.get("seuil_rejet_quart_pct", 2))
        return d
