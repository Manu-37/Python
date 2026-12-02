#!/usr/bin/env python3
"""
Convertit un *_segments.csv (detect_combined.py / detect_birds.py / detect_events.py)
en CSV importable dans LosslessCut : trois colonnes, sans en-tête, en secondes :
    début,fin,étiquette

Usage :
  python to_losslesscut.py clip_combo_segments.csv
  python to_losslesscut.py clip_combo_non_verifies.csv --prefix a_verifier
  python to_losslesscut.py clip_combo_segments.csv --offset -294.36   # décale les temps (s)

Dans LosslessCut : ouvrir le clip, puis importer le CSV (menu File > Import project).
Les secondes sont celles du fichier (depuis son début), pas celles de la timeline Resolve.
"""
import argparse, csv, os


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("segments_csv")
    ap.add_argument("--out", help="CSV de sortie (défaut : <entrée>_losslesscut.csv)")
    ap.add_argument("--prefix", default="ev", help="début de l'étiquette (défaut : ev)")
    ap.add_argument("--offset", type=float, default=0.0, help="décalage ajouté aux temps (s)")
    args = ap.parse_args()

    out = args.out or os.path.splitext(args.segments_csv)[0] + "_losslesscut.csv"
    n = 0
    with open(args.segments_csv, newline="") as f, open(out, "w", newline="") as g:
        w = csv.writer(g)
        for row in csv.DictReader(f):
            a = max(0.0, float(row["start_s"]) + args.offset)
            b = float(row["end_s"]) + args.offset
            n += 1
            w.writerow([f"{a:.3f}", f"{b:.3f}", f"{args.prefix}{int(row['n']):03d}_{row['start_tc'].replace(':', '-')}"])
    print(f"{n} segments -> {out}")


if __name__ == "__main__":
    main()
