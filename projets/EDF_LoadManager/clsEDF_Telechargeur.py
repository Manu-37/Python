import datetime as dt
import hashlib
import zipfile
from pathlib import Path

from sysclasses.clsLOG import clsLOG

from clsEDF_ConsoJour    import clsEDF_ConsoJour
from clsEDF_ConsoMois    import clsEDF_ConsoMois
from clsEDF_Index        import clsEDF_Index
from clsEDF_Puissance    import clsEDF_Puissance
from clsEDF_PuissanceMax import clsEDF_PuissanceMax


class clsEDF_Telechargeur:
    """
    Tâche « acquisition » : range dans T_FichierSource_FIS le dernier export EDF déposé
    dans le dossier de téléchargements.

    Source actuelle : dossier de téléchargements (chemin dans le .ini). L'acquisition
    automatique depuis le site viendra en remplacement de trouver_zip(), sans toucher au reste.

    Règles :
        - on retient l'archive la plus récente qui contient au moins un CSV EDF reconnu
          (le dossier de téléchargements contient d'autres ZIP) ;
        - date de téléchargement = date de modification du fichier ;
        - contenu identique (SHA-256) à un fichier déjà enregistré pour ce point d'accès : rien à faire ;
        - même date mais contenu différent : le fichier est remplacé et son journal/rejets effacés,
          il sera donc rechargé par la tâche suivante.
    """

    FICHIERS = (clsEDF_ConsoJour, clsEDF_Index, clsEDF_PuissanceMax, clsEDF_ConsoMois, clsEDF_Puissance)

    def __init__(self, engine, pa_id: int, params: dict):
        self._log    = clsLOG()
        self._engine = engine
        self._pa_id  = pa_id
        self._params = params

    # ------------------------------------------------------------------
    # Source
    # ------------------------------------------------------------------

    def _est_export_edf(self, chemin: Path) -> bool:
        try:
            if not zipfile.is_zipfile(chemin):
                return False
            with zipfile.ZipFile(chemin) as zf:
                return any(cls.existe_dans(zf) for cls in self.FICHIERS)
        except Exception as e:
            self._log.debug(f"EDF téléchargeur | {chemin.name} ignoré : {e}")
            return False

    def trouver_zip(self):
        """Retourne (chemin, contenu, date de téléchargement) du dernier export, ou None."""
        dossier = self._params["dossier_telechargements"]
        if not dossier.is_dir():
            self._log.critical(f"EDF téléchargeur | Dossier de téléchargements introuvable : {dossier}")
            return None

        candidats = sorted(dossier.glob(self._params["motif_zip"]),
                           key=lambda p: p.stat().st_mtime, reverse=True)
        for chemin in candidats:
            if self._est_export_edf(chemin):
                date_tel = dt.datetime.fromtimestamp(chemin.stat().st_mtime).date()
                return chemin, chemin.read_bytes(), date_tel

        self._log.error(f"EDF téléchargeur | Aucun export EDF dans {dossier} (motif {self._params['motif_zip']}).")
        return None

    # ------------------------------------------------------------------
    # Tâche
    # ------------------------------------------------------------------

    def executer(self) -> dict:
        trouve = self.trouver_zip()
        if trouve is None:
            return {"succes": False, "erreur": "Aucun export EDF trouvé."}
        chemin, contenu, date_tel = trouve

        age = (dt.date.today() - date_tel).days
        if age > self._params["alerte_age_jours"]:
            self._log.error(
                f"EDF téléchargeur | Dernier export du {date_tel:%d/%m/%Y} ({age} jours) "
                f"— télécharger un export plus récent."
            )

        sha = hashlib.sha256(contenu).digest()
        eng = self._engine
        try:
            deja = eng.execute_select(
                "SELECT TOP 1 FIS_Id, FIS_DateTelechargement FROM dbo.T_FichierSource_FIS "
                "WHERE PA_Id = ? AND FIS_Sha256 = ?;", (self._pa_id, sha))
            if deja:
                self._log.info(
                    f"EDF téléchargeur | {chemin.name} déjà enregistré (FIS_Id={deja[0]['FIS_Id']}, "
                    f"export du {deja[0]['FIS_DateTelechargement']:%d/%m/%Y}) : rien à faire.")
                return {"succes": True, "erreur": None, "nouveau": False}

            meme_date = eng.execute_select(
                "SELECT FIS_Id FROM dbo.T_FichierSource_FIS WHERE PA_Id = ? AND FIS_DateTelechargement = ?;",
                (self._pa_id, date_tel))

            eng.begin()
            if meme_date:
                fis_id = meme_date[0]["FIS_Id"]
                eng.execute_non_query(
                    "UPDATE dbo.T_FichierSource_FIS SET FIS_NomFichier = ?, FIS_TailleOctets = ?, "
                    "FIS_Sha256 = ?, FIS_Contenu = ?, FIS_DateImport = SYSUTCDATETIME() WHERE FIS_Id = ?;",
                    (chemin.name, len(contenu), sha, contenu, fis_id))
                eng.execute_non_query("DELETE FROM dbo.T_Rejet_REJ WHERE FIS_Id = ?;", (fis_id,))
                eng.execute_non_query("DELETE FROM dbo.T_JournalImport_JIM WHERE FIS_Id = ?;", (fis_id,))
                self._log.info(f"EDF téléchargeur | Export du {date_tel:%d/%m/%Y} remplacé (FIS_Id={fis_id}).")
            else:
                ligne = eng.insert(
                    "dbo", "T_FichierSource_FIS",
                    ["PA_Id", "FIS_DateTelechargement", "FIS_NomFichier", "FIS_TailleOctets", "FIS_Sha256", "FIS_Contenu"],
                    [self._pa_id, date_tel, chemin.name, len(contenu), sha, contenu],
                    ["FIS_Id"])
                fis_id = ligne[0]
                self._log.info(f"EDF téléchargeur | {chemin.name} enregistré (FIS_Id={fis_id}, {len(contenu)} octets).")
            eng.commit()
            return {"succes": True, "erreur": None, "nouveau": True, "fis_id": fis_id}

        except Exception as e:
            try:
                eng.rollback()
            except Exception:
                pass
            self._log.critical(f"EDF téléchargeur | Échec de l'enregistrement : {e}")
            return {"succes": False, "erreur": str(e)}
