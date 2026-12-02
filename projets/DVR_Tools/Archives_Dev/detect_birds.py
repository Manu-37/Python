#!/usr/bin/env python3
"""
Détection de PRÉSENCE d'oiseau dans un long plan fixe (au lieu de détecter du mouvement).

Principe : FFmpeg décode le clip et le réduit à 300x300 à 5 i/s ; un petit réseau
de neurones (MobileNet-SSD, 23 Mo, classe « bird ») tourne via OpenCV, sans torch ni GPU.
Un oiseau est détecté qu'il bouge, picore ou reste posé ; le vent dans les branches
ne compte pas. Les détections proches sont fusionnées, puis +1 s avant / +1 s après.

Sortie : <prefix>_birds.csv     (mesure brute : temps, confiance, taille ; permet --reuse)
         <prefix>_segments.csv  (mêmes colonnes que detect_events.py + max_conf)

Usage :
  python detect_birds.py clip.mov --start 600 --duration 300     # test sur 5 min
  python detect_birds.py clip.mov --reuse --conf 0.6              # re-régler sans re-décoder

Prérequis : OpenCV 4.x (OpenCV 5 ne sait plus lire ce format de modèle) :
  pip install "opencv-python==4.10.0.84"
Les deux fichiers du modèle sont téléchargés automatiquement dans le dossier « models »
à côté du script au premier lancement.
"""
import argparse, csv, json, math, os, subprocess, sys, urllib.request
import cv2
import numpy as np

SIZE = 300
BIRD_CLASS = 3  # indice de « bird » dans le modèle (classes VOC)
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
    return float(num) / float(den), float(j["format"]["duration"])


def tc(frame, fps):
    f = int(round(fps))
    h, r = divmod(frame, f * 3600)
    m, r = divmod(r, f * 60)
    s, ff = divmod(r, f)
    return f"{h:02d}:{m:02d}:{s:02d}:{ff:02d}"


def analyse(path, args, net):
    cmd = ["ffmpeg", "-v", "error"]
    if args.hwaccel:
        cmd += ["-hwaccel", args.hwaccel]
    if args.start:
        cmd += ["-ss", str(args.start)]
    cmd += ["-i", path]
    if args.duration:
        cmd += ["-t", str(args.duration)]
    cmd += ["-an", "-vf", f"fps={args.rate},scale={SIZE}:{SIZE},format=bgr24",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=SIZE * SIZE * 3 * 10)
    rows, i = [], 0
    nbytes = SIZE * SIZE * 3
    while True:
        buf = proc.stdout.read(nbytes)
        if len(buf) < nbytes:
            break
        frame = np.frombuffer(buf, np.uint8).reshape(SIZE, SIZE, 3)
        net.setInput(cv2.dnn.blobFromImage(frame, 0.007843, (SIZE, SIZE), 127.5))
        det = net.forward()[0, 0]
        conf, area = 0.0, 0.0
        for d in det:
            if int(d[1]) == BIRD_CLASS and d[2] > conf:
                conf = float(d[2])
                area = float(max(0.0, d[5] - d[3]) * max(0.0, d[6] - d[4]))
        rows.append((args.start + i / args.rate, conf, area))
        i += 1
        if i % 1000 == 0:
            print(f"  {rows[-1][0]/60:6.1f} min analysées…", file=sys.stderr)
    proc.wait()
    return rows


def segment(rows, args, total_dur):
    step = 1.0 / args.rate
    hits = [(t, c) for t, c, a in rows if c >= args.conf and a >= args.min_size]
    if not hits:
        return []
    groups = []  # [début, fin, nb de détections, confiance max]
    for t, c in hits:
        if groups and t - groups[-1][1] <= args.merge_gap:
            g = groups[-1]
            g[1], g[2], g[3] = t, g[2] + 1, max(g[3], c)
        else:
            groups.append([t, t, 1, c])
    groups = [g for g in groups if g[2] >= args.min_hits]
    padded = [(max(0.0, g[0] - args.margin), min(total_dur, g[1] + step + args.margin), g[3])
              for g in groups]
    merged = []
    for a, b, c in padded:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b), max(merged[-1][2], c))
        else:
            merged.append((a, b, c))
    return merged


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", help="préfixe de sortie (défaut : nom du clip)")
    ap.add_argument("--rate", type=float, default=5.0, help="images analysées par seconde")
    ap.add_argument("--conf", type=float, default=0.5, help="confiance mini d'une détection (0-1)")
    ap.add_argument("--min-size", type=float, default=0.0,
                    help="taille mini de l'oiseau, en part de l'image (ex. 0.01 = 1 %%)")
    ap.add_argument("--min-hits", type=int, default=2, help="détections mini pour un événement")
    ap.add_argument("--merge-gap", type=float, default=2.0,
                    help="écart max (s) entre deux détections pour ne faire qu'un événement")
    ap.add_argument("--margin", type=float, default=1.0, help="secondes avant/après")
    ap.add_argument("--hwaccel", default="", help="ex. cuda (le 4:2:2 passe souvent mal)")
    ap.add_argument("--start", type=float, default=0.0, help="début d'analyse (s)")
    ap.add_argument("--duration", type=float, default=0.0, help="durée d'analyse (s)")
    ap.add_argument("--reuse", action="store_true", help="réutiliser <prefix>_birds.csv")
    args = ap.parse_args()

    prefix = args.out or os.path.splitext(args.video)[0]
    raw_path = prefix + "_birds.csv"
    fps, dur = probe(args.video)
    print(f"{fps:.3f} i/s, {dur/60:.1f} min", file=sys.stderr)

    if args.reuse and os.path.exists(raw_path):
        with open(raw_path) as f:
            rows = [tuple(float(x) for x in r) for r in list(csv.reader(f))[1:]]
    else:
        rows = analyse(args.video, args, load_net())
        with open(raw_path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time_s", "bird_conf", "bird_area"])
            w.writerows(rows)

    segs = segment(rows, args, dur)
    seg_path = prefix + "_segments.csv"
    with open(seg_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["n", "start_frame", "end_frame", "start_tc", "end_tc",
                    "start_s", "end_s", "duration_s", "max_conf"])
        for n, (a, b, c) in enumerate(segs, 1):
            fa, fb = int(math.floor(a * fps)), int(math.ceil(b * fps))
            w.writerow([n, fa, fb, tc(fa, fps), tc(fb, fps),
                        f"{a:.2f}", f"{b:.2f}", f"{b-a:.2f}", f"{c:.2f}"])
    analysed = rows[-1][0] - rows[0][0] if rows else 0
    kept = sum(b - a for a, b, _ in segs)
    print(f"{len(segs)} segments, {kept:.0f} s conservées sur {analysed:.0f} s analysées -> {seg_path}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
