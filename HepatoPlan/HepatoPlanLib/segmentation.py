"""Segmentation automatique et recalage scanner / IRM.

* Scanner : TotalSegmentator (modèles nnU-Net open source) —
  tâches ``total`` (foie, VCI, tronc porte), ``liver_vessels`` (vaisseaux
  intra-hépatiques + tumeurs) et ``liver_segments`` (Couinaud I-VIII).
  Les vaisseaux intra-hépatiques sont ensuite séparés en réseau porte
  et réseau sus-hépatique par compétition de croissance depuis le tronc
  porte et la VCI.
* IRM (bili-IRM T2) : rehaussement des structures tubulaires claires
  (filtre de Frangi) dans le foie recalé, pour les voies biliaires.
  Méthode classique de premier niveau, à remplacer par un modèle appris
  (nnU-Net) dès qu'un jeu annoté est disponible.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile

import numpy as np
from scipy import ndimage as ndi

from . import labels as L

CONN26 = np.ones((3, 3, 3), bool)


# --------------------------------------------------------------- TotalSegmentator
def totalsegmentator_executable() -> str | None:
    """Chemin de l'exécutable TotalSegmentator (PATH, ou dossier scripts de l'interpréteur courant,
    ce qui couvre l'installation dans le Python de Slicer)."""
    import sys
    import sysconfig

    exe = shutil.which("TotalSegmentator")
    if exe:
        return exe
    for d in {sysconfig.get_path("scripts"), os.path.dirname(sys.executable)}:
        for name in ("TotalSegmentator", "TotalSegmentator.exe"):
            p = os.path.join(d, name)
            if os.path.exists(p):
                return p
    return None


def totalsegmentator_available() -> bool:
    return totalsegmentator_executable() is not None


def run_totalsegmentator(ct_path: str, out_dir: str, task: str, fast: bool = False, device: str | None = None,
                         roi_subset: list | None = None):
    exe = totalsegmentator_executable()
    if exe is None:
        raise RuntimeError("TotalSegmentator introuvable : pip install TotalSegmentator")
    cmd = [exe, "-i", ct_path, "-o", out_dir, "--task", task]
    if fast:
        cmd.append("--fast")
    if device:
        cmd += ["--device", device]
    if roi_subset:
        cmd += ["--roi_subset", *roi_subset]
    subprocess.run(cmd, check=True)


def segment_ct(ct_path: str, out_path: str, fast: bool = False, device: str | None = None,
               work_dir: str | None = None, log=print):
    """Pipeline complet scanner -> carte d'étiquettes HepatoPlan (NIfTI)."""
    import SimpleITK as sitk

    work = work_dir or tempfile.mkdtemp(prefix="hepatoplan_")
    d_total, d_vess, d_seg = (os.path.join(work, x) for x in ("total", "vessels", "segments"))
    log("1/3 TotalSegmentator : foie, VCI, tronc porte")
    run_totalsegmentator(ct_path, d_total, "total", fast, device,
                         roi_subset=["liver", "inferior_vena_cava", "portal_vein_and_splenic_vein"])
    log("2/3 TotalSegmentator : vaisseaux intra-hépatiques et tumeurs")
    run_totalsegmentator(ct_path, d_vess, "liver_vessels", False, device)
    log("3/3 TotalSegmentator : segments de Couinaud")
    try:
        run_totalsegmentator(ct_path, d_seg, "liver_segments", False, device)
    except subprocess.CalledProcessError:
        log("   (segments de Couinaud indisponibles — licence/poids absents ; on continue sans)")
        d_seg = None

    ref = sitk.ReadImage(ct_path)

    def load(d, name):
        p = os.path.join(d, name + ".nii.gz") if d else None
        if not p or not os.path.exists(p):
            return None
        img = sitk.Resample(sitk.ReadImage(p), ref, sitk.Transform(), sitk.sitkNearestNeighbor)
        return sitk.GetArrayFromImage(img) > 0

    liver = load(d_total, "liver")
    ivc = load(d_total, "inferior_vena_cava")
    portal_trunk = load(d_total, "portal_vein_and_splenic_vein")
    vess = load(d_vess, "liver_vessels")
    tumor = load(d_vess, "liver_tumor")
    segs = {s: load(d_seg, f"liver_segment_{s}") for s in range(1, 9)} if d_seg else {}

    lab = merge_labels(liver, tumor, vess, portal_trunk, ivc, segs, log=log)
    out = sitk.GetImageFromArray(lab.astype(np.uint8))
    out.CopyInformation(ref)
    sitk.WriteImage(out, out_path, True)
    log(f"Segmentation écrite : {out_path}")
    return out_path


def merge_labels(liver, tumor, vessels, portal_trunk, ivc, segments: dict | None = None, log=print):
    """Fusionne des masques binaires en une carte d'étiquettes HepatoPlan."""
    shape = liver.shape
    lab = np.zeros(shape, np.uint8)
    lab[liver] = L.LIVER
    for s, m in (segments or {}).items():
        if m is not None:
            lab[m & liver] = L.COUINAUD[s]
    if ivc is not None:
        lab[ivc] = L.IVC
    if vessels is not None and vessels.any():
        portal, hepatic = split_portal_hepatic(vessels, portal_trunk, ivc)
        lab[hepatic] = L.HEPATIC_VEIN
        lab[portal] = L.PORTAL_VEIN
        log(f"   vaisseaux : {portal.sum()} vx porte, {hepatic.sum()} vx sus-hépatiques")
    if portal_trunk is not None:
        lab[portal_trunk & ~liver & (lab == 0)] = L.PORTAL_VEIN
    if tumor is not None:
        lab[tumor] = L.TUMOR
    return lab


def split_portal_hepatic(vessels: np.ndarray, portal_trunk, ivc):
    """Sépare les vaisseaux intra-hépatiques en réseau porte / sus-hépatique.

    Croissance compétitive (ligne de partage des eaux) dans le masque des
    vaisseaux, depuis le tronc porte et la VCI, sur l'opposé du rayon local :
    les frontières tombent aux rétrécissements (croisements porte/sus-hépatiques).
    Sans tronc porte ni VCI, tout est renvoyé comme porte.
    """
    from skimage.segmentation import watershed

    if portal_trunk is None or ivc is None or not portal_trunk.any() or not ivc.any():
        return vessels.copy(), np.zeros_like(vessels)
    markers = np.zeros(vessels.shape, np.int32)
    allm = vessels | portal_trunk | ivc
    markers[ndi.binary_dilation(portal_trunk, CONN26, 2) & allm] = 1
    markers[ndi.binary_dilation(ivc, CONN26, 2) & allm & (markers == 0)] = 2
    dist = ndi.distance_transform_edt(allm)
    ws = watershed(-dist, markers, mask=allm, connectivity=2)
    return vessels & (ws == 1), vessels & (ws == 2)


def couinaud_from_portal_branches(liver: np.ndarray, branch_labels: np.ndarray, spacing_kji):
    """Segments = territoires des branches portales étiquetées (1-8) :
    chaque voxel du foie est rattaché à la branche la plus proche (Voronoï)."""
    seeds = branch_labels > 0
    ind = ndi.distance_transform_edt(~seeds, sampling=spacing_kji, return_distances=False, return_indices=True)
    seg = branch_labels[ind[0], ind[1], ind[2]]
    return np.where(liver, seg, 0)


# --------------------------------------------------------------- IRM / voies biliaires
def register_mr_to_ct(ct_img, mr_img, ct_liver_mask=None, deformable: bool = True, log=print):
    """Recale l'IRM sur le scanner (rigide puis B-spline, information mutuelle).
    Retourne l'IRM rééchantillonnée dans la grille du scanner et la transformation."""
    import SimpleITK as sitk

    fixed = sitk.Cast(ct_img, sitk.sitkFloat32)
    moving = sitk.Cast(mr_img, sitk.sitkFloat32)
    reg = sitk.ImageRegistrationMethod()
    reg.SetMetricAsMattesMutualInformation(50)
    reg.SetMetricSamplingStrategy(reg.RANDOM)
    reg.SetMetricSamplingPercentage(0.05, seed=42)
    if ct_liver_mask is not None:
        m = sitk.GetImageFromArray(ndi.binary_dilation(ct_liver_mask, CONN26, 10).astype(np.uint8))
        m.CopyInformation(ct_img)
        reg.SetMetricFixedMask(m)
    reg.SetInterpolator(sitk.sitkLinear)
    reg.SetOptimizerAsRegularStepGradientDescent(2.0, 1e-4, 300)
    reg.SetOptimizerScalesFromPhysicalShift()
    reg.SetShrinkFactorsPerLevel([4, 2, 1])
    reg.SetSmoothingSigmasPerLevel([2, 1, 0])
    init = sitk.CenteredTransformInitializer(fixed, moving, sitk.Euler3DTransform(),
                                             sitk.CenteredTransformInitializerFilter.MOMENTS)
    reg.SetInitialTransform(init, inPlace=False)
    log("Recalage rigide IRM -> scanner…")
    tx = reg.Execute(fixed, moving)
    if deformable:
        log("Recalage déformable (B-spline)…")
        bs = sitk.BSplineTransformInitializer(fixed, [8, 8, 8])
        reg2 = sitk.ImageRegistrationMethod()
        reg2.SetMetricAsMattesMutualInformation(50)
        reg2.SetMetricSamplingStrategy(reg2.RANDOM)
        reg2.SetMetricSamplingPercentage(0.05, seed=42)
        if ct_liver_mask is not None:
            reg2.SetMetricFixedMask(m)
        reg2.SetInterpolator(sitk.sitkLinear)
        reg2.SetOptimizerAsLBFGSB(1e-5, 100)
        reg2.SetMovingInitialTransform(tx)
        reg2.SetInitialTransform(bs, inPlace=True)
        reg2.SetShrinkFactorsPerLevel([2, 1])
        reg2.SetSmoothingSigmasPerLevel([1, 0])
        reg2.Execute(fixed, moving)
        tx = sitk.CompositeTransform([tx, bs])
    out = sitk.Resample(mr_img, ct_img, tx, sitk.sitkLinear, 0.0, mr_img.GetPixelID())
    return out, tx


def enhance_bile_ducts(mr_array: np.ndarray, liver_mask: np.ndarray, spacing_kji,
                       sigmas_mm=(1.0, 1.5, 2.5, 3.5), threshold: float | None = None,
                       min_size_vx: int = 50):
    """Voies biliaires sur bili-IRM T2 (structures tubulaires hyperintenses).

    Filtre de Frangi multi-échelle limité au foie (dilaté pour la voie
    biliaire principale), seuillage (Otsu par défaut), nettoyage des petites
    composantes. Renvoie (masque, carte de « tubularité »).
    """
    from skimage.filters import frangi, threshold_otsu

    roi = ndi.binary_dilation(liver_mask, CONN26, iterations=8)
    img = mr_array.astype(np.float32)
    lo, hi = np.percentile(img[roi], [1, 99.5])
    img = np.clip((img - lo) / max(hi - lo, 1e-6), 0, 1)
    img[~roi] = 0
    s_vox = [s / float(np.mean(spacing_kji)) for s in sigmas_mm]
    ves = frangi(img, sigmas=s_vox, black_ridges=False)
    ves[~roi] = 0
    if threshold is None:
        vals = ves[roi & (ves > 0)]
        threshold = threshold_otsu(vals) if vals.size else 1.0
    m = ves > threshold
    comp, n = ndi.label(m, CONN26)
    if n:
        sizes = ndi.sum(m, comp, range(1, n + 1))
        m = np.isin(comp, np.nonzero(sizes >= min_size_vx)[0] + 1)
    return m, ves
