#!/usr/bin/env python3
"""
Applique un Start TC commun aux clips du concert dans DaVinci Resolve,
d'apres calage_clips_concert.csv (colonnes : clip;camera;...;timecode_debut;...).

Ensuite, creer le plan multicamera avec "Synchronisation des angles = Timecode".

PREREQUIS
- Resolve (Studio) ouvert, projet charge, clips dans le Media Pool.
- Preferences > Systeme > General > "Utilisation de scripts externes" = Local.

UTILISATION
    python resolve_set_start_tc.py calage_clips_concert.csv          # simulation
    python resolve_set_start_tc.py calage_clips_concert.csv --apply  # applique

Les anciens Start TC sont sauvegardes dans start_tc_backup.json (meme dossier).
Script NON TESTE dans Resolve 21 : si SetClipProperty refuse "Start TC",
faire la meme chose a la main (clic droit > Attributs du plan > Timecode).
"""
import csv, json, os, sys

modpath = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"),
                       "Blackmagic Design", "DaVinci Resolve", "Support",
                       "Developer", "Scripting", "Modules")
sys.path.append(modpath)
os.environ.setdefault("RESOLVE_SCRIPT_LIB",
                      r"C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll")
import DaVinciResolveScript as dvr


def all_clips(folder):
    for c in folder.GetClipList():
        yield c
    for sub in folder.GetSubFolderList():
        yield from all_clips(sub)


def main():
    if len(sys.argv) < 2:
        print(__doc__); return
    csv_path = sys.argv[1]
    apply = "--apply" in sys.argv

    plan = {}
    with open(csv_path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter=";"):
            plan[row["clip"].strip().lower()] = row["timecode_debut"].strip()

    resolve = dvr.scriptapp("Resolve")
    if resolve is None:
        print("Resolve injoignable (ouvert ? scripts externes = Local ?)"); return
    project = resolve.GetProjectManager().GetCurrentProject()
    root = project.GetMediaPool().GetRootFolder()

    backup, done, seen = {}, 0, set()
    for clip in all_clips(root):
        name = clip.GetClipProperty("File Name") or clip.GetName() or ""
        stem = os.path.splitext(name)[0].lower()
        if stem not in plan or stem in seen:
            continue
        seen.add(stem)
        old = clip.GetClipProperty("Start TC")
        new = plan[stem]
        backup[name] = old
        if apply:
            ok = clip.SetClipProperty("Start TC", new)
            now = clip.GetClipProperty("Start TC")
            print(f"{name}: {old} -> {new}  [{'OK' if ok and now == new else 'ECHEC (valeur lue: %s)' % now}]")
            done += 1 if ok else 0
        else:
            print(f"{name}: {old} -> {new}  (simulation)")

    missing = sorted(set(plan) - seen)
    if missing:
        print("\nClips du CSV introuvables dans le Media Pool :", ", ".join(missing))
    if apply and backup:
        with open(os.path.join(os.path.dirname(os.path.abspath(csv_path)),
                               "start_tc_backup.json"), "w", encoding="utf-8") as f:
            json.dump(backup, f, indent=1, ensure_ascii=False)
        print(f"\n{done}/{len(backup)} clips modifies. Sauvegarde : start_tc_backup.json")


if __name__ == "__main__":
    main()
