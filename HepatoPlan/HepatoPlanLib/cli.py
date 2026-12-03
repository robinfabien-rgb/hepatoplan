"""Ligne de commande HepatoPlan (utilisable sans Slicer, pour le traitement par lots).

Exemples ::

    python -m HepatoPlanLib.cli phantom fantome.nii.gz
    python -m HepatoPlanLib.cli segment scanner.nii.gz seg.nii.gz
    python -m HepatoPlanLib.cli bile scanner.nii.gz irm_t2.nii.gz seg.nii.gz seg_bili.nii.gz
    python -m HepatoPlanLib.cli analyze seg.nii.gz --point 10 -20 30 --normal 1 0 0 --report r.md
    python -m HepatoPlanLib.cli optimize seg.nii.gz --margin 10 --report r.md

Les coordonnées de plan sont dans le repère physique du fichier (LPS, mm).
"""
from __future__ import annotations

import argparse
import json
import sys

import numpy as np


def load_labels(path):
    import SimpleITK as sitk

    from .geometry import LabelVolume

    img = sitk.ReadImage(path)
    return img, LabelVolume.from_spacing(sitk.GetArrayFromImage(img).astype(np.uint8), img.GetSpacing(),
                                         img.GetOrigin(), img.GetDirection())


def save_like(ref, array, path):
    import SimpleITK as sitk

    out = sitk.GetImageFromArray(array.astype(np.uint8))
    out.CopyInformation(ref)
    sitk.WriteImage(out, path, True)


def _patient(a):
    from .analysis import PatientInfo

    return PatientInfo(a.quality, a.weight, a.height)


def _output(a, res, patient, ref=None, anat=None):
    from .report import to_json, to_markdown

    md = to_markdown(res, patient)
    print(md)
    if a.report:
        open(a.report, "w", encoding="utf-8").write(md)
    if a.json:
        open(a.json, "w", encoding="utf-8").write(to_json(res))
    if a.masks and ref is not None and res.masks:
        out = np.zeros(anat.full_shape, np.uint8)
        out[anat.uncrop(res.masks["remnant"])] = 1
        out[anat.uncrop(res.masks["resected"])] = 2
        for k, m in res.masks.items():
            if k.startswith("at_risk_"):
                out[anat.uncrop(m)] = 3
        save_like(ref, out, a.masks)
        print(f"Masques (1 = foie restant, 2 = réséqué, 3 = territoire à risque) : {a.masks}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="hepatoplan", description="Planification 3D d'hépatectomie (recherche)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("phantom", help="écrire un fantôme synthétique")
    s.add_argument("out")

    s = sub.add_parser("segment", help="scanner -> segmentation (TotalSegmentator)")
    s.add_argument("ct"); s.add_argument("out")
    s.add_argument("--fast", action="store_true"); s.add_argument("--device")

    s = sub.add_parser("bile", help="ajouter les voies biliaires depuis une bili-IRM recalée")
    s.add_argument("ct"); s.add_argument("mr"); s.add_argument("labels"); s.add_argument("out")
    s.add_argument("--rigid", action="store_true", help="recalage rigide uniquement")
    s.add_argument("--threshold", type=float)

    for name in ("analyze", "optimize"):
        s = sub.add_parser(name)
        s.add_argument("labels")
        s.add_argument("--quality", default="normal", choices=["normal", "chimiotherapie", "steatose", "cirrhose"])
        s.add_argument("--weight", type=float); s.add_argument("--height", type=float)
        s.add_argument("--margin", type=float, default=10.0, help="marge cible (mm)")
        s.add_argument("--report"); s.add_argument("--json"); s.add_argument("--masks")
        if name == "analyze":
            s.add_argument("--point", type=float, nargs=3, required=True)
            s.add_argument("--normal", type=float, nargs=3, required=True)
            s.add_argument("--keep-orientation", action="store_true",
                           help="ne pas réorienter la normale vers la tumeur")
        else:
            s.add_argument("--directions", type=int, default=2000)
            s.add_argument("--candidates", type=int, default=8)

    a = p.parse_args(argv)

    if a.cmd == "phantom":
        import SimpleITK as sitk

        from .phantom import make_phantom

        v = make_phantom()
        img = sitk.GetImageFromArray(v.array)
        img.SetSpacing(tuple(float(x) for x in v.spacing))
        sitk.WriteImage(img, a.out, True)
        print(a.out)
    elif a.cmd == "segment":
        from .segmentation import segment_ct

        segment_ct(a.ct, a.out, fast=a.fast, device=a.device)
    elif a.cmd == "bile":
        import SimpleITK as sitk

        from . import labels as L
        from .segmentation import enhance_bile_ducts, register_mr_to_ct

        ct = sitk.ReadImage(a.ct)
        ref, vol = load_labels(a.labels)
        liver = np.isin(vol.array, list(L.parenchyma_labels()))
        mr_reg, _ = register_mr_to_ct(ct, sitk.ReadImage(a.mr), liver, deformable=not a.rigid)
        bile, _ = enhance_bile_ducts(sitk.GetArrayFromImage(mr_reg), liver, vol.spacing_kji, threshold=a.threshold)
        lab = vol.array.copy()
        writable = np.isin(lab, [0, *L.parenchyma_labels()]) & (lab != L.TUMOR)
        lab[bile & writable] = L.BILE_DUCT
        save_like(ref, lab, a.out)
        print(f"{int(bile.sum())} voxels biliaires ajoutés -> {a.out}")
    elif a.cmd == "analyze":
        from .analysis import Anatomy, analyze_resection
        from .geometry import Plane

        ref, vol = load_labels(a.labels)
        anat = Anatomy(vol)
        plane = Plane(a.point, a.normal)
        if not a.keep_orientation:
            plane = anat.default_resected_side(plane)
        pt = _patient(a)
        _output(a, analyze_resection(anat, plane, pt, a.margin), pt, ref, anat)
    elif a.cmd == "optimize":
        from .analysis import Anatomy, analyze_resection
        from .optimize import optimize_plane

        ref, vol = load_labels(a.labels)
        anat = Anatomy(vol)
        pt = _patient(a)
        cands = optimize_plane(anat, pt, a.margin, a.directions, a.candidates,
                               progress=lambda i, n: print(f"  candidat {i + 1}/{n}", file=sys.stderr))
        print("## Candidats (meilleur en premier)\n")
        print("| # | point (mm) | normale | FLR % | FLR fonct. % | marge mm | score |\n|---|---|---|---|---|---|---|")
        for i, c in enumerate(cands, 1):
            r = c.result
            print(f"| {i} | {np.round(c.plane.point, 1).tolist()} | {np.round(c.plane.normal, 3).tolist()} | "
                  f"{r.flr_pct} | {r.flr_functional_pct} | {r.min_margin_mm} | {r.score} |")
        print()
        best = cands[0]
        _output(a, analyze_resection(anat, best.plane, pt, a.margin), pt, ref, anat)
        if a.json:
            with open(a.json, encoding="utf-8") as f:
                d = json.load(f)
            d["plane"] = {"point": best.plane.point.tolist(), "normal": best.plane.normal.tolist()}
            with open(a.json, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
