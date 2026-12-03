"""Recherche automatique du plan de coupe.

Pour chaque orientation candidate (normale n), le meilleur décalage est
unique : on place le plan à ``marge cible`` de la tumeur la plus « en
arrière » ; tout décalage plus grand retire du foie sain sans bénéfice
oncologique. L'étape 1 évalue ainsi des milliers d'orientations en
quelques secondes (projection de nuages de points). L'étape 2 relance
l'analyse complète (vaisseaux, territoires) sur les meilleurs candidats
suffisamment différents, et les classe par score.

Limite : un plan unique ne représente ni les résections anatomiques
courbes ni les résections atypiques multiples.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .analysis import Anatomy, PatientInfo, ResectionResult, analyze_resection
from .geometry import Plane, fibonacci_directions


@dataclass
class Candidate:
    plane: Plane
    quick_flr_pct: float
    result: ResectionResult | None = None


def _points(anat: Anatomy, mask: np.ndarray, step: int):
    sub = np.zeros_like(mask)
    sub[::step, ::step, ::step] = mask[::step, ::step, ::step]
    idx = np.argwhere(sub)
    if len(idx) == 0:
        idx = np.argwhere(mask)
    return anat.vol.world_coords(idx)


def quick_scan(anat: Anatomy, target_margin_mm: float = 10.0, n_directions: int = 2000, step: int = 2):
    """Étape 1 : FLR maximal atteignable pour chaque orientation (marge respectée)."""
    if not anat.tumor.any():
        raise ValueError("Aucune tumeur segmentée : l'optimisation a besoin d'une cible.")
    liver_pts = _points(anat, anat.liver & ~anat.tumor, step)
    tumor_pts = anat.vol.world_coords(np.argwhere(anat.tumor))
    dirs = fibonacci_directions(n_directions, hemisphere=False)
    pl = liver_pts @ dirs.T           # (Nl, D)
    pt = tumor_pts @ dirs.T           # (Nt, D)
    c = pt.min(0) - target_margin_mm  # décalage par direction
    flr = 100.0 * (pl <= c).mean(0)
    centroid = tumor_pts.mean(0)
    out = []
    for d, ci, f in zip(dirs, c, flr):
        point = centroid + (ci - centroid @ d) * d   # point du plan le plus proche de la tumeur
        out.append(Candidate(Plane(point, d), float(f)))
    return out


def optimize_plane(anat: Anatomy, patient: PatientInfo | None = None, target_margin_mm: float = 10.0,
                   n_directions: int = 2000, n_refine: int = 8, min_angle_deg: float = 15.0,
                   progress=None):
    """Retourne les candidats raffinés, triés du meilleur au moins bon."""
    cands = quick_scan(anat, target_margin_mm, n_directions)
    cands.sort(key=lambda c: -c.quick_flr_pct)
    chosen = []
    cos_min = np.cos(np.radians(min_angle_deg))
    for c in cands:
        if all(abs(c.plane.normal @ o.plane.normal) < cos_min or c.plane.normal @ o.plane.normal < 0
               for o in chosen):
            chosen.append(c)
        if len(chosen) >= n_refine:
            break
    for i, c in enumerate(chosen):
        if progress:
            progress(i, len(chosen))
        c.result = analyze_resection(anat, c.plane, patient, target_margin_mm, keep_masks=False)
    chosen.sort(key=lambda c: -c.result.score)
    return chosen
