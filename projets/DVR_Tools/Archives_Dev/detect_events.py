#!/usr/bin/env python3
"""
Détection d'événements (entrée d'un sujet dans le champ) sur un long plan fixe.

Principe : FFmpeg décode le clip, le réduit (480 px de large, 5 i/s, gris) et
envoie les images à OpenCV. Un soustracteur de fond (MOG2) mesure la part de
l'image qui change. Quand cette part dépasse un seuil, on est dans un événement.
Les événements proches sont fusionnés, puis on ajoute 1 s avant et 1 s après.

Sortie : <prefix>_segments.csv (images/timecodes sur la base du fps source)
         <prefix>_activity.csv (mesure brute, permet de re-régler sans re-décoder)

Usage :
  python detect_events.py clip.mov                       # première passe
  python detect_events.py clip.mov --reuse --min-area 0.02   # re-régler seuil
  python detect_events.py clip.mov --start 600 --duration 300  # test sur 5 min
"""
import argparse, csv, json, math, os, subprocess, sys
import cv2
import numpy as np


GRID_W, GRID_H = 32, 18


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


def analyse(path, args, src_w, src_h):
    W = args.width
    H = int(round(src_h * W / src_w / 2) * 2)
    cmd = ["ffmpeg", "-v", "error"]
    if args.hwaccel:
        cmd += ["-hwaccel", args.hwaccel]
    if args.start:
        cmd += ["-ss", str(args.start)]
    cmd += ["-i", path]
    if args.duration:
        cmd += ["-t", str(args.duration)]
    cmd += ["-an", "-vf", f"fps={args.rate},scale={W}:{H},format=gray",
            "-f", "rawvideo", "-pix_fmt", "gray", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=W * H * 10)
    bg = cv2.createBackgroundSubtractorMOG2(
        history=int(args.rate * 60), varThreshold=args.var_threshold, detectShadows=False)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    rows, grids, i = [], [], 0
    while True:
        buf = proc.stdout.read(W * H)
        if len(buf) < W * H:
            break
        frame = np.frombuffer(buf, np.uint8).reshape(H, W)
        frame = cv2.GaussianBlur(frame, (5, 5), 0)
        mask = bg.apply(frame, learningRate=args.learning_rate)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        ratio = cv2.countNonZero(mask) / float(W * H)
        t = args.start + i / args.rate
        rows.append((t, ratio))
        # part de changement par cellule (GRID_W x GRID_H), pour choisir la zone après coup
        cell = cv2.resize((mask > 0).astype(np.float32), (GRID_W, GRID_H), interpolation=cv2.INTER_AREA)
        grids.append(np.round(cell * 255).astype(np.uint8))
        i += 1
        if i % 1000 == 0:
            print(f"  {t/60:6.1f} min analysées…", file=sys.stderr)
    proc.wait()
    return rows, np.array(grids, dtype=np.uint8)


def roi_ratio(grid, roi):
    """Part moyenne de la zone qui a changé, par échantillon. roi = (x0,y0,x1,y1) en fractions 0-1."""
    x0, y0, x1, y1 = roi
    cx0, cx1 = int(math.floor(x0 * GRID_W)), int(math.ceil(x1 * GRID_W))
    cy0, cy1 = int(math.floor(y0 * GRID_H)), int(math.ceil(y1 * GRID_H))
    sub = grid[:, cy0:cy1, cx0:cx1].astype(np.float32) / 255.0
    return sub.mean(axis=(1, 2))


def segment(times, ratios, args, total_dur):
    step = 1.0 / args.rate
    hold = args.hold_area if args.hold_area is not None else args.min_area
    groups, in_ev, ev_start, last_ok = [], False, 0.0, 0.0
    for k, (t, r) in enumerate(zip(times, ratios)):
        if k < args.warmup:
            continue
        if not in_ev:
            if r >= args.min_area:          # seuil de déclenchement
                in_ev, ev_start, last_ok = True, t, t
        else:
            if r >= hold:                   # seuil de maintien (plus bas)
                last_ok = t
            elif t - last_ok > args.merge_gap:
                groups.append((ev_start, last_ok + step))
                in_ev = False
    if in_ev:
        groups.append((ev_start, last_ok + step))
    groups = [(a, b) for a, b in groups if b - a >= args.min_dur]
    padded = [(max(0.0, a - args.margin), min(total_dur, b + args.margin)) for a, b in groups]
    merged = []
    for a, b in padded:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--out", help="préfixe de sortie (défaut : nom du clip)")
    ap.add_argument("--rate", type=float, default=5.0, help="images analysées par seconde")
    ap.add_argument("--width", type=int, default=480, help="largeur d'analyse en px")
    ap.add_argument("--min-area", type=float, default=0.01,
                    help="part de l'image qui doit changer (0.01 = 1 %%)")
    ap.add_argument("--hold-area", type=float, default=None,
                    help="seuil de maintien : l'événement continue tant que la zone change au moins de cette part "
                         "(défaut = --min-area ; essayez 1/3 de --min-area)")
    ap.add_argument("--roi", default="",
                    help="zone d'analyse x0,y0,x1,y1 en fractions de l'image (ex. 0.30,0.40,0.85,0.85) ; "
                         "--min-area et --hold-area se rapportent alors à cette zone")
    ap.add_argument("--var-threshold", type=float, default=25)
    ap.add_argument("--learning-rate", type=float, default=0.002)
    ap.add_argument("--margin", type=float, default=1.0, help="secondes avant/après")
    ap.add_argument("--merge-gap", type=float, default=1.5,
                    help="écart max (s) entre deux détections pour ne faire qu'un événement")
    ap.add_argument("--min-dur", type=float, default=0.4, help="durée mini d'un événement (s)")
    ap.add_argument("--warmup", type=int, default=25, help="échantillons ignorés au début")
    ap.add_argument("--hwaccel", default="", help="ex. cuda (le 4:2:2 passe souvent mal)")
    ap.add_argument("--start", type=float, default=0.0, help="début d'analyse (s)")
    ap.add_argument("--duration", type=float, default=0.0, help="durée d'analyse (s)")
    ap.add_argument("--reuse", action="store_true", help="réutiliser <prefix>_activity.csv")
    args = ap.parse_args()

    prefix = args.out or os.path.splitext(args.video)[0]
    act_path = prefix + "_activity.csv"
    src_w, src_h, fps, dur = probe(args.video)
    print(f"{src_w}x{src_h} @ {fps:.3f} i/s, {dur/60:.1f} min", file=sys.stderr)

    grid_path = prefix + "_grid.npy"
    if args.reuse and os.path.exists(act_path):
        with open(act_path) as f:
            rows = [(float(a), float(b)) for a, b in list(csv.reader(f))[1:]]
        grid = np.load(grid_path) if os.path.exists(grid_path) else None
    else:
        rows, grid = analyse(args.video, args, src_w, src_h)
        with open(act_path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time_s", "changed_ratio"])
            w.writerows(rows)
        np.save(grid_path, grid)

    times = [t for t, _ in rows]
    if args.roi:
        if grid is None or len(grid) != len(rows):
            sys.exit("Pas de fichier _grid.npy : relancez l'analyse complète (sans --reuse) pour pouvoir utiliser --roi.")
        roi = tuple(float(v) for v in args.roi.split(","))
        ratios = roi_ratio(grid, roi)
    else:
        ratios = [r for _, r in rows]

    segs = segment(times, ratios, args, dur)
    seg_path = prefix + "_segments.csv"
    with open(seg_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["n", "start_frame", "end_frame", "start_tc", "end_tc", "start_s", "end_s", "duration_s"])
        for n, (a, b) in enumerate(segs, 1):
            fa, fb = int(math.floor(a * fps)), int(math.ceil(b * fps))
            w.writerow([n, fa, fb, tc(fa, fps), tc(fb, fps), f"{a:.2f}", f"{b:.2f}", f"{b-a:.2f}"])
    total = sum(b - a for a, b in segs)
    print(f"{len(segs)} segments, {total:.0f} s conservées sur {dur:.0f} s -> {seg_path}", file=sys.stderr)


if __name__ == "__main__":
    main()