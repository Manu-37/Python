import io
import zipfile

from sysclasses.clsLOG import clsLOG

from clsEDF_ConsoJour    import clsEDF_ConsoJour
from clsEDF_ConsoMois    import clsEDF_ConsoMois
from clsEDF_Controles    import clsEDF_Controles
from clsEDF_Index        import clsEDF_Index
from clsEDF_Puissance    import clsEDF_Puissance
from clsEDF_PuissanceMax import clsEDF_PuissanceMax


class clsEDF_Loader:
    """
    Tâche « chargement » : charge en base les exports enregistrés dans T_FichierSource_FIS
    et pas encore journalisés (aucune ligne dans T_JournalImport_JIM).

    Le ZIP est relu depuis la base, pas depuis le disque : tout export est rejouable
    à tout moment (correction d'un parseur, nouvelle règle) avec forcer=True.

    Par export, UNE transaction : upsert de chaque fichier, journal, rejets. Au moindre
    échec : rollback, la base reste inchangée et l'export reste « à charger ».

    Ordre des fichiers : ConsoJour, Index, PuissanceMax, ConsoMois, Puissance
    (ConsoJour d'abord : les contrôles s'appuient dessus).
    """

    FICHIERS = (clsEDF_ConsoJour, clsEDF_Index, clsEDF_PuissanceMax, clsEDF_ConsoMois, clsEDF_Puissance)

    def __init__(self, engine, pa_id: int, params: dict):
        self._log    = clsLOG()
        self._engine = engine
        self._pa_id  = pa_id
        self._params = params

    # ------------------------------------------------------------------
    # Analyse (sans base)
    # ------------------------------------------------------------------

    def analyser(self, contenu: bytes) -> dict:
        """
        Extrait, analyse et contrôle les CSV d'un ZIP. Aucun accès base.
        Retourne {TYPE_DONNEE: fichier analysé} ; lève ValueError si le contenu est inexploitable.
        """
        fichiers = {}
        with zipfile.ZipFile(io.BytesIO(contenu)) as zf:
            for cls in self.FICHIERS:
                f = cls.depuis_zip(zf)
                if f is None:
                    self._log.warning(f"EDF loader | CSV absent de l'export : {cls.PREFIXE_CSV}*")
                    continue
                f.parser()
                fichiers[cls.TYPE_DONNEE] = f

        if not fichiers:
            raise ValueError("Aucun CSV EDF reconnu dans l'export.")

        for type_donnee, f in fichiers.items():
            if f.lues == 0:
                raise ValueError(f"{f.nom_csv} : aucune ligne reconnue — format modifié ?")

        quart = fichiers.get("quart")
        if quart:
            taux = 100 * len(quart.rejets) / quart.lues
            if taux > self._params["seuil_rejet_quart_pct"]:
                raise ValueError(
                    f"{quart.nom_csv} : {len(quart.rejets)} lignes rejetées sur {quart.lues} "
                    f"({taux:.1f} % > seuil {self._params['seuil_rejet_quart_pct']:g} %) — format modifié ?")

        clsEDF_Controles(self._params).executer(fichiers)
        self._resumer(fichiers)
        return fichiers

    def _resumer(self, fichiers: dict) -> None:
        for type_donnee, f in fichiers.items():
            debut, fin = f.periode
            self._log.info(
                f"EDF loader | {type_donnee:8s} lues={f.lues} retenues={len(f.lignes)} "
                f"rejetées={len(f.rejets)} période={debut or '-'}→{fin or '-'}")
            if f.controle:
                self._log.info(f"EDF loader | {type_donnee:8s} contrôle : {f.controle}")
            motifs = {}
            for _, motif in f.rejets:
                motifs[motif] = motifs.get(motif, 0) + 1
            for motif, n in sorted(motifs.items()):
                self._log.info(f"EDF loader | {type_donnee:8s} rejet « {motif} » : {n}")

    # ------------------------------------------------------------------
    # Tâche
    # ------------------------------------------------------------------

    def _exports_a_charger(self, forcer: bool) -> list:
        if forcer:
            return self._engine.execute_select(
                "SELECT TOP 1 FIS_Id, FIS_DateTelechargement, FIS_NomFichier, FIS_Contenu "
                "FROM dbo.T_FichierSource_FIS WHERE PA_Id = ? ORDER BY FIS_DateTelechargement DESC;",
                (self._pa_id,))
        return self._engine.execute_select(
            "SELECT f.FIS_Id, f.FIS_DateTelechargement, f.FIS_NomFichier, f.FIS_Contenu "
            "FROM dbo.T_FichierSource_FIS f WHERE f.PA_Id = ? "
            "AND NOT EXISTS (SELECT 1 FROM dbo.T_JournalImport_JIM j WHERE j.FIS_Id = f.FIS_Id) "
            "ORDER BY f.FIS_DateTelechargement;", (self._pa_id,))

    def executer(self, forcer: bool = False) -> dict:
        try:
            exports = self._exports_a_charger(forcer)
        except Exception as e:
            self._log.critical(f"EDF loader | Lecture des exports impossible : {e}")
            return {"succes": False, "erreur": str(e)}

        if not exports:
            self._log.info("EDF loader | Aucun export à charger.")
            return {"succes": True, "erreur": None, "charges": 0}

        charges = 0
        for exp in exports:
            res = self._charger_export(exp, forcer)
            if not res["succes"]:
                return res
            charges += 1
        return {"succes": True, "erreur": None, "charges": charges}

    def _charger_export(self, exp: dict, forcer: bool) -> dict:
        fis_id = exp["FIS_Id"]
        self._log.info(f"EDF loader | Export {exp['FIS_NomFichier']} du "
                       f"{exp['FIS_DateTelechargement']:%d/%m/%Y} (FIS_Id={fis_id})")
        try:
            fichiers = self.analyser(bytes(exp["FIS_Contenu"]))
        except Exception as e:
            self._log.critical(f"EDF loader | Export FIS_Id={fis_id} inexploitable : {e}")
            return {"succes": False, "erreur": str(e)}

        eng = self._engine
        try:
            eng.begin()
            if forcer:
                eng.execute_non_query("DELETE FROM dbo.T_Rejet_REJ WHERE FIS_Id = ?;", (fis_id,))
                eng.execute_non_query("DELETE FROM dbo.T_JournalImport_JIM WHERE FIS_Id = ?;", (fis_id,))

            for type_donnee, f in fichiers.items():
                ins, maj = f.charger(eng, self._pa_id, fis_id)
                debut, fin = f.periode
                eng.insert(
                    "dbo", "T_JournalImport_JIM",
                    ["FIS_Id", "JIM_NomCsv", "JIM_TypeDonnee", "JIM_LignesLues", "JIM_LignesChargees",
                     "JIM_LignesRejetees", "JIM_PeriodeDebut", "JIM_PeriodeFin", "JIM_ControleEcart"],
                    [fis_id, f.nom_csv, type_donnee, f.lues, ins + maj, len(f.rejets), debut, fin,
                     (f.controle or "")[:400] or None])
                if f.rejets:
                    eng.execute_many(
                        "INSERT INTO dbo.T_Rejet_REJ (FIS_Id, REJ_NomCsv, REJ_LigneBrute, REJ_Motif) VALUES (?, ?, ?, ?);",
                        [(fis_id, f.nom_csv, brute[:1000], motif[:200]) for brute, motif in f.rejets])
                self._log.info(
                    f"EDF loader | {type_donnee:8s} insérées={ins} modifiées={maj} "
                    f"inchangées={len(f.lignes) - ins - maj if f.SQL_MERGE else 0} rejetées={len(f.rejets)}")
            eng.commit()
            self._log.info(f"EDF loader | Export FIS_Id={fis_id} chargé.")
            return {"succes": True, "erreur": None}

        except Exception as e:
            try:
                eng.rollback()
            except Exception:
                pass
            self._log.critical(f"EDF loader | Chargement annulé (FIS_Id={fis_id}), base inchangée : {e}")
            return {"succes": False, "erreur": str(e)}
