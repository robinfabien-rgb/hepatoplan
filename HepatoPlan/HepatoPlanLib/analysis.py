"""Analyse d'une résection hépatique virtuelle.

Pour un plan de coupe (ou un masque de résection quelconque) on calcule :

* la volumétrie : foie total, tumeur, foie restant (FLR), FLR standardisé ;
* les marges tumorales ;
* pour chaque réseau (porte, artère, sus-hépatiques, voies biliaires) :
  les sections, leur diamètre, et le territoire du foie restant qui perd
  sa connexion au tronc (dévascularisé, congestif ou mal drainé) ;
* le FLR « fonctionnel » une fois ces territoires retirés ;
* l'atteinte de chaque segment de Couinaud ;
* des alertes de risque selon la qualité du parenchyme.

Outil de recherche : aucun résultat ne doit guider seul une décision clinique.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage as ndi

from . import labels as L
from .geometry import LabelVolume, Plane

CONN26 = np.ones((3, 3, 3), bool)

# Seuils minimaux de FLR (% du volume fonctionnel) couramment admis
FLR_THRESHOLDS = {
    "normal": 20.0,
    "chimiotherapie": 30.0,
    "steatose": 30.0,
    "cirrhose": 40.0,
}
QUALITY_LABELS = {
    "normal": "Foie sain",
    "chimiotherapie": "Après chimiothérapie lourde",
    "steatose": "Stéatose significative",
    "cirrhose": "Cirrhose / fibrose avancée (Child A)",
}
MAJOR_VESSEL_MM = 5.0


@dataclass
class PatientInfo:
    liver_quality: str = "normal"
    weight_kg: float | None = None
    height_cm: float | None = None

    @property
    def bsa(self) -> float | None:
        """Surface corporelle (Mosteller), m²."""
        if self.weight_kg and self.height_cm:
            return float(np.sqrt(self.weight_kg * self.height_cm / 3600.0))
        return None

    @property
    def standard_liver_volume_ml(self) -> float | None:
        """Volume hépatique standard (formule de Vauthey 2002)."""
        b = self.bsa
        return None if b is None else -794.41 + 1267.28 * b

    @property
    def flr_threshold(self) -> float:
        return FLR_THRESHOLDS.get(self.liver_quality, 20.0)


def _edt(mask_background: np.ndarray, spacing, **kw):
    return ndi.distance_transform_edt(mask_background, sampling=spacing, **kw)


class Anatomy:
    """Anatomie pré-calculée (recadrée sur le foie) réutilisable pour de nombreux plans."""

    def __init__(self, vol: LabelVolume, root_points: dict | None = None, crop_margin_mm: float = 25.0):
        parench_full = np.isin(vol.array, list(L.parenchyma_labels()))
        if not parench_full.any():
            raise ValueError("Aucun parenchyme hépatique (étiquette foie/segments) dans la segmentation.")
        self.full_shape = vol.array.shape
        self.vol = vol.crop(parench_full, crop_margin_mm)
        self._crop_offset_kji = np.round(
            np.linalg.solve(vol.ijk_to_world, self.vol.ijk_to_world[:, 3])[:3][::-1]).astype(int)
        a = self.vol.array
        sp = self.vol.spacing_kji
        self.spacing = sp
        self.voxel_ml = self.vol.voxel_volume_ml

        parench = np.isin(a, list(L.parenchyma_labels()))
        self.tumor = a == L.TUMOR
        vessels_any = np.isin(a, list(L.VESSEL_LABELS) + [L.IVC])
        it = int(np.clip(np.ceil(4.0 / min(sp)), 1, 5))
        closed = ndi.binary_closing(parench, CONN26, iterations=it) | parench
        self.liver = ndi.binary_fill_holes(parench | (vessels_any & closed))
        if L.IVC in np.unique(a):  # la VCI n'est pas du parenchyme
            self.liver &= a != L.IVC

        self.tumor_labels, self.n_tumors = ndi.label(self.tumor, CONN26)
        self.segments = {s: (a == L.COUINAUD[s]) for s in range(1, 9) if (a == L.COUINAUD[s]).any()}

        self.vessels: dict[int, np.ndarray] = {}
        self.radius: dict[int, np.ndarray] = {}
        self.roots: dict[int, np.ndarray] = {}
        self.connected0: dict[int, np.ndarray] = {}
        self.root_warning: dict[int, str] = {}
        root_points = root_points or {}
        for lab in L.VESSEL_LABELS:
            v = a == lab
            if v.sum() < 20:
                continue
            self.vessels[lab] = v
            self.radius[lab] = _edt(v, sp).astype(np.float32)
            self.roots[lab] = self._find_root(lab, v, root_points.get(lab))
            comp, _ = ndi.label(v, CONN26)
            ids = np.unique(comp[self.roots[lab]])
            self.connected0[lab] = np.isin(comp, ids[ids > 0])

    # ------------------------------------------------------------------ racines
    def _find_root(self, lab, v, root_point):
        """Tronc d'un réseau : point fourni, sinon partie extra-hépatique, sinon voxel le plus épais."""
        sp = self.spacing
        if root_point is not None:
            idx = np.argwhere(v)
            w = self.vol.world_coords(idx)
            r = np.zeros_like(v)
            r[tuple(idx[np.argmin(np.linalg.norm(w - np.asarray(root_point), axis=1))])] = True
            return ndi.binary_dilation(r, CONN26, iterations=2) & v
        if lab == L.HEPATIC_VEIN and (self.vol.array == L.IVC).any():
            near_ivc = ndi.binary_dilation(self.vol.array == L.IVC, CONN26, iterations=2) & v
            if near_ivc.any():
                return near_ivc
        extra = v & ~ndi.binary_dilation(self.liver & ~v, CONN26, iterations=1)
        extra &= ~self.liver
        if extra.sum() >= 10:
            comp, n = ndi.label(extra, CONN26)
            sizes = ndi.sum(extra, comp, range(1, n + 1))
            return comp == (int(np.argmax(sizes)) + 1)
        rad = self.radius[lab]
        thr = np.percentile(rad[v], 99.5)
        self.root_warning[lab] = ("tronc estimé au segment le plus large (pas de partie extra-hépatique) : "
                                  "placer un point de référence pour plus de fiabilité")
        thick = v & (rad >= thr)
        comp, n = ndi.label(thick, CONN26)
        sizes = ndi.sum(thick, comp, range(1, n + 1))
        return comp == (int(np.argmax(sizes)) + 1)

    # ---------------------------------------------------------------- utilitaires
    def uncrop(self, mask: np.ndarray) -> np.ndarray:
        out = np.zeros(self.full_shape, mask.dtype)
        o = self._crop_offset_kji
        out[o[0]:o[0] + mask.shape[0], o[1]:o[1] + mask.shape[1], o[2]:o[2] + mask.shape[2]] = mask
        return out

    def ml(self, mask) -> float:
        return float(np.count_nonzero(mask)) * self.voxel_ml

    def default_resected_side(self, plane: Plane) -> Plane:
        """Oriente le plan pour que la normale pointe vers la (majorité de la) tumeur."""
        if not self.tumor.any():
            return plane
        sd = plane.signed_distance(self.vol)
        return plane if (sd[self.tumor] > 0).mean() >= 0.5 else plane.flipped()


@dataclass
class VesselResult:
    label: int
    name: str
    n_sections: int = 0
    section_diameters_mm: list = field(default_factory=list)
    n_major_sections: int = 0
    at_risk_ml: float = 0.0
    at_risk_pct_of_flr: float = 0.0
    trunk_removed: bool = False
    warning: str = ""


@dataclass
class TumorResult:
    index: int
    volume_ml: float
    margin_mm: float
    in_remnant_pct: float


@dataclass
class ResectionResult:
    total_liver_ml: float
    tumor_ml: float
    resected_ml: float
    remnant_ml: float
    flr_pct: float
    sflr_pct: float | None
    flr_functional_ml: float
    flr_functional_pct: float
    flr_threshold_pct: float
    min_margin_mm: float | None
    tumors: list
    vessels: dict
    segments: dict
    alerts: list
    score: float
    masks: dict = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "masks"}
        d["tumors"] = [t.__dict__ for t in self.tumors]
        d["vessels"] = {L.NAMES[k]: v.__dict__ for k, v in self.vessels.items()}
        return d


def _sections(removed, remaining, radius, spacing_min):
    """Composantes de l'interface coupée et leur diamètre (mm)."""
    band = (removed & ndi.binary_dilation(remaining, CONN26)) | (remaining & ndi.binary_dilation(removed, CONN26))
    if not band.any():
        return []
    comp, n = ndi.label(band, CONN26)
    rmax = ndi.maximum(radius, comp, range(1, n + 1))
    return sorted((float(2 * r + 0.5 * spacing_min) for r in np.atleast_1d(rmax)), reverse=True)


def analyze_resection(anat: Anatomy, resection, patient: PatientInfo | None = None,
                      target_margin_mm: float = 10.0, keep_masks: bool = True,
                      vessels: bool = True) -> ResectionResult:
    """Analyse une résection.

    ``resection`` : un :class:`Plane` (normale vers le côté réséqué) ou un masque
    booléen de même forme que ``anat.vol.array`` (zone réséquée).
    """
    patient = patient or PatientInfo()
    sp = anat.spacing
    if isinstance(resection, Plane):
        sd = resection.signed_distance(anat.vol)
        side = sd > 0
    else:
        side = np.asarray(resection, bool)
        if side.shape != anat.vol.array.shape:
            side = side[tuple(slice(o, o + s) for o, s in zip(anat._crop_offset_kji, anat.vol.array.shape))]
        sd = None
    resected = anat.liver & side
    remnant = anat.liver & ~side

    tlv = anat.ml(anat.liver)
    tum = anat.ml(anat.tumor)
    res_ml = anat.ml(resected)
    rem_ml = anat.ml(remnant & ~anat.tumor)
    functional_total = max(tlv - tum, 1e-6)
    flr_pct = 100.0 * rem_ml / functional_total
    slv = patient.standard_liver_volume_ml
    sflr = 100.0 * rem_ml / slv if slv else None

    # -- marges tumorales
    tumors = []
    if anat.n_tumors:
        if sd is None:
            d_rem = _edt(~remnant, sp)
        for t in range(1, anat.n_tumors + 1):
            m = anat.tumor_labels == t
            inside = float((m & remnant).sum()) / max(m.sum(), 1) * 100
            if sd is not None:
                margin = float(sd[m].min())
            else:
                margin = float(d_rem[m].min()) if inside == 0 else -1.0
            tumors.append(TumorResult(t, anat.ml(m), margin, inside))
    min_margin = min((t.margin_mm for t in tumors), default=None)

    # -- réseaux
    vres = {}
    at_risk_union_func = np.zeros_like(remnant)
    at_risk_union_all = np.zeros_like(remnant)
    masks = {"resected": resected, "remnant": remnant}
    if vessels:
        for lab, v in anat.vessels.items():
            r = VesselResult(lab, L.NAMES[lab], warning=anat.root_warning.get(lab, ""))
            removed = v & resected
            remaining = v & ~resected
            r.section_diameters_mm = [round(x, 1) for x in _sections(removed, remaining, anat.radius[lab], min(sp))]
            r.n_sections = len(r.section_diameters_mm)
            r.n_major_sections = sum(d >= MAJOR_VESSEL_MM for d in r.section_diameters_mm)
            root = anat.roots[lab] & remaining
            if not root.any():
                r.trunk_removed = True
                r.warning = "tronc du réseau situé dans la zone réséquée (vérifier le point de référence)"
            if removed.any():
                comp, _ = ndi.label(remaining, CONN26)
                ids = np.unique(comp[root])
                connected = np.isin(comp, ids[ids > 0])
                orphan = remaining & anat.connected0[lab] & ~connected & anat.liver
                if orphan.any():
                    seeds = remaining & anat.connected0[lab] & anat.liver
                    # territoire = voxels dont le vaisseau (encore perfusé) le plus proche est orphelin
                    ind = _edt(~seeds, sp, return_distances=False, return_indices=True)
                    nearest_orphan = orphan[ind[0], ind[1], ind[2]]
                    risk = remnant & nearest_orphan
                    r.at_risk_ml = anat.ml(risk)
                    r.at_risk_pct_of_flr = 100.0 * r.at_risk_ml / max(rem_ml, 1e-6)
                    masks[f"at_risk_{lab}"] = risk
                    at_risk_union_all |= risk
                    if lab != L.HEPATIC_VEIN:
                        at_risk_union_func |= risk
            vres[lab] = r

    flr_func_ml = anat.ml(remnant & ~anat.tumor & ~at_risk_union_all)
    flr_func_pct = 100.0 * flr_func_ml / functional_total

    # -- segments de Couinaud
    segs = {}
    for s, m in anat.segments.items():
        tot = anat.ml(m)
        segs[L.NAMES[L.COUINAUD[s]]] = {
            "volume_ml": round(tot, 1),
            "resected_pct": round(100.0 * anat.ml(m & resected) / max(tot, 1e-6), 1),
        }

    # -- alertes
    alerts = []
    thr = patient.flr_threshold
    if flr_pct < thr:
        alerts.append(("critique", f"FLR {flr_pct:.1f} % < seuil {thr:.0f} % ({QUALITY_LABELS.get(patient.liver_quality, '')}) : "
                                   "risque d'insuffisance hépatique post-opératoire ; discuter embolisation portale / ALPPS / 2 temps"))
    elif flr_func_pct < thr:
        alerts.append(("élevé", f"FLR fonctionnel {flr_func_pct:.1f} % < seuil {thr:.0f} % une fois retirés les territoires "
                                "dévascularisés/congestifs"))
    if sflr is not None and sflr < thr:
        alerts.append(("élevé", f"FLR standardisé (Vauthey) {sflr:.1f} % < {thr:.0f} %"))
    for t in tumors:
        if t.margin_mm < 0:
            alerts.append(("critique", f"Tumeur {t.index} traversée par le plan ({t.in_remnant_pct:.0f} % dans le foie restant) : R1/R2"))
        elif t.margin_mm < target_margin_mm - 0.5:  # tolérance d'arrondi voxel
            alerts.append(("modéré", f"Tumeur {t.index} : marge {t.margin_mm:.1f} mm < {target_margin_mm:.0f} mm"))
    for lab, r in vres.items():
        if r.at_risk_pct_of_flr >= 5:
            alerts.append(("élevé" if r.at_risk_pct_of_flr >= 15 else "modéré",
                           f"{r.name} : {r.at_risk_ml:.0f} mL ({r.at_risk_pct_of_flr:.0f} % du FLR) exposés à {L.VESSEL_CONSEQUENCE[lab]}"))
        if r.n_major_sections:
            alerts.append(("info", f"{r.name} : {r.n_major_sections} section(s) ≥ {MAJOR_VESSEL_MM:.0f} mm "
                                   f"(max {r.section_diameters_mm[0]:.1f} mm)"))
        if r.warning:
            alerts.append(("info", f"{r.name} : {r.warning}"))

    # -- score (plus haut = meilleur) utilisé par l'optimiseur
    score = flr_func_pct - 1.0 * sum(r.n_major_sections for r in vres.values())
    if min_margin is not None:
        score -= 5.0 * max(0.0, target_margin_mm - min_margin)
    if flr_pct < thr:
        score -= 2.0 * (thr - flr_pct)

    return ResectionResult(
        total_liver_ml=round(tlv, 1), tumor_ml=round(tum, 1), resected_ml=round(res_ml, 1),
        remnant_ml=round(rem_ml, 1), flr_pct=round(flr_pct, 1),
        sflr_pct=None if sflr is None else round(sflr, 1),
        flr_functional_ml=round(flr_func_ml, 1), flr_functional_pct=round(flr_func_pct, 1),
        flr_threshold_pct=thr, min_margin_mm=None if min_margin is None else round(min_margin, 1),
        tumors=tumors, vessels=vres, segments=segs, alerts=alerts, score=round(score, 2),
        masks=masks if keep_masks else {},
    )
