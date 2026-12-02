import datetime as dt
import statistics
from collections import defaultdict
from decimal import Decimal

from sysclasses.clsLOG import clsLOG


class clsEDF_Controles:
    """
    Contrôles de réconciliation ENTRE fichiers d'un même export, sur les données déjà analysées.
    Ils sont calculés avant le chargement : le résultat est consigné dans le journal d'import
    (JIM_ControleEcart) dans la même transaction que les données.

        quart   : somme des quarts d'heure d'un jour (W/4000) vs consommation quotidienne
        mensuel : somme des jours d'un mois entièrement couvert vs consommation mensuelle
        pmax    : écarts internes au fichier (calculés par clsEDF_PuissanceMax)

    Niveaux : écart quotidien au-delà du seuil -> warning (anomalie connue de l'export) ;
    écart mensuel ou de puissance max -> error (ces totaux doivent concorder).
    """

    def __init__(self, params: dict):
        self._log         = clsLOG()
        self._seuil_quart = params["seuil_ecart_quart_pct"] / 100
        self._seuil_mois  = Decimal(str(params["seuil_ecart_mensuel_pct"])) / 100

    def executer(self, fichiers: dict) -> None:
        """fichiers : {TYPE_DONNEE: instance clsEDF_Fichier analysée}. Renseigne .controle."""
        jour = fichiers.get("jour")
        conso_jour = jour.conso_par_jour if jour else {}

        if "quart" in fichiers:
            self._controle_quart(fichiers["quart"], conso_jour)
        if "mensuel" in fichiers:
            self._controle_mensuel(fichiers["mensuel"], conso_jour)
        pmax = fichiers.get("pmax")
        if pmax and pmax.nb_ecarts:
            self._log.error(f"EDF contrôle | puissance max : {pmax.controle}")

    def _controle_quart(self, quart, conso_jour: dict) -> None:
        somme = defaultdict(Decimal)
        for ligne in quart.lignes:
            somme[ligne[2]] += Decimal(ligne[4]) / 4000
        ecarts = [(float((somme[j] - ref) / ref), j) for j, ref in conso_jour.items() if j in somme and ref > 0]

        if not ecarts:
            quart.controle = "aucun jour comparable"
        else:
            gros  = sorted((e for e in ecarts if abs(e[0]) > self._seuil_quart), key=lambda e: -abs(e[0]))
            med   = statistics.median(abs(e[0]) for e in ecarts) * 100
            pires = ", ".join("%s %+.1f%%" % (j.strftime("%d/%m/%Y"), e * 100) for e, j in gros[:4])
            quart.controle = "%d jours comparés à la conso quotidienne, écart médian %.2f%%, %d > %g%%%s" % (
                len(ecarts), med, len(gros), self._seuil_quart * 100, (" (" + pires + ")") if pires else "")
            if gros:
                self._log.warning(f"EDF contrôle | puissances : {quart.controle}")

        pas15 = quart.jours_pas_15
        if pas15:
            quart.controle += " ; pas 15 min du %s (%d jours), 30 min avant" % (
                pas15[0].strftime("%d/%m/%Y"), len(pas15))

    def _controle_mensuel(self, mensuel, conso_jour: dict) -> None:
        par_mois = defaultdict(list)
        for jour, kwh in conso_jour.items():
            par_mois[(jour.year, jour.month)].append(kwh)

        compares, ecarts = 0, []
        for (a, m), ref in sorted(mensuel.mensuel.items()):
            jours    = par_mois.get((a, m), [])
            nb_mois  = (dt.date(a + (m == 12), m % 12 + 1, 1) - dt.date(a, m, 1)).days
            if len(jours) != nb_mois:
                continue
            compares += 1
            if abs(sum(jours) - ref) > self._seuil_mois * ref:
                ecarts.append("%02d/%d %s vs %s" % (m, a, sum(jours), ref))

        mensuel.controle = "%d mois comparés, %d écart(s) > %g %%%s" % (
            compares, len(ecarts), float(self._seuil_mois * 100), (" : " + " ; ".join(ecarts[:4])) if ecarts else "")
        if ecarts:
            self._log.error(f"EDF contrôle | consommation mensuelle : {mensuel.controle}")
