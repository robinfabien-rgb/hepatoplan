"""Fantôme hépatique synthétique (tests et démonstration sans données patient).

Foie ellipsoïde, tronc porte extra-hépatique se divisant en branches droite
et gauche, veines sus-hépatiques convergeant vers la VCI, voies biliaires
parallèles au réseau porte, segments par territoires, tumeur sphérique
dans le foie droit.
"""
from __future__ import annotations

import numpy as np

from . import labels as L
from .geometry import LabelVolume


def _tube(shape, spacing, p0, p1, radius):
    """Masque d'un cylindre p0 -> p1 (coordonnées mm, repère x=i, y=j, z=k)."""
    K, J, I = shape
    z, y, x = np.meshgrid(np.arange(K) * spacing[2], np.arange(J) * spacing[1], np.arange(I) * spacing[0],
                          indexing="ij", sparse=True)
    p0, p1 = np.asarray(p0, float), np.asarray(p1, float)
    d = p1 - p0
    ln2 = d @ d
    t = np.clip(((x - p0[0]) * d[0] + (y - p0[1]) * d[1] + (z - p0[2]) * d[2]) / ln2, 0, 1)
    dist2 = (x - p0[0] - t * d[0]) ** 2 + (y - p0[1] - t * d[1]) ** 2 + (z - p0[2] - t * d[2]) ** 2
    return dist2 <= radius ** 2


def make_phantom(spacing=(1.5, 1.5, 2.0), tumor_center=(55.0, 90.0, 80.0), tumor_radius=15.0) -> LabelVolume:
    """Repère : x = gauche du patient -> droite de l'image ; le foie droit est à x faible."""
    size = np.array([200.0, 170.0, 150.0])  # mm (x, y, z)
    shape = tuple(int(s) for s in (size / np.array(spacing)).round()[::-1])
    K, J, I = shape
    z, y, x = np.meshgrid(np.arange(K) * spacing[2], np.arange(J) * spacing[1], np.arange(I) * spacing[0],
                          indexing="ij", sparse=True)
    c = np.array([95.0, 85.0, 75.0])
    liver = ((x - c[0]) / 80) ** 2 + ((y - c[1]) / 60) ** 2 + ((z - c[2]) / 55) ** 2 <= 1
    lab = np.zeros(shape, np.uint8)
    lab[liver] = L.LIVER

    # segments simplifiés : droite (V-VIII) / gauche (II-IV) selon x, haut/bas selon z
    seg = np.zeros(shape, np.uint8)
    right = np.broadcast_to(x < 110, shape)
    up = np.broadcast_to(z >= 75, shape)
    yl = np.broadcast_to(y < 85, shape)
    xl = np.broadcast_to(x < 140, shape)
    seg[right & up & yl] = 8
    seg[right & up & ~yl] = 7
    seg[right & ~up & yl] = 5
    seg[right & ~up & ~yl] = 6
    seg[~right & xl] = 4
    seg[~right & ~xl & up] = 2
    seg[~right & ~xl & ~up] = 3
    lab[liver] = (L.COUINAUD_OFFSET + seg[liver]).astype(np.uint8)

    hilum = np.array([110.0, 70.0, 60.0])
    pv = _tube(shape, spacing, (130, 40, 30), hilum, 6)         # tronc extra-hépatique
    branches = [((60, 70, 60), 5), ((150, 70, 65), 4)]
    for end, r in branches:
        pv |= _tube(shape, spacing, hilum, end, r)
    for start, end in [((80, 70, 60), (55, 60, 100)), ((80, 70, 60), (50, 105, 50)),
                       ((60, 70, 60), (35, 95, 85)), ((150, 70, 65), (160, 95, 95)),
                       ((130, 70, 63), (125, 110, 75))]:
        pv |= _tube(shape, spacing, start, end, 3)

    bd = np.zeros(shape, bool)  # biliaire : parallèle et décalé de 7 mm en y
    for p0, p1, r in [((128, 47, 30), (110, 77, 60), 3.5), ((110, 77, 60), (60, 77, 60), 3),
                      ((110, 77, 60), (150, 77, 65), 2.5), ((80, 77, 60), (55, 67, 100), 2),
                      ((60, 77, 60), (35, 102, 85), 2)]:
        bd |= _tube(shape, spacing, p0, p1, r)

    ivc = _tube(shape, spacing, (118, 132, 0), (118, 132, 150), 9)
    hv = np.zeros(shape, bool)
    conf = (118, 125, 120)
    for end, r in [((40, 85, 110), 5), ((110, 80, 90), 4), ((160, 100, 110), 4)]:
        hv |= _tube(shape, spacing, conf, end, r)

    lab[bd & ~pv] = L.BILE_DUCT
    lab[pv] = L.PORTAL_VEIN
    lab[hv & ~ivc] = L.HEPATIC_VEIN
    lab[ivc] = L.IVC
    tc = np.asarray(tumor_center)
    tumor = np.broadcast_to((x - tc[0]) ** 2 + (y - tc[1]) ** 2 + (z - tc[2]) ** 2 <= tumor_radius ** 2, shape)
    lab[tumor & liver] = L.TUMOR
    return LabelVolume.from_spacing(lab, spacing)
