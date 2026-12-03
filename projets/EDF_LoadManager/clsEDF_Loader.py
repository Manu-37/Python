import datetime as dt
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

    def _enregistrer_rejets(self, eng, fis_id: int, f) -> int:
        """
        Écrit les rejets d'un fichier dans T_Rejet_REJ, sans doublon : une ligne déjà rejetée par un
        export antérieur du même point d'accès (même fichier, même ligne, même motif) n'est pas réécrite.
        Les exports successifs se recouvrent largement ; sans cela, chaque export ajouterait de nouveau
        les mêmes lignes. Le compte total de rejets de l'export reste dans le journal (JIM_LignesRejetees).
        Retourne le nombre de rejets réellement nouveaux.
        """
        eng.execute_non_query("DROP TABLE IF EXISTS #Rej;")
        eng.execute_non_query(
            "CREATE TABLE #Rej (FIS_Id INT NOT NULL, NomCsv NVARCHAR(260) NOT NULL, "
            "Ligne NVARCHAR(1000) NOT NULL, Motif NVARCHAR(200) NOT NULL);")
        eng.execute_many(
            "INSERT INTO #Rej (FIS_Id, NomCsv, Ligne, Motif) VALUES (?, ?, ?, ?);",
            [(fis_id, f.nom_csv, brute[:1000], motif[:200]) for brute, motif in f.rejets])
        nouveaux = eng.execute_non_query(
            "INSERT INTO dbo.T_Rejet_REJ (FIS_Id, REJ_NomCsv, REJ_LigneBrute, REJ_Motif) "
            "SELECT DISTINCT r.FIS_Id, r.NomCsv, r.Ligne, r.Motif FROM #Rej r "
            "WHERE NOT EXISTS (SELECT 1 FROM dbo.T_Rejet_REJ x "
            "JOIN dbo.T_FichierSource_FIS fx ON fx.FIS_Id = x.FIS_Id "
            "WHERE fx.PA_Id = ? AND x.REJ_NomCsv = r.NomCsv AND x.REJ_LigneBrute = r.Ligne "
            "AND x.REJ_Motif = r.Motif);",
            (self._pa_id,))
        eng.execute_non_query("DROP TABLE #Rej;")
        return nouveaux

    # Couleur Tempo ----------------------------------------------------

    @staticmethod
    def _couleurs_depuis_index(index: dict) -> dict:
        """
        Déduit la couleur (1 bleu, 2 blanc, 3 rouge) de chaque jour Tempo à partir des index de minuit.
        index : {date: (HcBleu, HpBleu, HcBlanc, HpBlanc, HcRouge, HpRouge)}.
        Jour Tempo D = 06:00 (D) -> 06:00 (D+1). Entre l'index de D et celui de D+1 :
          - HP (06h-22h) : couleur de D, un seul compteur bouge ;
          - HC : matin (00h-06h) = couleur de D-1, soir (22h-24h) = couleur de D.
        Index manquants (intervalle de 2 à 7 jours entre deux index présents) :
          - une seule couleur HP progresse : tous les jours de l'intervalle l'ont ;
          - deux jours, deux couleurs : le HC du matin du jour suivant l'intervalle porte la couleur du
            dernier jour de l'intervalle ; l'autre couleur est celle du premier jour ;
          - sinon : jours indéterminés (absents du résultat).
        """
        def couleurs(a, b, decalage):          # compteurs qui progressent entre les index a et b
            return [c for c, k in ((1, 0), (2, 2), (3, 4)) if index[b][k + decalage] > index[a][k + decalage]]

        res = {}
        dates = sorted(index)
        for a, b in zip(dates, dates[1:]):
            g = (b - a).days
            if g > 7:
                continue
            hp = couleurs(a, b, 1)
            if len(hp) == 1:
                for k in range(g):
                    res[a + dt.timedelta(days=k)] = hp[0]
            elif g == 2 and len(hp) == 2:
                c = b + dt.timedelta(days=1)
                if c not in index:
                    continue
                hp_b = couleurs(b, c, 1)
                if len(hp_b) != 1:
                    continue
                autres = [x for x in couleurs(b, c, 0) if x != hp_b[0]]    # HC du jour b : matin + soir
                if len(autres) > 1:
                    continue
                dernier = autres[0] if autres else hp_b[0]
                if dernier in hp:
                    res[a] = hp[0] if hp[1] == dernier else hp[1]
                    res[a + dt.timedelta(days=1)] = dernier
        return res

    def _maj_couleur_tempo(self, eng) -> tuple:
        """
        Renseigne T_Date_DAT.DAT_CouleurTempo (règle : _couleurs_depuis_index). Ne touche que les jours
        déduits dont la valeur change : un jour indéterminé garde sa valeur (correction manuelle possible).
        Le dernier jour reste inconnu jusqu'à l'arrivée de l'index du lendemain.
        Retourne (jours modifiés, jours sans couleur entre le premier et le dernier index).
        """
        lignes = eng.execute_select(
            "SELECT DAT_Id, IJO_HcBleu, IJO_HpBleu, IJO_HcBlanc, IJO_HpBlanc, IJO_HcRouge, IJO_HpRouge "
            "FROM dbo.T_IndexJour_IJO WHERE PA_Id = ? ORDER BY DAT_Id;", (self._pa_id,))
        if not lignes:
            return 0, 0
        index = {l["DAT_Id"]: (l["IJO_HcBleu"], l["IJO_HpBleu"], l["IJO_HcBlanc"], l["IJO_HpBlanc"],
                               l["IJO_HcRouge"], l["IJO_HpRouge"]) for l in lignes}
        deduites = self._couleurs_depuis_index(index)
        debut, fin = min(index), max(index)
        actuelles = {l["DAT_Id"]: l["DAT_CouleurTempo"] for l in eng.execute_select(
            "SELECT DAT_Id, DAT_CouleurTempo FROM dbo.T_Date_DAT WHERE DAT_Id BETWEEN ? AND ?;", (debut, fin))}
        a_modifier = [(c, d) for d, c in deduites.items() if actuelles.get(d) != c]
        if a_modifier:
            eng.execute_many("UPDATE dbo.T_Date_DAT SET DAT_CouleurTempo = ? WHERE DAT_Id = ?;", a_modifier)
        inconnus = sum(1 for d, c in actuelles.items() if c == 0 and d not in deduites and d < fin)
        return len(a_modifier), inconnus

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
                nouveaux_rejets = self._enregistrer_rejets(eng, fis_id, f) if f.rejets else 0
                self._log.info(
                    f"EDF loader | {type_donnee:8s} insérées={ins} modifiées={maj} "
                    f"inchangées={len(f.lignes) - ins - maj if f.SQL_MERGE else 0} rejetées={len(f.rejets)}"
                    + (f" (dont {nouveaux_rejets} jamais vues)" if f.rejets else ""))
            if "index" in fichiers:
                maj_couleurs, inconnus = self._maj_couleur_tempo(eng)
                self._log.info(f"EDF loader | couleur Tempo : {maj_couleurs} jour(s) renseigné(s) ou corrigé(s).")
                if inconnus:
                    self._log.warning(f"EDF loader | couleur Tempo : {inconnus} jour(s) indéterminé(s) (index manquants).")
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
