#!/usr/bin/env python3
r"""
pdf_ocr_to_txt.py

Convertit un PDF (pages scannees / images) en fichier texte via OCR (Tesseract),
avec nettoyage automatique du texte a la volee (voir nettoyer_page ci-dessous).

Prerequis systeme (a installer une seule fois) :
    - Tesseract OCR + le pack de langue francais
        Windows : installeur https://github.com/UB-Mannheim/tesseract/wiki
                  (cocher "French" dans les composants additionnels lors de l'install)
        macOS   : brew install tesseract tesseract-lang
        Linux   : sudo apt install tesseract-ocr tesseract-ocr-fra

    - Poppler (necessaire a pdf2image pour rasteriser les pages du PDF)
        Le chemin est deja pre-rempli dans ce script pour ce poste :
        E:\Programmes_Portables\poppler-26.07.0\Library\bin
        (aucune action requise si Poppler est bien a cet emplacement ;
        sinon passe --poppler-path "autre\chemin" ou --poppler-path ""
        pour utiliser le PATH systeme a la place)

Prerequis Python :
    pip install pytesseract pdf2image tqdm opencv-python-headless numpy

Utilisation :
    python pdf_ocr_to_txt.py mon_document.pdf
    python pdf_ocr_to_txt.py mon_document.pdf --out resultat.txt --lang fra --dpi 300
    python pdf_ocr_to_txt.py mon_document.pdf --titre "CES CHERS PETITS"

Options utiles :
    --start / --end        : traiter seulement une plage de pages (1-indexee),
                              pratique pour reprendre apres une interruption
                              ou tester sur 5 pages.
    --dpi                   : 300 est un bon compromis qualite/vitesse ; monter
                              a 400 si le texte source est petit ou l'OCR rate
                              des caracteres.
    --tesseract-cmd         : chemin explicite vers l'executable tesseract si
                              non trouve automatiquement.
    --titre                 : titre du livre tel qu'il apparait en en-tete de
                              page (ex: "CES CHERS PETITS"), pour que le
                              nettoyage puisse le supprimer. Sans cette
                              option, le reste du nettoyage s'applique quand
                              meme, seule la suppression d'en-tete est sautee.
    --garder-marqueurs-page : conserve "----- Page N -----" dans la sortie
                              (absent par defaut desormais, vu que le
                              nettoyage les retire).
    --pas-de-nettoyage      : desactive entierement la routine de nettoyage
                              et ecrit le texte OCR brut, tel quel.
    --pas-de-pretraitement  : desactive le pretraitement d'image (redressement
                              des lignes + aplatissement de l'eclairage)
                              applique avant l'OCR.
"""

import argparse
import re
import sys
from pathlib import Path


SENTENCE_END_RE = re.compile(r"[.!?:\u2026\u00bb\"]$")


def _mesurer_pentes(gris_plat):
    """Detecte les lignes de texte et renvoie, pour chacune, (y du centre,
    largeur, angle en degres). Utilise par _redresser_une_passe."""
    import cv2
    import numpy as np
    bw = cv2.threshold(gris_plat, 0, 255, cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
    # on dilate horizontalement pour souder lettres et mots en une ligne
    dil = cv2.dilate(bw, cv2.getStructuringElement(cv2.MORPH_RECT, (45, 3)))
    n, lab, st, _ = cv2.connectedComponentsWithStats(dil)
    H, W = gris_plat.shape
    pts = []
    for i in range(1, n):
        x, y, w, h, _a = st[i]
        if w < 0.2 * W or h > 0.1 * H or h < 8:
            continue
        ys, xs = np.where(lab == i)
        vx, vy, _, _ = cv2.fitLine(np.column_stack([xs, ys]).astype(np.float32),
                                   cv2.DIST_L2, 0, 0.01, 0.01).ravel()
        ang = np.degrees(np.arctan2(vy, vx))
        ang = ang - 180 if ang > 90 else (ang + 180 if ang < -90 else ang)
        if abs(ang) < 15:
            pts.append((y + h / 2, w, ang))
    return np.array(pts)


def _redresser_une_passe(gris):
    """Une passe de redressement : estime la pente des lignes en fonction de
    la hauteur dans la page (polynome), puis remappe l'image pour les rendre
    horizontales. Renvoie l'image inchangee si trop peu de lignes detectees
    (page courte, debut de chapitre...)."""
    import cv2
    import numpy as np
    plat = cv2.divide(gris, cv2.medianBlur(gris, 51), scale=255)
    pts = _mesurer_pentes(plat)
    if len(pts) < 4:
        return gris
    yc, w, ang = pts[:, 0], pts[:, 1], pts[:, 2]
    deg = 2 if len(pts) >= 8 else 1
    coef = np.polyfit(yc, ang, deg, w=w)
    # rejet des valeurs aberrantes puis nouvel ajustement
    ecart = np.abs(ang - np.polyval(coef, yc))
    ok = ecart < max(0.6, 2 * np.median(ecart))
    if ok.sum() >= deg + 2:
        coef = np.polyfit(yc[ok], ang[ok], deg, w=w[ok])
    H, W = gris.shape
    v = np.arange(H, dtype=np.float32)
    pente = np.tan(np.radians(np.polyval(coef, v))).astype(np.float32)
    X = np.tile(np.arange(W, dtype=np.float32), (H, 1))
    map_y = (v[:, None] + pente[:, None] * (X - W / 2.0)).astype(np.float32)
    return cv2.remap(gris, X, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def preparer_image(image_pil):
    """
    Prepare l'image d'une page avant l'OCR (deux corrections).

    1) Redressement des lignes. Les pages photographiees (et non scannees a
       plat) ont des lignes inclinees dont la pente change du haut vers le bas
       de la page : en bas, la derive depasse une interligne sur la largeur,
       et Tesseract saute ou melange des lignes entieres. On estime donc la
       pente des lignes selon la hauteur et on remappe l'image (2 passes : la
       seconde corrige le residu de la premiere). Mesure sur une page test :
       17,6 % d'erreurs de caracteres sans redressement, 0,6 % avec. Sans
       effet nefaste sur les scans propres (pente ~ 0).

    2) Aplatissement de l'eclairage. On divise l'image par son propre fond
       (flou median de grande taille) : fond uniformement blanc, texte noir.
       Sans cela, Tesseract (seuil global) ne trouve aucun texte sur les
       photos au fond orange et a l'eclairage inegal.
    """
    import cv2
    import numpy as np
    gris = cv2.cvtColor(np.array(image_pil.convert("RGB")), cv2.COLOR_RGB2GRAY)
    for _ in range(2):
        gris = _redresser_une_passe(gris)
    fond = cv2.medianBlur(gris, 51)
    return cv2.divide(gris, fond, scale=255)


def build_header_patterns(titre):
    """Construit les regex de detection d'en-tete pour un titre donne."""
    if not titre:
        return []
    t = re.escape(titre.strip())
    t = t.replace(r"\ ", r"\s+")
    return [
        re.compile(rf"^\s*\d{{1,4}}\s+{t}\s*$", re.IGNORECASE),
        re.compile(rf"^\s*{t}\s+\d{{1,4}}\s*$", re.IGNORECASE),
    ]


def nettoyer_page(texte_brut, header_patterns):
    """
    Nettoie le texte OCR d'UNE page pour produire des paragraphes lisibles.

    Corrige automatiquement :
        - suppression de l'en-tete titre/numero de page en haut de la page
          (ex: "10 CES CHERS PETITS" ou "CES CHERS PETITS 17"), si des
          header_patterns sont fournis (voir build_header_patterns)
        - suppression d'un numero de cahier de reliure isole en bas de page
        - recollement des mots coupes par un tiret de fin de ligne
          (Fran-\nçois -> François)
        - fusion des lignes en paragraphes (reflow), en detectant les debuts
          de paragraphe (dialogue introduit par un tiret cadratin, ou ligne
          suivant une ponctuation de fin de phrase)

    Ne corrige PAS (limitations connues, a traiter a la main) :
        - une lettrine (premiere capitale decorative) mal reconnue par l'OCR
        - des pages "non-contenu" (intercalaires, onglets...) generees par
          erreur lors de la creation du PDF
        - un paragraphe qui se poursuit d'une page a l'autre (il restera
          coupe en deux paragraphes au niveau du saut de page)
    """
    lines = texte_brut.split("\n")

    # --- suppression de l'en-tete ---
    # On le cherche dans les 4 premieres lignes non vides (et non la seule
    # premiere) : sur les pages photographiees, le bord sombre de la page
    # genere souvent une ligne de bruit au-dessus de l'en-tete. Quand l'en-tete
    # est trouve, on supprime aussi ce qui le precede (c'est forcement du bruit).
    vues = 0
    for idx, line in enumerate(lines):
        if line.strip() == "":
            continue
        if any(p.match(line.strip()) for p in header_patterns):
            lines = lines[idx + 1:]
            break
        vues += 1
        if vues >= 4:
            break

    # --- suppression d'un numero de cahier isole (derniere ligne non vide) ---
    for idx in range(len(lines) - 1, -1, -1):
        if lines[idx].strip() == "":
            continue
        if re.fullmatch(r"\d{1,3}", lines[idx].strip()):
            lines = lines[:idx] + lines[idx + 1:]
        break

    # --- fusion des lignes en paragraphes ---
    # Une ligne vide produite par l'OCR n'est PAS toujours une fin de
    # paragraphe (sur les photos, Tesseract en insere au milieu d'un
    # paragraphe), et inversement une fin de paragraphe n'a pas toujours de
    # ligne vide. On combine donc plusieurs indices :
    #   - une ligne qui commence par une minuscule est la suite de la precedente
    #   - une ligne courte qui termine une phrase (le "CR orphelin") marque la
    #     fin d'un paragraphe : toutes les autres lignes sont justifiees, donc
    #     pleines
    #   - un titre en capitales ne fusionne jamais avec ce qui suit
    non_vides = sorted(len(l.strip()) for l in lines if l.strip())
    largeur_ref = non_vides[int(len(non_vides) * 0.85)] if len(non_vides) >= 5 else 0

    paragraphs = []
    current = ""
    prev_len = 0
    saut = False
    for raw_line in lines:
        line = raw_line.strip()

        if line == "":
            saut = True
            continue

        fin_phrase = bool(SENTENCE_END_RE.search(current))
        ligne_courte = largeur_ref and prev_len < 0.75 * largeur_ref

        if current == "":
            current = line
        elif current.endswith("-") and line[:1].islower():
            # mot coupe en fin de ligne (Fran- + çois -> François)
            current = current[:-1] + line
        elif current.endswith("-"):
            # trait d'union conserve (Saint- + Nicolas -> Saint-Nicolas)
            current = current + line
        elif current.isupper():
            # titre en capitales (CHAPITRE PREMIER) : jamais fusionne
            paragraphs.append(current)
            current = line
        elif line[:1].islower() and not fin_phrase:
            # suite de phrase
            current = current + " " + line
        elif saut:
            paragraphs.append(current)
            current = line
        elif fin_phrase and (line.startswith(("\u2014", "\u00ab", "-"))
                             or (ligne_courte and line[:1].isupper())):
            # dialogue/citation, ou nouveau paragraphe apres une ligne courte
            paragraphs.append(current)
            current = line
        else:
            current = current + " " + line
        prev_len = len(line)
        saut = False

    if current:
        paragraphs.append(current)

    return "\n\n".join(paragraphs)


def main():
    parser = argparse.ArgumentParser(description="OCR d'un PDF vers un fichier texte, avec nettoyage")
    parser.add_argument("pdf_path", type=Path, help="Chemin vers le PDF source")
    parser.add_argument("--out", type=Path, default=None,
                         help="Chemin du .txt de sortie (defaut: meme nom que le PDF)")
    parser.add_argument("--lang", default="fra",
                         help="Langue(s) Tesseract, ex: fra ou fra+eng (defaut: fra)")
    parser.add_argument("--dpi", type=int, default=300,
                         help="Resolution de rasterisation (defaut: 300)")
    parser.add_argument("--start", type=int, default=1,
                         help="Premiere page a traiter, 1-indexee (defaut: 1)")
    parser.add_argument("--end", type=int, default=None,
                         help="Derniere page a traiter, incluse (defaut: derniere page)")
    parser.add_argument("--titre", type=str, default=None,
                         help='Titre du livre tel qu\'il apparait en en-tete de page, '
                              'ex: "CES CHERS PETITS" (pour que le nettoyage le supprime)')
    parser.add_argument("--garder-marqueurs-page", action="store_true",
                         help="Conserve ----- Page N ----- dans la sortie")
    parser.add_argument("--pas-de-nettoyage", action="store_true",
                         help="Desactive la routine de nettoyage, ecrit le texte OCR brut")
    parser.add_argument("--pas-de-pretraitement", action="store_true",
                         help="Desactive le pretraitement d'image avant l'OCR")
    parser.add_argument("--tesseract-cmd", type=str,
                         default=r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                         help="Chemin vers tesseract.exe. Pre-rempli pour ce poste ; "
                              "passe une autre valeur si besoin, ou "
                              "--tesseract-cmd \"\" pour utiliser le PATH systeme.")
    parser.add_argument("--poppler-path", type=str,
                         default=r"E:\Programmes_Portables\poppler-26.07.0\Library\bin",
                         help="Chemin vers le dossier bin de Poppler. Pre-rempli pour "
                              "ce poste ; passe une autre valeur si besoin, ou "
                              "--poppler-path \"\" pour utiliser le PATH systeme.")
    args = parser.parse_args()
    if args.poppler_path == "":
        args.poppler_path = None
    if args.tesseract_cmd == "":
        args.tesseract_cmd = None

    if not args.titre and not args.pas_de_nettoyage:
        print('Info : pas de --titre fourni, la suppression d\'en-tete de page sera sautee '
              '(le reste du nettoyage s\'applique quand meme).')

    try:
        import pytesseract
        from pdf2image import convert_from_path
        from tqdm import tqdm
        if not args.pas_de_pretraitement:
            import cv2, numpy  # noqa: F401
    except ImportError as e:
        print(f"Module manquant : {e}")
        print("Installe les dependances avec :")
        print("    pip install pytesseract pdf2image tqdm opencv-python-headless numpy")
        sys.exit(1)

    if args.tesseract_cmd:
        pytesseract.pytesseract.tesseract_cmd = args.tesseract_cmd

    if not args.pdf_path.exists():
        print(f"Fichier introuvable : {args.pdf_path}")
        sys.exit(1)

    out_path = args.out or args.pdf_path.with_suffix(".txt")
    header_patterns = build_header_patterns(args.titre)

    # On rasterise page par page (first_page/last_page) plutot que tout le PDF
    # d'un coup : ca evite de charger 236 images pleine resolution en RAM en
    # meme temps, ce qui peut planter sur une machine avec peu de memoire.
    print(f"Ouverture de {args.pdf_path.name} ...")
    from pdf2image.pdf2image import pdfinfo_from_path
    info = pdfinfo_from_path(str(args.pdf_path), poppler_path=args.poppler_path)
    total_pages = info["Pages"]
    end_page = args.end or total_pages

    print(f"PDF de {total_pages} page(s). Traitement des pages {args.start} a {end_page}.")

    failed_pages = []   # pages en erreur technique
    empty_pages = []    # pages ou l'OCR n'a trouve aucun texte

    # Ecriture au fil de l'eau : chaque page est ecrite des qu'elle est lue,
    # donc une interruption ou un plantage ne fait rien perdre.
    with open(out_path, "w", encoding="utf-8") as f_out:
        for page_num in tqdm(range(args.start, end_page + 1), desc="OCR en cours", unit="page"):
            try:
                images = convert_from_path(
                    str(args.pdf_path),
                    dpi=args.dpi,
                    first_page=page_num,
                    last_page=page_num,
                    poppler_path=args.poppler_path,
                )
                if not images:
                    failed_pages.append(page_num)
                    continue

                image = images[0]
                if not args.pas_de_pretraitement:
                    image = preparer_image(image)
                texte = pytesseract.image_to_string(image, lang=args.lang)

                if texte.strip() == "":
                    empty_pages.append(page_num)
                    tqdm.write(f"Page {page_num} : aucun texte reconnu.")
                    continue

                if not args.pas_de_nettoyage:
                    texte = nettoyer_page(texte, header_patterns)

                if args.garder_marqueurs_page:
                    f_out.write(f"\n\n----- Page {page_num} -----\n\n{texte}")
                else:
                    f_out.write(texte + "\n\n")
                f_out.flush()
            except Exception as e:
                tqdm.write(f"Erreur page {page_num} : {e}")
                failed_pages.append(page_num)

    print(f"\nTermine. Texte ecrit dans : {out_path}")
    if empty_pages:
        print(f"Attention, {len(empty_pages)} page(s) sans aucun texte reconnu : {empty_pages}")
    if failed_pages:
        print(f"Attention, {len(failed_pages)} page(s) en erreur : {failed_pages}")
    if empty_pages or failed_pages:
        print("Tu peux relancer uniquement une plage avec --start/--end, "
              "eventuellement avec --dpi plus eleve.")

if __name__ == "__main__":
    main()