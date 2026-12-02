#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
carte_bathymetrique.py
======================
Génère les fichiers SVG d'une carte du monde RONDE, MULTICOUCHE, pour découpe laser
(LightBurn), à partir des données Natural Earth (côtes + bathymétrie + frontières).

Principe
--------
Couche 1            : disque plein (fond, océan le plus profond)
Couches 2 .. N-1    : une couche par seuil de profondeur ; la couche "moins de X m"
                      contient tout ce qui est moins profond que X (océan + terres)
Couche N (dernière) : les terres émergées (+ frontières gravées en option)

Chaque couche contient aussi l'anneau extérieur (cadre) : empilées, les couches forment
donc un cadre épais, et le contour extérieur sert de repère d'empilement.
Toutes les couches sont exportées dans le MÊME repère (disque centré, 300x300 mm) :
importez-les sans les déplacer dans LightBurn pour garder le calage.

Couleurs LightBurn : rouge = découpe, bleu = gravure légère (frontières), noir = textes.

Dépendances :  pip install shapely pyproj numpy
Données      :  téléchargées automatiquement (GitHub Natural Earth) dans --data-dir.

Exemple :
    python carte_bathymetrique.py --out sortie --diameter 300 --lon0 10 --lat0 15
"""
import argparse
import json
import sys
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import shapely
from pyproj import Transformer
from shapely import make_valid
from shapely.affinity import translate
from shapely.geometry import Point, Polygon, box, shape
from shapely.ops import unary_union

GH = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/"

# profondeur (m) -> fichier Natural Earth (polygones "plus profond que ...")
DEPTH_FILES = {
    200: "K_200", 1000: "J_1000", 2000: "I_2000", 3000: "H_3000", 4000: "G_4000",
    5000: "F_5000", 6000: "E_6000", 7000: "D_7000", 8000: "C_8000",
    9000: "B_9000", 10000: "A_10000",
}

PROJ = {
    "robin": "+proj=robin +lon_0=0 +R=1",      # Robinson (défaut, esthétique)
    "eqearth": "+proj=eqearth +lon_0=0 +R=1",  # Equal Earth (surfaces justes)
    "moll": "+proj=moll +lon_0=0 +R=1",        # Mollweide
    "eqc": "+proj=eqc +lon_0=0 +R=1",          # Plate carrée
}

PIN_ANGLES = (70, 190, 305)  # angles volontairement asymétriques : un seul sens d'empilement


# ----------------------------------------------------------------------------- données
def fetch(name, data_dir):
    p = data_dir / f"{name}.geojson"
    if not p.exists():
        data_dir.mkdir(parents=True, exist_ok=True)
        print(f"  téléchargement de {name} ...", flush=True)
        urllib.request.urlretrieve(GH + name + ".geojson", p)
    return p


def load_features(name, data_dir):
    with open(fetch(name, data_dir), encoding="utf-8") as f:
        return json.load(f)["features"]


def load_geoms(name, data_dir):
    return [make_valid(shape(ft["geometry"])) for ft in load_features(name, data_dir)
            if ft.get("geometry")]


# ----------------------------------------------------------------------------- géométrie
def only_polys(g):
    if g.is_empty:
        return Polygon()
    if g.geom_type in ("Polygon", "MultiPolygon"):
        return g
    if hasattr(g, "geoms"):
        ps = []
        for x in g.geoms:
            x = only_polys(x)
            if not x.is_empty:
                ps.extend(x.geoms if x.geom_type == "MultiPolygon" else [x])
        return unary_union(ps) if ps else Polygon()
    return Polygon()


def only_lines(g):
    if g.is_empty:
        return []
    if g.geom_type == "LineString":
        return [g]
    if hasattr(g, "geoms"):
        out = []
        for x in g.geoms:
            out.extend(only_lines(x))
        return out
    return []


def snap(g, grid=0.001):
    """Recale sur une grille de 1 µm : évite les erreurs topologiques (non-noded intersection)."""
    return only_polys(make_valid(shapely.set_precision(only_polys(make_valid(g)), grid)))


def poly_list(g):
    g = only_polys(g)
    if g.is_empty:
        return []
    return list(g.geoms) if g.geom_type == "MultiPolygon" else [g]


def recenter(g, lon0):
    """Recentre la géométrie lon/lat sur lon0 (découpe au méridien opposé)."""
    lo, hi = lon0 - 180.0, lon0 + 180.0
    parts = [g.intersection(box(max(lo, -180), -90, min(hi, 180), 90))]
    if lo < -180:
        parts.append(translate(g.intersection(box(hi, -90, 180, 90)), -360, 0))
    if hi > 180:
        parts.append(translate(g.intersection(box(-180, -90, hi - 360, 90)), 360, 0))
    return translate(unary_union(parts), -lon0, 0)


class Mapper:
    """lon/lat -> millimètres, centre du disque en (0, 0)."""

    def __init__(self, proj, lon0, lat0, zoom, r_in):
        self.T = Transformer.from_crs("+proj=longlat +R=1 +no_defs", PROJ[proj], always_xy=True)
        self.lon0 = lon0
        yn = self.T.transform(0, 90)[1]
        ys = self.T.transform(0, -90)[1]
        self.s = zoom * 2 * r_in / abs(yn - ys)  # pôle à pôle = zoom x diamètre intérieur
        self.y0 = self.T.transform(0, lat0)[1]

    def __call__(self, g):
        g = recenter(g, self.lon0)
        if g.is_empty:
            return g
        g = shapely.segmentize(g, 0.5)

        def f(c):
            x, y = self.T.transform(c[:, 0], c[:, 1])
            return np.column_stack((np.asarray(x) * self.s, (np.asarray(y) - self.y0) * self.s))

        return shapely.transform(g, f)


def opening(g, w):
    return g.buffer(-w / 2, quad_segs=4).buffer(w / 2, quad_segs=4)


def closing(g, w):
    return g.buffer(w / 2, quad_segs=4).buffer(-w / 2, quad_segs=4)


def drop_small(g, min_area):
    """Supprime les îlots < min_area et comble les trous < min_area/2."""
    out = []
    for p in poly_list(g):
        if p.area < min_area:
            continue
        holes = [i for i in p.interiors if Polygon(i).area >= min_area / 2]
        out.append(Polygon(p.exterior, holes))
    return unary_union(out) if out else Polygon()


def clean(m, w, gap, min_area, simp):
    """Règles de fabrication : largeur mini de matière, largeur mini de vide, îlots mini."""
    m = snap(only_polys(make_valid(m)).simplify(simp, preserve_topology=True))
    m = snap(closing(m, gap))  # comble les vides plus étroits que `gap`
    out = []
    for c in poly_list(m):
        o = only_polys(opening(c, w))  # supprime la matière plus étroite que `w`
        if not o.is_empty:
            out.append(o)
        elif c.area >= min_area:  # petite île à conserver : on l'épaissit légèrement
            out.append(c.buffer(w / 4, quad_segs=4))
    res = drop_small(unary_union(out) if out else Polygon(), min_area)
    return snap(res.simplify(simp / 2, preserve_topology=True))


# ----------------------------------------------------------------------------- SVG
def path_poly(g, c):
    segs = []

    def ring(coords):
        pts = " L".join(f"{c + x:.3f} {c - y:.3f}" for x, y in coords)
        return f"M{pts}Z"

    for p in poly_list(g):
        segs.append(ring(p.exterior.coords))
        segs.extend(ring(i.coords) for i in p.interiors)
    return " ".join(segs)


def path_lines(lines, c):
    return " ".join("M" + " L".join(f"{c + x:.3f} {c - y:.3f}" for x, y in ln.coords)
                    for ln in lines)


def svg_doc(d_out, body):
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{d_out}mm" height="{d_out}mm" '
            f'viewBox="0 0 {d_out} {d_out}">\n{body}\n</svg>\n')


def lerp_color(c1, c2, t):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(a, b))


# ----------------------------------------------------------------------------- principal
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="carte_sortie", help="dossier de sortie")
    ap.add_argument("--data-dir", default="ne_data", help="cache des données Natural Earth")
    ap.add_argument("--diameter", type=float, default=298.0, help="diamètre extérieur (mm)")
    ap.add_argument("--ring", type=float, default=5.0, help="largeur de l'anneau/cadre (mm)")
    ap.add_argument("--depths", default="5000,4000,3000,2000,1000,200",
                    help="seuils de profondeur (m), du plus profond au moins profond. "
                         "Nombre de couches = nb de seuils + 2 (fond + terres)")
    ap.add_argument("--projection", choices=list(PROJ), default="robin")
    ap.add_argument("--lon0", type=float, default=10.0, help="longitude centrale")
    ap.add_argument("--lat0", type=float, default=10.0, help="latitude du centre du disque")
    ap.add_argument("--zoom", type=float, default=1.0,
                    help="hauteur pôle à pôle / diamètre intérieur (0.5 = monde entier visible, "
                         "1.0 = ~180° de longitude visibles)")
    ap.add_argument("--min-width", type=float, default=0.5, help="largeur mini de matière (mm)")
    ap.add_argument("--min-gap", type=float, default=0.01, help="largeur mini de vide (mm) en surface")
    ap.add_argument("--min-gap-bath", type=float, default=1.0, help="largeur mini de vide (mm) en bathymétrie")
    ap.add_argument("--min-island", type=float, default=1.0, help="surface mini d'un îlot (mm²) en surface")
    ap.add_argument("--min-island-bath", type=float, default=16.0, help="surface mini d'un îlot (mm²) en bathymétrie")
    ap.add_argument("--simplify", type=float, default=0.01, help="tolérance de simplification (mm) pour la couche de surface")
    ap.add_argument("--simplify-bath", type=float, default=0.03, help="tolérance de simplification (mm) pour les couches bathymétriques")
    ap.add_argument("--pin-d", type=float, default=3.0, help="diamètre des trous de goujons (mm)")
    ap.add_argument("--no-pins", action="store_true", help="pas de trous de goujons")
    ap.add_argument("--no-borders", action="store_true", help="pas de frontières gravées")
    ap.add_argument("--labels", action="store_true", help="noms de pays en français (texte SVG)")
    ap.add_argument("--label-min-area", type=float, default=250.0, help="surface mini d'un pays étiqueté (mm²)")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    data = Path(a.data_dir)
    depths = sorted({int(x) for x in a.depths.split(",") if x.strip()}, reverse=True)
    for d in depths:
        if d not in DEPTH_FILES:
            sys.exit(f"Profondeur {d} m indisponible. Valeurs possibles : {sorted(DEPTH_FILES)}")

    r_out = a.diameter / 2
    r_in = r_out - a.ring
    c = a.diameter / 2  # centre dans le repère SVG
    disc_out = Point(0, 0).buffer(r_out, quad_segs=90)
    disc_in = Point(0, 0).buffer(r_in, quad_segs=90)
    mp = Mapper(a.projection, a.lon0, a.lat0, a.zoom, r_in)
    print(f"Échelle : 1 mm = {1 / mp.s * 6371:.0f} km (équateur)")

    def project_polys(geoms, simp_val):
        g = only_polys(make_valid(mp(unary_union(geoms))))
        g = only_polys(make_valid(g)).intersection(disc_in).simplify(simp_val, preserve_topology=True)
        return snap(g)

    # ---- formes brutes (dans le disque intérieur), de bas en haut
    print("Lecture et projection ...")
    # emprise du monde projeté : en dehors (au-delà des pôles) il n'y a pas de matière hors fond
    world = project_polys([box(-180, -90, 180, 90)], a.simplify_bath)
    shapes, names = [disc_in], ["fond"]
    for d in depths:
        deeper = project_polys(load_geoms("ne_10m_bathymetry_" + DEPTH_FILES[d], data), a.simplify_bath)
        shapes.append(snap(world.difference(deeper)))
        names.append(f"moins_de_{d}m")
    land = project_polys(load_geoms("ne_10m_land", data), a.simplify)
    shapes.append(land)
    names.append("terres")
    n = len(shapes)

    # chaque couche doit contenir la couche du dessus (sinon les pièces "flottent")
    for i in range(n - 1, 0, -1):
        shapes[i - 1] = snap(shapes[i - 1].union(shapes[i]))

    # ---- matière de chaque couche = disque extérieur - vides, puis règles de fabrication
    print("Nettoyage des couches ...")
    mats = []
    for i, sh in enumerate(shapes):
        m = disc_out.difference(disc_in.difference(sh))
        # Paramètres différenciés Eau vs Terre
        is_land = (i == n - 1)
        cur_gap = a.min_gap if is_land else a.min_gap_bath
        cur_island = a.min_island if is_land else a.min_island_bath
        cur_simp = a.simplify if is_land else a.simplify_bath
        
        mats.append(clean(m, a.min_width, cur_gap, cur_island, cur_simp))
    for i in range(n - 2, -1, -1):
        mats[i] = snap(mats[i].union(mats[i + 1]))

    # ---- trous de goujons (toutes les couches sauf la dernière, qui les recouvre)
    if not a.no_pins:
        rm = (r_in + r_out) / 2
        pins = unary_union([Point(rm * np.cos(np.radians(t)), rm * np.sin(np.radians(t)))
                            .buffer(a.pin_d / 2, quad_segs=16) for t in PIN_ANGLES])
        for i in range(n - 1):
            mats[i] = only_polys(mats[i].difference(pins))

    # ---- frontières et textes (couche du dessus)
    extra = []
    top_zone = mats[-1].intersection(disc_in)
    if not a.no_borders:
        print("Frontières ...")
        raw = shapely.line_merge(unary_union(load_geoms("ne_10m_admin_0_boundary_lines_land", data)))
        lines = mp(raw)
        inside = only_lines(lines.intersection(top_zone.buffer(-0.5)))
        if inside:  # recolle les tronçons contigus avant de filtrer les trop courts
            merged = shapely.line_merge(shapely.MultiLineString(inside))
            inside = only_lines(merged)
        keep = [ln.simplify(0.1) for ln in inside if ln.length >= 2.0]
        if keep:
            extra.append(f'<path d="{path_lines(keep, c)}" fill="none" stroke="#0000ff" stroke-width="0.1"/>')
    if a.labels:
        print("Noms de pays ...")
        texts = []
        feats = load_features("ne_50m_admin_0_countries", data)
        cand = []
        for ft in feats:
            if not ft.get("geometry"):
                continue
            g = only_polys(make_valid(mp(make_valid(shape(ft["geometry"]))))).intersection(top_zone.buffer(-0.8))
            ps = poly_list(g)
            if not ps:
                continue
            big = max(ps, key=lambda p: p.area)
            if big.area < a.label_min_area:
                continue
            p = ft["properties"]
            nm = p.get("NAME_FR") or p.get("NAME") or ""
            bw = big.bounds[2] - big.bounds[0]
            size = min(5.0, 0.95 * bw / (0.55 * max(len(nm), 1)))
            if size < 2.0:
                continue
            pt = big.representative_point()
            cand.append((big.area, nm, size, pt))
        for _, nm, size, pt in sorted(cand, key=lambda t: -t[0]):
            texts.append(f'<text x="{c + pt.x:.2f}" y="{c - pt.y + size * 0.35:.2f}" font-size="{size:.2f}" '
                         f'font-family="Arial" text-anchor="middle" fill="#000000">{escape(nm)}</text>')
        extra.append("<g>\n" + "\n".join(texts) + "\n</g>")

    # ---- écriture
    print("Écriture des SVG ...")
    palette = [lerp_color("#0b3c5d", "#bfe8e6", i / max(n - 2, 1)) for i in range(n - 1)] + ["#e9cf9f"]
    prev = []
    for i, (m, nm) in enumerate(zip(mats, names), start=1):
        body = f'<path d="{path_poly(m, c)}" fill="none" stroke="#ff0000" stroke-width="0.1" fill-rule="evenodd"/>'
        if i == n:
            body += "\n" + "\n".join(extra)
        fn = out / f"couche_{i}_{nm}.svg"
        fn.write_text(svg_doc(a.diameter, body), encoding="utf-8")
        npieces = len(poly_list(m))
        nverts = sum(len(p.exterior.coords) + sum(len(r.coords) for r in p.interiors) for p in poly_list(m))
        print(f"  {fn.name:34s} {npieces:4d} pièces  {nverts:6d} nœuds")
        prev.append(f'<path d="{path_poly(m, c)}" fill="{palette[i - 1]}" fill-rule="evenodd" '
                    f'stroke="#00000055" stroke-width="0.15"/>')
    (out / "apercu.svg").write_text(svg_doc(a.diameter, "\n".join(prev + extra)), encoding="utf-8")
    print(f"\nTerminé : {n} couches dans {out.resolve()}")
    print("Ouvrez apercu.svg dans un navigateur pour contrôler le rendu avant de découper.")


if __name__ == "__main__":
    main()
