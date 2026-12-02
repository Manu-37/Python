#!/usr/bin/env python3
"""
charge_elec.py — chargeur des exports EDF dans DB_Elec (SQL Server).

Usage :
    python charge_elec.py <zip ou dossier de CSV> --pa-id 1 [--date-telechargement 2026-12-01]
                          [--serveur localhost | --chaine-connexion "..."] [--dry-run] [--forcer] [-v]

Principes
- Le ZIP (ou les 5 CSV d'un dossier, reconstitués en ZIP en mémoire) est conservé tel quel
  dans T_FichierSource_FIS ; un seul fichier par point d'accès et par jour de téléchargement.
- Tout est rejouable : upsert sur les clés naturelles, jamais de dégradation
  (« Réelle » ne redevient pas « Recalculée », un quart d'heure réel ne redevient pas reconstitué).
- Rien n'est supprimé en silence : les lignes refusées vont dans T_Rejet_REJ.
- Tout le chargement d'un fichier se fait dans UNE transaction.
- --dry-run : analyse + contrôles, sans connexion à la base.

Fichier des puissances (constats sur les exports réels)
- Chaque bloc est une date, ses lignes sont en ordre DÉCROISSANT ; l'horodatage est la FIN
  de l'intervalle, et 00:00:00 désigne minuit de FIN de journée (24:00), listé en tête de bloc.
  Vérifié par régression des index HC/HP : l'étiquette 22:30 est en heures creuses (22h-6h),
  l'étiquette 22:00 en heures pleines, l'étiquette 06:00 en heures creuses.
- Le pas (30 ou 15 min) est déduit de chaque bloc (présence d'étiquettes :15 / :45).
- Heure doublée d'automne : les étiquettes 02:00 et 02:30 apparaissent deux fois ; en ordre
  chronologique la première occurrence est en heure d'été (UTC+2), la seconde en heure d'hiver.
- Points hors grille (secondes non nulles, minutes hors quart d'heure) : rejetés.
"""
import argparse
import datetime as dt
import hashlib
import io
import logging
import os
import re
import statistics
import sys
import zipfile
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

log = logging.getLogger("charge_elec")

FUSEAU = ZoneInfo("Europe/Paris")
UTC = dt.timezone.utc
DATE_MIN = dt.date(2023, 1, 1)     # bornes de T_Date_DAT
DATE_MAX = dt.date(2035, 12, 31)

NATURES = {"Réelle": "Réelle", "Recalculée": "Recalculée"}

PREFIXES = {                       # type de donnée -> début du nom du CSV
    "quart": "mes-puissances-atteintes-30min",
    "jour": "ma-conso-quotidienne",
    "index": "mes-index-elec",
    "pmax": "ma-puissance-max",
    "mensuel": "ma-conso-mensuelle",
}

RE_DATE = re.compile(r"^\d\d/\d\d/\d{4}$")
RE_MOIS = re.compile(r"^\d\d/\d{4}$")
RE_ANNEE = re.compile(r"^\d{4}$")
RE_HEURE = re.compile(r"^\d\d:\d\d:\d\d$")


# ---------------------------------------------------------------- lecture de la source

def decoder(octets):
    for encodage in ("utf-8-sig", "cp1252"):
        try:
            return octets.decode(encodage)
        except UnicodeDecodeError:
            continue
    return octets.decode("cp1252", errors="replace")


def lire_source(chemin):
    """Retourne (nom_zip, contenu_zip, {type: (nom_csv, texte)})."""
    if os.path.isdir(chemin):
        tampon = io.BytesIO()
        with zipfile.ZipFile(tampon, "w", zipfile.ZIP_DEFLATED) as z:
            for nom in sorted(os.listdir(chemin)):
                if nom.lower().endswith(".csv"):
                    z.write(os.path.join(chemin, nom), nom)
        contenu = tampon.getvalue()
        nom_zip = os.path.basename(os.path.normpath(chemin)) + ".zip"
    else:
        with open(chemin, "rb") as f:
            contenu = f.read()
        nom_zip = os.path.basename(chemin)

    csv_par_type = {}
    with zipfile.ZipFile(io.BytesIO(contenu)) as z:
        for info in z.infolist():
            base = os.path.basename(info.filename).lower()
            for type_donnee, prefixe in PREFIXES.items():
                if base.startswith(prefixe) and base.endswith(".csv") and type_donnee not in csv_par_type:
                    csv_par_type[type_donnee] = (os.path.basename(info.filename), decoder(z.read(info)))
    manquants = [t for t in PREFIXES if t not in csv_par_type]
    if manquants:
        log.warning("CSV absents de la source : %s", ", ".join(manquants))
    return nom_zip, contenu, csv_par_type


# ---------------------------------------------------------------- utilitaires de parsing

def nombre(texte):
    return Decimal(texte.replace("\u00a0", "").replace(" ", "").replace(",", "."))


def date_fr(texte):
    return dt.datetime.strptime(texte, "%d/%m/%Y").date()


def dans_dimension(jour):
    return DATE_MIN <= jour <= DATE_MAX


# ---------------------------------------------------------------- parseurs (fonctions pures)

def parser_jour(texte):
    """ma-conso-quotidienne : jj/mm/aaaa;kWh;Nature -> [(date, kWh, nature)]."""
    lignes_lues, lignes, rejets = 0, [], []
    for brute in texte.splitlines():
        p = brute.split(";")
        if not RE_DATE.match(p[0]) or len(p) < 3:
            continue
        lignes_lues += 1
        nature = NATURES.get(p[2].strip())
        try:
            kwh = nombre(p[1])
            jour = date_fr(p[0])
        except (InvalidOperation, ValueError):
            rejets.append((brute, "valeur non numérique"))
            continue
        if nature is None:
            rejets.append((brute, "nature inconnue"))
        elif not dans_dimension(jour):
            rejets.append((brute, "date hors dimension"))
        else:
            lignes.append((jour, kwh, nature))
    return lignes_lues, lignes, rejets


def parser_index(texte):
    """mes-index-elec -> [(date, type_index, hc_bleu, hp_bleu, hc_blanc, hp_blanc, hc_rouge, hp_rouge)]."""
    lignes_lues, lignes, rejets = 0, [], []
    for brute in texte.splitlines():
        p = brute.split(";")
        if not RE_DATE.match(p[0]) or len(p) < 8:
            continue
        lignes_lues += 1
        try:
            jour = date_fr(p[0])
            valeurs = [int(nombre(x)) for x in p[2:8]]
        except (InvalidOperation, ValueError):
            rejets.append((brute, "valeur non numérique"))
            continue
        if not dans_dimension(jour):
            rejets.append((brute, "date hors dimension"))
        else:
            lignes.append((jour, p[1].strip(), *valeurs))
    return lignes_lues, lignes, rejets


def parser_pmax(texte):
    """ma-puissance-max : journalière (chargée) + mensuelle et annuelle (contrôle).
    Retourne (lues, journalieres[(date, va)], rejets, mensuelle{(a,m): va}, annuelle{a: va})."""
    section, lues = None, 0
    journalieres, rejets, mensuelle, annuelle = [], [], {}, {}
    for brute in texte.splitlines():
        t = brute.strip().lower()
        if t == "puissance max quotidienne":
            section = "jour"
        elif t == "puissance max mensuelle":
            section = "mois"
        elif t == "puissance max annuelle":
            section = "annee"
        p = brute.split(";")
        if len(p) < 2:
            continue
        try:
            if section == "jour" and RE_DATE.match(p[0]):
                lues += 1
                jour = date_fr(p[0])
                if dans_dimension(jour):
                    journalieres.append((jour, int(nombre(p[1]))))
                else:
                    rejets.append((brute, "date hors dimension"))
            elif section == "mois" and RE_MOIS.match(p[0]):
                m, a = p[0].split("/")
                mensuelle[(int(a), int(m))] = int(nombre(p[1]))
            elif section == "annee" and RE_ANNEE.match(p[0]):
                annuelle[int(p[0])] = int(nombre(p[1]))
        except (InvalidOperation, ValueError):
            rejets.append((brute, "valeur non numérique"))
    return lues, journalieres, rejets, mensuelle, annuelle


def parser_mensuel(texte):
    """ma-conso-mensuelle -> {(annee, mois): kWh} (contrôle uniquement)."""
    mois = {}
    for brute in texte.splitlines():
        p = brute.split(";")
        if len(p) >= 3 and RE_MOIS.match(p[0]) and p[2].strip() == "Réelle":
            try:
                m, a = p[0].split("/")
                mois[(int(a), int(m))] = nombre(p[1])
            except (InvalidOperation, ValueError):
                pass
    return mois


def vers_utc(local_naif, precedent):
    """Heure locale (naïve) -> UTC. En cas d'heure doublée, la première occurrence
    chronologique est en heure d'été ; on prend la seconde si la première ne fait pas avancer."""
    candidat = local_naif.replace(tzinfo=FUSEAU, fold=0).astimezone(UTC)
    if precedent is not None and candidat <= precedent:
        candidat = local_naif.replace(tzinfo=FUSEAU, fold=1).astimezone(UTC)
    return candidat


def parser_puissances(texte):
    """Retourne (lues, rows, rejets, stats).
    rows : (ts_utc, ts_local, date_locale, quart_id, puissance_w, quart_reel(0/1), nature).

    Le jour d'un point n'est PAS déduit de l'en-tête de bloc seul : en ordre chronologique
    (inverse du fichier), le jour avance d'un cran quand l'heure retombe de plus de 2 h
    (passage de 23:45 à 00:00). Les blocs au pas de 15 min se terminent ainsi par 00:00 et
    00:15 du jour SUIVANT ; ce décalage d'un quart d'heure par rapport aux blocs au pas de
    30 min est sans effet sur les horodatages reconstitués."""
    blocs, courant = [], None
    for brute in texte.splitlines():
        p = brute.split(";")
        if RE_DATE.match(p[0]):
            courant = date_fr(p[0])
            blocs.append((courant, []))
        elif RE_HEURE.match(p[0]) and courant is not None:
            blocs[-1][1].append((brute, p[0], p[1] if len(p) > 1 else "", p[2].strip() if len(p) > 2 else ""))

    lues, rejets, rows, vus = 0, [], [], set()
    valides_par_jour, pas_par_jour = {}, {}
    for jour, lignes in blocs:                         # passe 1 : validation et pas de chaque bloc
        valides = []
        for brute, heure, valeur, nature_txt in lignes:
            lues += 1
            etiquette = "%s %s" % (jour.strftime("%d/%m/%Y"), brute)
            hh, mm, ss = (int(x) for x in heure.split(":"))
            if ss != 0 or mm % 15 != 0 or hh > 23:
                rejets.append((etiquette, "hors grille"))
                continue
            nature = NATURES.get(nature_txt)
            if nature is None:
                rejets.append((etiquette, "nature inconnue"))
                continue
            try:
                w = int(round(nombre(valeur)))
            except (InvalidOperation, ValueError):
                rejets.append((etiquette, "valeur absente ou non numérique"))
                continue
            if w < 0:
                rejets.append((etiquette, "valeur négative"))
                continue
            valides.append((etiquette, hh, mm, w, nature))
        if valides:
            valides_par_jour[jour] = valides
            quarts = sum(1 for _, _, mm, _, _ in valides if mm in (15, 45))
            pas_par_jour[jour] = 15 if quarts >= 0.25 * len(valides) else 30

    for jour, valides in valides_par_jour.items():     # passe 2 : horodatage exact
        pas_bloc = pas_par_jour[jour]
        valides = list(reversed(valides))              # fichier décroissant -> ordre chronologique
        jour_courant, t_prec, precedent = jour, None, None
        for etiquette, hh, mm, w, nature in valides:
            t = hh * 60 + mm
            if t_prec is not None and t < t_prec - 120:
                jour_courant += dt.timedelta(days=1)
            t_prec = t
            pas = pas_bloc
            if pas_bloc == 30 and mm in (15, 45):
                # point isolé sur la grille 15 min dans un bloc au pas de 30 min : légitime seulement
                # s'il ouvre l'ère 15 min (juste après minuit, bloc suivant au pas de 15 min)
                if jour_courant > jour and pas_par_jour.get(jour + dt.timedelta(days=1)) == 15:
                    pas = 15
                else:
                    rejets.append((etiquette, "hors grille"))
                    continue
            fin_utc = vers_utc(dt.datetime.combine(jour_courant, dt.time(hh, mm)), precedent)
            precedent = fin_utc
            if pas == 15:
                quarts = [(fin_utc - dt.timedelta(minutes=15), 1)]
            else:
                quarts = [(fin_utc - dt.timedelta(minutes=30), 0), (fin_utc - dt.timedelta(minutes=15), 0)]
            for debut_utc, reel in quarts:
                local = debut_utc.astimezone(FUSEAU).replace(tzinfo=None)
                if not dans_dimension(local.date()):
                    rejets.append((etiquette, "date hors dimension"))
                    continue
                cle = debut_utc.replace(tzinfo=None)
                if cle in vus:
                    rejets.append((etiquette, "doublon"))
                    continue
                vus.add(cle)
                rows.append((cle, local, local.date(), (local.hour * 60 + local.minute) // 15, w, reel, nature))
    return lues, rows, rejets, {"blocs": len(blocs), "pas": pas_par_jour}


# ---------------------------------------------------------------- contrôles de réconciliation

def controle_quart(rows, conso_jour):
    """Somme des quarts d'heure d'un jour (W/4000 kWh) comparée à la conso quotidienne publiée."""
    somme = defaultdict(Decimal)
    for _, _, jour, _, w, _, _ in rows:
        somme[jour] += Decimal(w) / 4000
    ecarts = []
    for jour, ref in conso_jour.items():
        if jour in somme and ref > 0:
            ecarts.append((float((somme[jour] - ref) / ref), jour))
    if not ecarts:
        return "aucun jour comparable"
    gros = sorted((e for e in ecarts if abs(e[0]) > 0.02), key=lambda e: -abs(e[0]))
    med = statistics.median(abs(e[0]) for e in ecarts) * 100
    pires = ", ".join("%s %+.1f%%" % (j.strftime("%d/%m/%Y"), e * 100) for e, j in gros[:4])
    return "%d jours comparés à la conso quotidienne, écart médian %.2f%%, %d > 2%%%s" % (
        len(ecarts), med, len(gros), (" (" + pires + ")") if pires else "")


def controle_mensuel(mensuel, conso_jour):
    """Mois entièrement couverts par les consommations quotidiennes : somme vs fichier mensuel."""
    par_mois = defaultdict(list)
    for jour, kwh in conso_jour.items():
        par_mois[(jour.year, jour.month)].append(kwh)
    compares, ecarts = 0, []
    for (a, m), ref in sorted(mensuel.items()):
        jours = par_mois.get((a, m), [])
        nb_mois = (dt.date(a + (m == 12), m % 12 + 1, 1) - dt.date(a, m, 1)).days
        if len(jours) != nb_mois:
            continue
        compares += 1
        if abs(sum(jours) - ref) > Decimal("0.01") * ref:
            ecarts.append("%02d/%d %s vs %s" % (m, a, sum(jours), ref))
    return "%d mois comparés, %d écart(s) > 1 %%%s" % (
        compares, len(ecarts), (" : " + " ; ".join(ecarts[:4])) if ecarts else "")


def controle_pmax(journalieres, mensuelle, annuelle):
    par_mois, par_annee = defaultdict(int), defaultdict(int)
    for jour, va in journalieres:
        par_mois[(jour.year, jour.month)] = max(par_mois[(jour.year, jour.month)], va)
        par_annee[jour.year] = max(par_annee[jour.year], va)
    ecarts = ["%02d/%d %s vs %s" % (m, a, par_mois.get((a, m)), v)
              for (a, m), v in sorted(mensuelle.items()) if par_mois.get((a, m)) != v]
    ecarts += ["%d %s vs %s" % (a, par_annee.get(a), v) for a, v in sorted(annuelle.items()) if par_annee.get(a) != v]
    return "%d mois et %d années comparés, %d écart(s)%s" % (
        len(mensuelle), len(annuelle), len(ecarts), (" : " + " ; ".join(ecarts[:4])) if ecarts else "")


# ---------------------------------------------------------------- SQL

SQL_STG_ACTION = "CREATE TABLE #Act (Act NVARCHAR(10) NOT NULL);"

SQL_CJO = [
    """CREATE TABLE #Stg (PA_Id INT NOT NULL, DAT_Id DATE NOT NULL, CJO_ConsoKwh DECIMAL(9,3) NOT NULL,
       CJO_Nature NVARCHAR(12) NOT NULL, FIS_Id INT NOT NULL, PRIMARY KEY (PA_Id, DAT_Id));""",
    "INSERT INTO #Stg (PA_Id, DAT_Id, CJO_ConsoKwh, CJO_Nature, FIS_Id) VALUES (?, ?, ?, ?, ?);",
    """MERGE dbo.T_ConsoJour_CJO AS T USING #Stg AS S ON T.PA_Id = S.PA_Id AND T.DAT_Id = S.DAT_Id
       WHEN MATCHED AND NOT (T.CJO_Nature = N'Réelle' AND S.CJO_Nature = N'Recalculée')
            AND (T.CJO_ConsoKwh <> S.CJO_ConsoKwh OR T.CJO_Nature <> S.CJO_Nature)
         THEN UPDATE SET T.CJO_ConsoKwh = S.CJO_ConsoKwh, T.CJO_Nature = S.CJO_Nature, T.FIS_Id = S.FIS_Id
       WHEN NOT MATCHED BY TARGET
         THEN INSERT (PA_Id, DAT_Id, CJO_ConsoKwh, CJO_Nature, FIS_Id)
              VALUES (S.PA_Id, S.DAT_Id, S.CJO_ConsoKwh, S.CJO_Nature, S.FIS_Id)
       OUTPUT $action INTO #Act (Act);""",
]

SQL_IJO = [
    """CREATE TABLE #Stg (PA_Id INT NOT NULL, DAT_Id DATE NOT NULL, IJO_TypeIndex NVARCHAR(60) NOT NULL,
       IJO_HcBleu INT NOT NULL, IJO_HpBleu INT NOT NULL, IJO_HcBlanc INT NOT NULL, IJO_HpBlanc INT NOT NULL,
       IJO_HcRouge INT NOT NULL, IJO_HpRouge INT NOT NULL, FIS_Id INT NOT NULL, PRIMARY KEY (PA_Id, DAT_Id));""",
    """INSERT INTO #Stg (PA_Id, DAT_Id, IJO_TypeIndex, IJO_HcBleu, IJO_HpBleu, IJO_HcBlanc, IJO_HpBlanc,
       IJO_HcRouge, IJO_HpRouge, FIS_Id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);""",
    """MERGE dbo.T_IndexJour_IJO AS T USING #Stg AS S ON T.PA_Id = S.PA_Id AND T.DAT_Id = S.DAT_Id
       WHEN MATCHED AND (T.IJO_TypeIndex <> S.IJO_TypeIndex OR T.IJO_HcBleu <> S.IJO_HcBleu
            OR T.IJO_HpBleu <> S.IJO_HpBleu OR T.IJO_HcBlanc <> S.IJO_HcBlanc OR T.IJO_HpBlanc <> S.IJO_HpBlanc
            OR T.IJO_HcRouge <> S.IJO_HcRouge OR T.IJO_HpRouge <> S.IJO_HpRouge)
         THEN UPDATE SET T.IJO_TypeIndex = S.IJO_TypeIndex, T.IJO_HcBleu = S.IJO_HcBleu, T.IJO_HpBleu = S.IJO_HpBleu,
              T.IJO_HcBlanc = S.IJO_HcBlanc, T.IJO_HpBlanc = S.IJO_HpBlanc, T.IJO_HcRouge = S.IJO_HcRouge,
              T.IJO_HpRouge = S.IJO_HpRouge, T.FIS_Id = S.FIS_Id
       WHEN NOT MATCHED BY TARGET
         THEN INSERT (PA_Id, DAT_Id, IJO_TypeIndex, IJO_HcBleu, IJO_HpBleu, IJO_HcBlanc, IJO_HpBlanc,
              IJO_HcRouge, IJO_HpRouge, FIS_Id)
              VALUES (S.PA_Id, S.DAT_Id, S.IJO_TypeIndex, S.IJO_HcBleu, S.IJO_HpBleu, S.IJO_HcBlanc,
              S.IJO_HpBlanc, S.IJO_HcRouge, S.IJO_HpRouge, S.FIS_Id)
       OUTPUT $action INTO #Act (Act);""",
]

SQL_PMJ = [
    """CREATE TABLE #Stg (PA_Id INT NOT NULL, DAT_Id DATE NOT NULL, PMJ_PmaxVa INT NOT NULL, FIS_Id INT NOT NULL,
       PRIMARY KEY (PA_Id, DAT_Id));""",
    "INSERT INTO #Stg (PA_Id, DAT_Id, PMJ_PmaxVa, FIS_Id) VALUES (?, ?, ?, ?);",
    """MERGE dbo.T_PmaxJour_PMJ AS T USING #Stg AS S ON T.PA_Id = S.PA_Id AND T.DAT_Id = S.DAT_Id
       WHEN MATCHED AND T.PMJ_PmaxVa <> S.PMJ_PmaxVa
         THEN UPDATE SET T.PMJ_PmaxVa = S.PMJ_PmaxVa, T.FIS_Id = S.FIS_Id
       WHEN NOT MATCHED BY TARGET
         THEN INSERT (PA_Id, DAT_Id, PMJ_PmaxVa, FIS_Id) VALUES (S.PA_Id, S.DAT_Id, S.PMJ_PmaxVa, S.FIS_Id)
       OUTPUT $action INTO #Act (Act);""",
]

SQL_PQU = [
    """CREATE TABLE #Stg (PA_Id INT NOT NULL, PQU_TsUtc DATETIME2(0) NOT NULL, PQU_TsLocal DATETIME2(0) NOT NULL,
       DAT_Id DATE NOT NULL, QHE_Id TINYINT NOT NULL, PQU_PuissanceW INT NOT NULL, PQU_DonneeQuartReelle BIT NOT NULL,
       PQU_Nature NVARCHAR(12) NOT NULL, FIS_Id INT NOT NULL, PRIMARY KEY (PA_Id, PQU_TsUtc));""",
    """INSERT INTO #Stg (PA_Id, PQU_TsUtc, PQU_TsLocal, DAT_Id, QHE_Id, PQU_PuissanceW, PQU_DonneeQuartReelle,
       PQU_Nature, FIS_Id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);""",
    """MERGE dbo.T_PuissanceQuart_PQU AS T USING #Stg AS S ON T.PA_Id = S.PA_Id AND T.PQU_TsUtc = S.PQU_TsUtc
       WHEN MATCHED AND NOT (T.PQU_DonneeQuartReelle = 1 AND S.PQU_DonneeQuartReelle = 0)
            AND NOT (T.PQU_Nature = N'Réelle' AND S.PQU_Nature = N'Recalculée')
            AND (T.PQU_PuissanceW <> S.PQU_PuissanceW OR T.PQU_DonneeQuartReelle <> S.PQU_DonneeQuartReelle
                 OR T.PQU_Nature <> S.PQU_Nature)
         THEN UPDATE SET T.PQU_PuissanceW = S.PQU_PuissanceW, T.PQU_DonneeQuartReelle = S.PQU_DonneeQuartReelle,
              T.PQU_Nature = S.PQU_Nature, T.FIS_Id = S.FIS_Id
       WHEN NOT MATCHED BY TARGET
         THEN INSERT (PA_Id, PQU_TsUtc, PQU_TsLocal, DAT_Id, QHE_Id, PQU_PuissanceW, PQU_DonneeQuartReelle,
              PQU_Nature, FIS_Id)
              VALUES (S.PA_Id, S.PQU_TsUtc, S.PQU_TsLocal, S.DAT_Id, S.QHE_Id, S.PQU_PuissanceW,
              S.PQU_DonneeQuartReelle, S.PQU_Nature, S.FIS_Id)
       OUTPUT $action INTO #Act (Act);""",
]

SQL_FIS_CHERCHER = "SELECT FIS_Id, FIS_Sha256 FROM dbo.T_FichierSource_FIS WHERE PA_Id = ? AND FIS_DateTelechargement = ?;"
SQL_FIS_INSERER = """INSERT INTO dbo.T_FichierSource_FIS (PA_Id, FIS_DateTelechargement, FIS_NomFichier,
    FIS_TailleOctets, FIS_Sha256, FIS_Contenu) OUTPUT INSERTED.FIS_Id VALUES (?, ?, ?, ?, ?, ?);"""
SQL_FIS_REMPLACER = """UPDATE dbo.T_FichierSource_FIS SET FIS_NomFichier = ?, FIS_TailleOctets = ?, FIS_Sha256 = ?,
    FIS_Contenu = ?, FIS_DateImport = SYSUTCDATETIME() WHERE FIS_Id = ?;"""
SQL_JIM = """INSERT INTO dbo.T_JournalImport_JIM (FIS_Id, JIM_NomCsv, JIM_TypeDonnee, JIM_LignesLues,
    JIM_LignesChargees, JIM_LignesRejetees, JIM_PeriodeDebut, JIM_PeriodeFin, JIM_ControleEcart)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);"""
SQL_REJ = "INSERT INTO dbo.T_Rejet_REJ (FIS_Id, REJ_NomCsv, REJ_LigneBrute, REJ_Motif) VALUES (?, ?, ?, ?);"


def fusionner(cur, sql, pa_id, fis_id, lignes):
    """Charge `lignes` en table temporaire puis MERGE. Retourne (insérées, modifiées)."""
    cur.execute(sql[0])
    cur.execute("DELETE FROM #Act;")
    if lignes:
        cur.fast_executemany = True
        cur.executemany(sql[1], [(pa_id, *l, fis_id) for l in lignes])
        cur.fast_executemany = False
    cur.execute(sql[2])
    cur.execute("SELECT Act, COUNT(*) FROM #Act GROUP BY Act;")
    nb = dict(cur.fetchall())
    cur.execute("DROP TABLE #Stg;")
    return nb.get("INSERT", 0), nb.get("UPDATE", 0)


# ---------------------------------------------------------------- chargement

def preparer_jeux(csv_par_type):
    """Parse tous les CSV présents. Retourne (jeux, contexte de contrôle)."""
    jeux, ctx = {}, {}
    if "jour" in csv_par_type:
        lues, lignes, rejets = parser_jour(csv_par_type["jour"][1])
        jeux["jour"] = {"lues": lues, "lignes": lignes, "rejets": rejets,
                        "dates": [l[0] for l in lignes]}
        ctx["conso_jour"] = {j: k for j, k, _ in lignes}
    if "index" in csv_par_type:
        lues, lignes, rejets = parser_index(csv_par_type["index"][1])
        jeux["index"] = {"lues": lues, "lignes": lignes, "rejets": rejets, "dates": [l[0] for l in lignes]}
    if "pmax" in csv_par_type:
        lues, lignes, rejets, mensuelle, annuelle = parser_pmax(csv_par_type["pmax"][1])
        jeux["pmax"] = {"lues": lues, "lignes": lignes, "rejets": rejets, "dates": [l[0] for l in lignes],
                        "controle": controle_pmax(lignes, mensuelle, annuelle)}
    if "mensuel" in csv_par_type:
        mensuel = parser_mensuel(csv_par_type["mensuel"][1])
        jeux["mensuel"] = {"lues": len(mensuel), "lignes": [], "rejets": [], "dates": [],
                           "controle": controle_mensuel(mensuel, ctx.get("conso_jour", {}))}
    if "quart" in csv_par_type:
        lues, lignes, rejets, stats = parser_puissances(csv_par_type["quart"][1])
        controle = controle_quart(lignes, ctx.get("conso_jour", {}))
        pas15 = sorted(j for j, p in stats["pas"].items() if p == 15)
        if pas15:
            controle += " ; pas 15 min du %s (%d jours), 30 min avant" % (pas15[0].strftime("%d/%m/%Y"), len(pas15))
        jeux["quart"] = {"lues": lues, "lignes": lignes, "rejets": rejets,
                         "dates": [l[2] for l in lignes], "controle": controle}
    return jeux


def resumer(jeux, csv_par_type):
    for type_donnee, jeu in jeux.items():
        dates = jeu["dates"]
        log.info("%-8s lues=%d retenues=%d rejetées=%d période=%s→%s",
                 type_donnee, jeu["lues"], len(jeu["lignes"]), len(jeu["rejets"]),
                 min(dates) if dates else "-", max(dates) if dates else "-")
        if jeu.get("controle"):
            log.info("         contrôle : %s", jeu["controle"])
        motifs = defaultdict(int)
        for _, motif in jeu["rejets"]:
            motifs[motif] += 1
        for motif, n in sorted(motifs.items()):
            log.info("         rejet « %s » : %d", motif, n)


def importer(cnx, pa_id, nom_zip, contenu, date_telechargement, csv_par_type, jeux, forcer=False):
    sha = hashlib.sha256(contenu).digest()
    cur = cnx.cursor()
    try:
        cur.execute("SELECT 1 FROM dbo.T_PA_PA WHERE PA_Id = ?;", pa_id)
        if cur.fetchone() is None:
            raise SystemExit("Point d'accès inconnu : PA_Id = %s" % pa_id)

        cur.execute(SQL_FIS_CHERCHER, pa_id, date_telechargement)
        existant = cur.fetchone()
        if existant and bytes(existant[1]) == sha and not forcer:
            log.warning("Fichier identique déjà importé pour le %s (FIS_Id=%s) : rien à faire (--forcer pour rejouer)",
                        date_telechargement, existant[0])
            cnx.rollback()
            return
        if existant:
            fis_id = existant[0]
            cur.execute(SQL_FIS_REMPLACER, nom_zip, len(contenu), sha, contenu, fis_id)
            cur.execute("DELETE FROM dbo.T_Rejet_REJ WHERE FIS_Id = ?;", fis_id)
            cur.execute("DELETE FROM dbo.T_JournalImport_JIM WHERE FIS_Id = ?;", fis_id)
            log.info("Fichier du %s remplacé (FIS_Id=%s)", date_telechargement, fis_id)
        else:
            cur.execute(SQL_FIS_INSERER, pa_id, date_telechargement, nom_zip, len(contenu), sha, contenu)
            fis_id = cur.fetchone()[0]
            log.info("Fichier enregistré (FIS_Id=%s, %d octets)", fis_id, len(contenu))

        cur.execute(SQL_STG_ACTION)
        sql_par_type = {"jour": SQL_CJO, "index": SQL_IJO, "pmax": SQL_PMJ, "quart": SQL_PQU}
        for type_donnee in ("jour", "index", "pmax", "mensuel", "quart"):
            if type_donnee not in jeux:
                continue
            jeu = jeux[type_donnee]
            ins, maj = (0, 0)
            if type_donnee in sql_par_type:
                ins, maj = fusionner(cur, sql_par_type[type_donnee], pa_id, fis_id, jeu["lignes"])
            dates = jeu["dates"]
            cur.execute(SQL_JIM, fis_id, csv_par_type[type_donnee][0], type_donnee, jeu["lues"], ins + maj,
                        len(jeu["rejets"]), min(dates) if dates else None, max(dates) if dates else None,
                        (jeu.get("controle") or "")[:400] or None)
            if jeu["rejets"]:
                cur.fast_executemany = True
                cur.executemany(SQL_REJ, [(fis_id, csv_par_type[type_donnee][0], brute[:1000], motif[:200])
                                          for brute, motif in jeu["rejets"]])
                cur.fast_executemany = False
            log.info("%-8s insérées=%d modifiées=%d inchangées=%d rejetées=%d", type_donnee, ins, maj,
                     len(jeu["lignes"]) - ins - maj if type_donnee in sql_par_type else 0, len(jeu["rejets"]))
        cnx.commit()
        log.info("Import terminé.")
    except BaseException:
        cnx.rollback()
        log.error("Import annulé, base inchangée.")
        raise
    finally:
        cur.close()


def connecter(args):
    import pyodbc  # import tardif : inutile en --dry-run
    chaine = args.chaine_connexion or os.environ.get("DB_ELEC_ODBC") or (
        "DRIVER={ODBC Driver 18 for SQL Server};SERVER=%s;DATABASE=DB_Elec;"
        "Trusted_Connection=yes;TrustServerCertificate=yes;" % args.serveur)
    return pyodbc.connect(chaine, autocommit=False)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Charge un export EDF dans DB_Elec.")
    ap.add_argument("source", help="ZIP EDF ou dossier contenant les 5 CSV")
    ap.add_argument("--pa-id", type=int, required=True, help="PA_Id du point d'accès (T_PA_PA)")
    ap.add_argument("--date-telechargement", type=dt.date.fromisoformat,
                    default=dt.datetime.now(FUSEAU).date(), help="AAAA-MM-JJ (défaut : aujourd'hui)")
    ap.add_argument("--serveur", default="localhost")
    ap.add_argument("--chaine-connexion", default=None)
    ap.add_argument("--dry-run", action="store_true", help="analyse et contrôles sans toucher à la base")
    ap.add_argument("--forcer", action="store_true", help="rejouer un fichier identique déjà importé")
    ap.add_argument("-v", "--verbeux", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbeux else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")

    nom_zip, contenu, csv_par_type = lire_source(args.source)
    jeux = preparer_jeux(csv_par_type)
    resumer(jeux, csv_par_type)
    if args.dry_run:
        log.info("--dry-run : aucune écriture.")
        return 0
    cnx = connecter(args)
    try:
        importer(cnx, args.pa_id, nom_zip, contenu, args.date_telechargement, csv_par_type, jeux, args.forcer)
    finally:
        cnx.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
