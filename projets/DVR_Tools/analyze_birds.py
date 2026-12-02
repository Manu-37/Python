#!/usr/bin/env python3
"""
Détection combinée sur un long plan fixe : le MOUVEMENT propose, l'OISEAU vérifie.

1. Mouvement (soustraction de fond, comme detect_events.py) : propose des candidats.
   Rappel élevé, mais le vent dans les branches fait aussi des candidats.
2. Un détecteur d'oiseaux (MobileNet-SSD via OpenCV 4.x) ne tourne QUE pendant les
   candidats (gain de temps). Sur chaque image, il voit l'image entière (écrasée en
   carré) ET trois recadrages carrés non déformés (une pose de face/debout est mal
   reconnue quand l'image est écrasée).
3. Un candidat n'est conservé que si au moins un oiseau y est détecté. Les bornes sont
   ajustées : le début ne remonte pas plus de --lead s avant la 1re détection, la fin
   ne dépasse pas --tail s après la dernière. Puis marges de 1 s.

Les candidats sans oiseau ne sont pas jetés : ils vont dans <prefix>_non_verifies.csv,
à parcourir en diagonale si l'on craint des oubli.

Sortie : <prefix>_combo.csv        mesures brutes (permet --reuse)
         <prefix>_segments.csv     événements retenus (colonnes habituelles + n_hits, max_conf)
         <prefix>_non_verifies.csv candidats sans oiseau détecté
         <prefix>_segments_llc.csv      les mêmes, au format d'import de LosslessCut
         <prefix>_non_verifies_llc.csv  (début,fin,étiquette en secondes, sans en-tête)
Le choix se fait avec --outputfmt : csv (détaillé), llc (LosslessCut) ou both (défaut).

Profils : --profile close (défaut) = gros plan : le mouvement propose, un détecteur d'oiseaux valide.
          --profile wide = plan large, petits oiseaux : le détecteur d'oiseaux ne les voit pas, on garde donc
          toute activité soutenue (mouvement faible mais continu : seuil 0,05 % de l'image, trou max 4 s,
          au moins 8 échantillons actifs). Aucune vérification : les faux positifs (vent, objets au premier
          plan) sont possibles, à relire. En mode wide, la colonne n_hits = nombre d'échantillons actifs.
          En wide, deux clips séparés par moins de 5 s (--join-gap) sont fusionnés en un seul : un oiseau qui
          picore presque sans bouger fait chuter le mouvement et coupait le clip en deux.
          Les valeurs des deux profils se surchargent avec --min-area, --merge-gap, --min-active,
          --join-gap, --verify.

Extraction automatique (sans LosslessCut) : --cut découpe les événements retenus avec FFmpeg en
copie directe (aucun réencodage, aucune perte), un fichier par événement, dans <prefix>_clips
(ou --cut-dir). --cut-unverified fait de même pour les candidats sans oiseau (sous-dossier
a_verifier). Les coupes tombent sur des images clés : un clip peut commencer un peu avant la
borne demandée ; la marge de 1 s absorbe cet écart. Les fichiers existants ne sont pas écrasés.

Prérequis : OpenCV 4.x (pip install "opencv-python==4.10.0.84"), FFmpeg dans le PATH.
Usage :
  python analyze_birds.py clip.mov --start 600 --duration 300 --out ...\\test
  python analyze_birds.py clip.mov --reuse --out ...\\test --tail 2 --lead 4
  python analyze_birds.py clip.mov --outputfmt llc     # seulement les CSV pour LosslessCut
  python analyze_birds.py clip.mov --cut               # analyse + extraction des clips (gros plan)
  python analyze_birds.py clip.mov --profile wide --cut   # plan large, petits oiseaux
  python analyze_birds.py clip.mov --reuse --cut       # ré-extraire sans ré-analyser
Dans LosslessCut : ouvrir le clip, puis File > Import project > CSV, vérifier, exporter.
Les secondes sont celles du fichier (depuis son début), pas celles de la timeline Resolve.
"""
import argparse, csv, json, math, os, subprocess, sys, urllib.request
import cv2
import numpy as np

SIZE = 300
BIRD_CLASS = 3
MODELS = {
    "deploy.prototxt":
        "https://raw.githubusercontent.com/chuanqi305/MobileNet-SSD/master/deploy.prototxt",
    "mobilenet_iter_73000.caffemodel":
        "https://github.com/chuanqi305/MobileNet-SSD/raw/master/mobilenet_iter_73000.caffemodel",
}


def load_net():
    if not hasattr(cv2.dnn, "readNetFromCaffe"):
        sys.exit("Cette version d'OpenCV (%s) ne lit pas le modèle. Installez la 4.x :\n"
                 '  pip install "opencv-python==4.10.0.84"' % cv2.__version__)
    mdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
    os.makedirs(mdir, exist_ok=True)
    for name, url in MODELS.items():
        dest = os.path.join(mdir, name)
        if not os.path.exists(dest) or os.path.getsize(dest) < 1000:
            print(f"Téléchargement de {name}…", file=sys.stderr)
            urllib.request.urlretrieve(url, dest)
    return cv2.dnn.readNetFromCaffe(os.path.join(mdir, "deploy.prototxt"),
                                    os.path.join(mdir, "mobilenet_iter_73000.caffemodel"))


def probe(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate:format=duration",
        "-of", "json", path])
    j = json.loads(out)
    s = j["streams"][0]
    num, den = s["r_frame_rate"].split("/")
    return int(s["width"]), int(s["height"]), float(num) / float(den), float(j["format"]["duration"])


def tc(frame, fps):
    f = int(round(fps))
    h, r = divmod(frame, f * 3600)
    m, r = divmod(r, f * 60)
    s, ff = divmod(r, f)
    return f"{h:02d}:{m:02d}:{s:02d}:{ff:02d}"


def bird_conf(net, img):
    net.setInput(cv2.dnn.blobFromImage(img, 0.007843, (SIZE, SIZE), 127.5))
    det = net.forward()[0, 0]
    return max([float(d[2]) for d in det if int(d[1]) == BIRD_CLASS] or [0.0])


def analyse(path, args, src_w, src_h):
    W = args.width
    H = int(round(src_h * W / src_w / 2) * 2)
    net = load_net() if args.verify == "birds" else None
    cmd = ["ffmpeg", "-v", "error"]
    if args.hwaccel:
        cmd += ["-hwaccel", args.hwaccel]
    if args.start:
        cmd += ["-ss", str(args.start)]
    cmd += ["-i", path]
    if args.duration:
        cmd += ["-t", str(args.duration)]
    cmd += ["-an", "-vf", f"fps={args.rate},scale={W}:{H},format=bgr24",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=W * H * 3 * 4)
    bg = cv2.createBackgroundSubtractorMOG2(
        history=int(args.rate * 60), varThreshold=25, detectShadows=False)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    mw, mh = 480, int(round(H * 480 / W))
    xs = [int(round(k * (W - H) / 2)) for k in range(3)] if W > H else [0]
    gate_n = int(args.gate_s * args.rate)
    rows, i, since_motion, ssd_calls = [], 0, 10 ** 9, 0
    while True:
        buf = proc.stdout.read(W * H * 3)
        if len(buf) < W * H * 3:
            break
        frame = np.frombuffer(buf, np.uint8).reshape(H, W, 3)
        small = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(frame, (mw, mh), interpolation=cv2.INTER_AREA),
                                              cv2.COLOR_BGR2GRAY), (5, 5), 0)
        mask = cv2.morphologyEx(bg.apply(small, learningRate=0.002), cv2.MORPH_OPEN, kernel)
        ratio = cv2.countNonZero(mask) / float(mw * mh)
        since_motion = 0 if ratio >= args.gate else since_motion + 1
        conf = -1.0  # -1 = détecteur d'oiseaux non lancé
        if net is not None and since_motion <= gate_n:
            ssd_calls += 1
            conf = bird_conf(net, cv2.resize(frame, (SIZE, SIZE), interpolation=cv2.INTER_AREA))
            for x in xs:
                conf = max(conf, bird_conf(net, cv2.resize(frame[:, x:x + H], (SIZE, SIZE),
                                                           interpolation=cv2.INTER_AREA)))
        rows.append((args.start + i / args.rate, ratio, conf))
        i += 1
        if i % 1000 == 0:
            print(f"  {rows[-1][0]/60:6.1f} min analysées ({ssd_calls} images passées au détecteur d'oiseaux)…",
                  file=sys.stderr)
    proc.wait()
    return rows


def motion_candidates(rows, args, total_dur):
    """Candidats de mouvement : (début, fin, nombre d'échantillons actifs)."""
    step = 1.0 / args.rate
    groups, in_ev, start, last, n = [], False, 0.0, 0.0, 0
    for k, (t, r, _) in enumerate(rows):
        if k < args.warmup:
            continue
        edge = t < args.edge_skip or t > total_dur - args.edge_skip   # début/fin de clip ignorés
        active = r >= args.min_area and not edge
        if not in_ev:
            if active:
                in_ev, start, last, n = True, t, t, 1
        elif active:
            last, n = t, n + 1
        elif t - last > args.merge_gap:
            groups.append((start, last + step, n))
            in_ev = False
    if in_ev:
        groups.append((start, last + step, n))
    return [(a, b, n) for a, b, n in groups if b - a >= args.min_dur and n >= args.min_active]


def build(rows, args, total_dur):
    step = 1.0 / args.rate
    kept, unverified = [], []
    for a, b, n_active in motion_candidates(rows, args, total_dur):
        if args.verify == "none":      # plans larges : on garde toute activité soutenue
            kept.append((a, b, n_active, 0.0))
            continue
        hits = [t for t, _, c in rows if a - 2.0 <= t <= b + 2.0 and c >= args.conf]
        peak = max([c for t, _, c in rows if a - 2.0 <= t <= b + 2.0] or [0.0])
        if len(hits) >= args.min_hits:
            s = max(a, hits[0] - args.lead)
            e = min(b, hits[-1] + step + args.tail)
            kept.append((s, e, len(hits), peak))
        else:
            unverified.append((a, b, 0, peak))

    def pad_merge(items):
        out = []
        for s, e, n, c in items:
            s, e = max(0.0, s - args.margin), min(total_dur, e + args.margin)
            if out and s - out[-1][1] <= args.join_gap:
                out[-1] = (out[-1][0], max(out[-1][1], e), out[-1][2] + n, max(out[-1][3], c))
            else:
                out.append((s, e, n, c))
        return out

    return pad_merge(kept), pad_merge(unverified)


def write_segments(path, segs, fps):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["n", "start_frame", "end_frame", "start_tc", "end_tc",
                    "start_s", "end_s", "duration_s", "n_hits", "max_conf"])
        for n, (a, b, nh, c) in enumerate(segs, 1):
            fa, fb = int(math.floor(a * fps)), int(math.ceil(b * fps))
            w.writerow([n, fa, fb, tc(fa, fps), tc(fb, fps),
                        f"{a:.2f}", f"{b:.2f}", f"{b-a:.2f}", nh, f"{c:.2f}"])


def write_llc(path, segs, fps, prefix):
    """CSV d'import LosslessCut : début,fin,étiquette (secondes, sans en-tête)."""
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        for n, (a, b, nh, c) in enumerate(segs, 1):
            label = f"{prefix}{n:03d}_{tc(int(math.floor(a * fps)), fps).replace(':', '-')}"
            w.writerow([f"{a:.3f}", f"{b:.3f}", label])


def cut_segments(video, segs, outdir, fps, prefix=""):
    """Extrait chaque segment avec FFmpeg en copie directe (sans réencodage).
    -ss avant -i : saut rapide à l'image clé précédente, le clip peut donc démarrer un peu avant."""
    os.makedirs(outdir, exist_ok=True)
    stem, ext = os.path.splitext(os.path.basename(video))
    done = skipped = failed = 0
    for n, (a, b, _, _) in enumerate(segs, 1):
        label = tc(int(math.floor(a * fps)), fps).replace(":", "-")
        out = os.path.join(outdir, f"{stem}_{prefix}{n:03d}_{label}{ext}")
        if os.path.exists(out):
            skipped += 1
            continue
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
               "-ss", f"{a:.3f}", "-i", video, "-t", f"{b - a:.3f}",
               "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
               "-avoid_negative_ts", "make_zero", out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0 or not os.path.exists(out):
            failed += 1
            print(f"  échec segment {n} ({a:.1f}-{b:.1f} s) : {r.stderr.strip()[:200]}", file=sys.stderr)
        else:
            done += 1
        if n % 20 == 0:
            print(f"  {n}/{len(segs)} segments traités…", file=sys.stderr)
    print(f"Extraction dans {outdir} : {done} clips écrits, {skipped} déjà présents, {failed} échecs",
          file=sys.stderr)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", help="préfixe de sortie (défaut : nom du clip)")
    ap.add_argument("--rate", type=float, default=5.0, help="images analysées par seconde")
    ap.add_argument("--width", type=int, default=800, help="largeur de travail en px")
    ap.add_argument("--profile", choices=["close", "wide"], default="close",
                    help="close = gros plan (défaut) ; wide = plan large, petits oiseaux (mouvement seul, seuils bas)")
    ap.add_argument("--min-area", type=float, default=None,
                    help="mouvement : part de l'image qui change (close 0.01, wide 0.0005)")
    ap.add_argument("--merge-gap", type=float, default=None,
                    help="mouvement : écart max entre deux détections, en s (close 1.5, wide 4)")
    ap.add_argument("--min-active", type=int, default=None,
                    help="mouvement : échantillons actifs mini dans un candidat (close 1, wide 8)")
    ap.add_argument("--join-gap", type=float, default=None,
                    help="fusionner deux clips séparés par moins de ce nombre de secondes (close 0, wide 5)")
    ap.add_argument("--edge-skip", type=float, default=0.0,
                    help="ignorer l'activité dans les N premières et dernières secondes du clip "
                         "(gestes à l'arrivée/au départ de la caméra ; 0 = désactivé, défaut)")
    ap.add_argument("--verify", choices=["birds", "none"], default=None,
                    help="birds = valider chaque candidat par détection d'oiseau (close) ; none = sans (wide)")
    ap.add_argument("--min-dur", type=float, default=0.4, help="mouvement : durée mini d'un candidat (s)")
    ap.add_argument("--gate", type=float, default=0.003,
                    help="le détecteur d'oiseaux ne tourne que si le mouvement dépasse cette part")
    ap.add_argument("--gate-s", type=float, default=3.0, help="… et pendant ce nombre de s après")
    ap.add_argument("--conf", type=float, default=0.5, help="oiseau : confiance mini")
    ap.add_argument("--min-hits", type=int, default=1, help="oiseau : détections mini pour valider un candidat")
    ap.add_argument("--lead", type=float, default=3.0, help="début au plus --lead s avant la 1re détection")
    ap.add_argument("--tail", type=float, default=1.5, help="fin au plus --tail s après la dernière détection")
    ap.add_argument("--margin", type=float, default=1.0, help="marge avant/après (s)")
    ap.add_argument("--outputfmt", choices=["csv", "llc", "both"], default="both",
                    help="csv = détaillé ; llc = import LosslessCut ; both = les deux (défaut)")
    ap.add_argument("--cut", action="store_true",
                    help="extraire les événements retenus avec FFmpeg (copie directe, un fichier par événement)")
    ap.add_argument("--cut-unverified", action="store_true",
                    help="extraire aussi les candidats sans oiseau (sous-dossier a_verifier)")
    ap.add_argument("--cut-dir", help="dossier des clips (défaut : <prefix>_clips)")
    ap.add_argument("--warmup", type=int, default=25)
    ap.add_argument("--hwaccel", default="")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--duration", type=float, default=0.0)
    ap.add_argument("--reuse", action="store_true", help="réutiliser <prefix>_combo.csv")
    args = ap.parse_args()
    defaults = {"close": dict(min_area=0.01, merge_gap=1.5, min_active=1, join_gap=0.0, verify="birds"),
                "wide": dict(min_area=0.0005, merge_gap=4.0, min_active=8, join_gap=5.0, verify="none")}[args.profile]
    for key, val in defaults.items():
        if getattr(args, key) is None:
            setattr(args, key, val)

    prefix = args.out or os.path.splitext(args.video)[0]
    raw = prefix + "_combo.csv"
    src_w, src_h, fps, dur = probe(args.video)
    print(f"{src_w}x{src_h} @ {fps:.3f} i/s, {dur/60:.1f} min", file=sys.stderr)
    if args.reuse and os.path.exists(raw):
        data = open(raw, "rb").read()
        try:                      # fichiers récents : UTF-8 ; anciens fichiers écrits sous Windows : cp1252
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("cp1252", errors="replace")
        rows = [tuple(float(x) for x in r) for r in list(csv.reader(text.splitlines()))[1:] if r]
    else:
        rows = analyse(args.video, args, src_w, src_h)
        with open(raw, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["time_s", "motion_ratio", "bird_conf(-1=non_lance)"])
            w.writerows(rows)

    kept, unver = build(rows, args, dur)
    written = []
    if args.outputfmt in ("csv", "both"):
        write_segments(prefix + "_segments.csv", kept, fps)
        write_segments(prefix + "_non_verifies.csv", unver, fps)
        written += [prefix + "_segments.csv", prefix + "_non_verifies.csv"]
    if args.outputfmt in ("llc", "both"):
        write_llc(prefix + "_segments_llc.csv", kept, fps, "ev")
        write_llc(prefix + "_non_verifies_llc.csv", unver, fps, "a_verifier")
        written += [prefix + "_segments_llc.csv", prefix + "_non_verifies_llc.csv"]
    analysed = rows[-1][0] - rows[0][0] if rows else 0
    if args.verify == "none":
        print(f"Profil {args.profile} : {len(kept)} plages d'activité ({sum(b-a for a,b,_,_ in kept):.0f} s sur "
              f"{analysed:.0f} s analysées), sans vérification d'oiseau", file=sys.stderr)
    else:
        print(f"{len(kept)} événements avec oiseau ({sum(b-a for a,b,_,_ in kept):.0f} s sur {analysed:.0f} s analysées) "
              f"; {len(unver)} candidats sans oiseau", file=sys.stderr)
    print("Fichiers écrits : " + ", ".join(written), file=sys.stderr)
    if args.cut or args.cut_unverified:
        outdir = args.cut_dir or (prefix + "_clips")
        if args.cut:
            cut_segments(args.video, kept, outdir, fps)
        if args.cut_unverified:
            cut_segments(args.video, unver, os.path.join(outdir, "a_verifier"), fps, "v")


if __name__ == "__main__":
    main()
