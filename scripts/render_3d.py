"""Rendu 3D statique (PNG) d'une planification — figures d'articles, vérification hors Slicer.

    python scripts/render_3d.py seg.nii.gz --point x y z --normal nx ny nz -o figure.png
    python scripts/render_3d.py seg.nii.gz --optimize -o figure.png
"""
import argparse
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from mpl_toolkits.mplot3d.art3d import Poly3DCollection  # noqa: E402
from skimage.measure import marching_cubes  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "HepatoPlan"))
from HepatoPlanLib import labels as L  # noqa: E402
from HepatoPlanLib.analysis import Anatomy, analyze_resection  # noqa: E402
from HepatoPlanLib.cli import load_labels  # noqa: E402
from HepatoPlanLib.geometry import Plane  # noqa: E402


def mesh(ax, vol, mask, color, alpha, step=1):
    if mask.sum() < 30:
        return
    m = np.pad(mask, 1).astype(np.float32)
    verts, faces, _, _ = marching_cubes(m, 0.5, step_size=step)
    verts = vol.world_coords(verts - 1)
    pc = Poly3DCollection(verts[faces], facecolor=color, edgecolor="none", alpha=alpha)
    ax.add_collection3d(pc)


def render(anat, res, plane, out, title=""):
    v = anat.vol
    fig = plt.figure(figsize=(14, 7), dpi=110)
    masks = res.masks
    risk = np.zeros_like(anat.liver)
    for k, m in masks.items():
        if k.startswith("at_risk_"):
            risk |= m
    views = [(20, -60), (20, 120)]
    for n, (el, az) in enumerate(views):
        ax = fig.add_subplot(1, 2, n + 1, projection="3d")
        mesh(ax, v, masks["remnant"] & ~risk, (0.30, 0.80, 0.40), 0.18, 2)
        mesh(ax, v, masks["resected"], (0.90, 0.30, 0.30), 0.10, 2)
        mesh(ax, v, risk, (1.0, 0.55, 0.0), 0.6, 1)
        for lab in (L.PORTAL_VEIN, L.HEPATIC_VEIN, L.HEPATIC_ARTERY, L.BILE_DUCT):
            if lab in anat.vessels:
                mesh(ax, v, anat.vessels[lab], L.COLORS[lab], 0.95, 1)
        if (v.array == L.IVC).any():
            mesh(ax, v, v.array == L.IVC, L.COLORS[L.IVC], 0.5, 2)
        mesh(ax, v, anat.tumor, L.COLORS[L.TUMOR], 1.0, 1)
        pts = v.world_coords(np.argwhere(anat.liver))
        lo, hi = pts.min(0), pts.max(0)
        # plan : carré centré sur la projection du centre du foie
        c = (lo + hi) / 2
        c = c - ((c - plane.point) @ plane.normal) * plane.normal
        u = np.cross(plane.normal, [0, 0, 1.0] if abs(plane.normal[2]) < 0.9 else [1.0, 0, 0])
        u /= np.linalg.norm(u)
        w = np.cross(plane.normal, u)
        s = 0.6 * np.max(hi - lo)
        sq = np.array([c + s * (a * u + b * w) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])
        ax.add_collection3d(Poly3DCollection([sq], facecolor=(0.95, 0.9, 0.2), alpha=0.25, edgecolor=(0.6, 0.5, 0)))
        ax.set_xlim(lo[0], hi[0]); ax.set_ylim(lo[1], hi[1]); ax.set_zlim(lo[2], hi[2])
        ax.set_box_aspect(hi - lo)
        ax.view_init(el, az)
        ax.set_axis_off()
    txt = (f"FLR {res.flr_pct:.1f} %  ·  FLR fonctionnel {res.flr_functional_pct:.1f} %  ·  "
           f"marge min {res.min_margin_mm} mm  ·  foie {res.total_liver_ml:.0f} mL")
    fig.suptitle((title + "\n" if title else "") + txt, fontsize=13)
    from matplotlib.patches import Patch
    handles = [Patch(color=(0.30, 0.80, 0.40), label="Foie restant"), Patch(color=(0.90, 0.30, 0.30), label="Réséqué"),
               Patch(color=(1.0, 0.55, 0.0), label="Territoire à risque"), Patch(color=L.COLORS[L.TUMOR], label="Tumeur")]
    handles += [Patch(color=L.COLORS[k], label=L.NAMES[k]) for k in anat.vessels]
    fig.legend(handles=handles, loc="lower center", ncol=len(handles), frameon=False)
    fig.tight_layout(rect=(0, 0.05, 1, 0.93))
    fig.savefig(out)
    print(out)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("labels")
    p.add_argument("--point", type=float, nargs=3)
    p.add_argument("--normal", type=float, nargs=3)
    p.add_argument("--optimize", action="store_true")
    p.add_argument("--margin", type=float, default=10)
    p.add_argument("--title", default="")
    p.add_argument("-o", "--out", default="planification.png")
    a = p.parse_args()
    _, vol = load_labels(a.labels)
    anat = Anatomy(vol)
    if a.optimize:
        from HepatoPlanLib.optimize import optimize_plane
        plane = optimize_plane(anat, target_margin_mm=a.margin)[0].plane
    else:
        plane = anat.default_resected_side(Plane(a.point, a.normal))
    res = analyze_resection(anat, plane, target_margin_mm=a.margin)
    render(anat, res, plane, a.out, a.title)


if __name__ == "__main__":
    main()
