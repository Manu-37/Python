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

Prérequis : OpenCV 4.x (pip install "opencv-python==4.10.0.84"), FFmpeg dans le PATH.
Usage :
  python detect_combined.py clip.mov --start 600 --duration 300 --out ...\\test
  python detect_combined.py clip.mov --reuse --out ...\\test --tail 2 --lead 4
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
    net = load_net()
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
        if since_motion <= gate_n:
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


def motion_candidates(rows, args):
    step = 1.0 / args.rate
    groups, in_ev, start, last = [], False, 0.0, 0.0
    for k, (t, r, _) in enumerate(rows):
        if k < args.warmup:
            continue
        if not in_ev:
            if r >= args.min_area:
                in_ev, start, last = True, t, t
        elif r >= args.min_area:
            last = t
        elif t - last > args.merge_gap:
            groups.append((start, last + step))
            in_ev = False
    if in_ev:
        groups.append((start, last + step))
    return [(a, b) for a, b in groups if b - a >= args.min_dur]


def build(rows, args, total_dur):
    step = 1.0 / args.rate
    kept, unverified = [], []
    for a, b in motion_candidates(rows, args):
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
            if out and s <= out[-1][1]:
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", help="préfixe de sortie (défaut : nom du clip)")
    ap.add_argument("--rate", type=float, default=5.0, help="images analysées par seconde")
    ap.add_argument("--width", type=int, default=800, help="largeur de travail en px")
    ap.add_argument("--min-area", type=float, default=0.01, help="mouvement : part de l'image qui change")
    ap.add_argument("--merge-gap", type=float, default=1.5, help="mouvement : écart max entre deux détections (s)")
    ap.add_argument("--min-dur", type=float, default=0.4, help="mouvement : durée mini d'un candidat (s)")
    ap.add_argument("--gate", type=float, default=0.003,
                    help="le détecteur d'oiseaux ne tourne que si le mouvement dépasse cette part")
    ap.add_argument("--gate-s", type=float, default=3.0, help="… et pendant ce nombre de s après")
    ap.add_argument("--conf", type=float, default=0.5, help="oiseau : confiance mini")
    ap.add_argument("--min-hits", type=int, default=1, help="oiseau : détections mini pour valider un candidat")
    ap.add_argument("--lead", type=float, default=3.0, help="début au plus --lead s avant la 1re détection")
    ap.add_argument("--tail", type=float, default=1.5, help="fin au plus --tail s après la dernière détection")
    ap.add_argument("--margin", type=float, default=1.0, help="marge avant/après (s)")
    ap.add_argument("--warmup", type=int, default=25)
    ap.add_argument("--hwaccel", default="")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--duration", type=float, default=0.0)
    ap.add_argument("--reuse", action="store_true", help="réutiliser <prefix>_combo.csv")
    args = ap.parse_args()

    prefix = args.out or os.path.splitext(args.video)[0]
    raw = prefix + "_combo.csv"
    src_w, src_h, fps, dur = probe(args.video)
    print(f"{src_w}x{src_h} @ {fps:.3f} i/s, {dur/60:.1f} min", file=sys.stderr)
    if args.reuse and os.path.exists(raw):
        with open(raw) as f:
            rows = [tuple(float(x) for x in r) for r in list(csv.reader(f))[1:]]
    else:
        rows = analyse(args.video, args, src_w, src_h)
        with open(raw, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time_s", "motion_ratio", "bird_conf(-1=non lancé)"])
            w.writerows(rows)

    kept, unver = build(rows, args, dur)
    write_segments(prefix + "_segments.csv", kept, fps)
    write_segments(prefix + "_non_verifies.csv", unver, fps)
    analysed = rows[-1][0] - rows[0][0] if rows else 0
    print(f"{len(kept)} événements avec oiseau ({sum(b-a for a,b,_,_ in kept):.0f} s sur {analysed:.0f} s analysées) "
          f"-> {prefix}_segments.csv ; {len(unver)} candidats sans oiseau -> {prefix}_non_verifies.csv",
          file=sys.stderr)


if __name__ == "__main__":
    main()
