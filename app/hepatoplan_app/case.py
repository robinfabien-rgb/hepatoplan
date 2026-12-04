"""État d'un cas ouvert dans l'application : images, segmentation, maillages, coupes."""
from __future__ import annotations

import io
import os
import struct
import sys
import threading

import numpy as np
import SimpleITK as sitk
from scipy import ndimage as ndi
from skimage.measure import marching_cubes

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_HERE, "..", "..", "HepatoPlan"), os.path.join(getattr(sys, "_MEIPASS", ""), "HepatoPlan")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from HepatoPlanLib import labels as L  # noqa: E402
from HepatoPlanLib.analysis import Anatomy, PatientInfo, analyze_resection  # noqa: E402
from HepatoPlanLib.geometry import LabelVolume, Plane  # noqa: E402
from HepatoPlanLib.report import to_markdown  # noqa: E402

LPS_TO_RAS = np.array([-1.0, -1.0, 1.0])

STRUCTURES = [  # (clé, étiquettes, nom, couleur hex, opacité par défaut, pas marching cubes)
    ("liver", "liver", "Foie", "#c98b78", 0.28, 2),
    ("tumor", [L.TUMOR], "Tumeur", "#f2d43a", 1.0, 1),
    ("portal", [L.PORTAL_VEIN], "Veine porte", "#3f6fe8", 1.0, 1),
    ("hepatic", [L.HEPATIC_VEIN], "Veines sus-hépatiques", "#6ec3f2", 1.0, 1),
    ("artery", [L.HEPATIC_ARTERY], "Artère hépatique", "#e8463f", 1.0, 1),
    ("bile", [L.BILE_DUCT], "Voies biliaires", "#3fbf5a", 1.0, 1),
    ("ivc", [L.IVC], "Veine cave inférieure", "#5b86c9", 0.6, 2),
] + [(f"seg{s}", [L.COUINAUD[s]], L.NAMES[L.COUINAUD[s]],
      "#%02x%02x%02x" % tuple(int(255 * c) for c in L.COLORS[L.COUINAUD[s]]), 0.55, 2) for s in range(1, 9)]


def read_image(paths: list[str]) -> sitk.Image:
    """Un fichier volumique (NIfTI, NRRD, MHA) ou une série DICOM (plusieurs fichiers ou dossier)."""
    if len(paths) == 1 and os.path.isdir(paths[0]):
        paths = [os.path.join(paths[0], f) for f in sorted(os.listdir(paths[0]))]
    vol_ext = (".nii", ".nii.gz", ".nrrd", ".mha", ".mhd")
    if len(paths) == 1 and paths[0].lower().endswith(vol_ext):
        return sitk.ReadImage(paths[0])
    d = os.path.dirname(paths[0])
    reader = sitk.ImageSeriesReader()
    ids = reader.GetGDCMSeriesIDs(d)
    if not ids:
        raise ValueError("Aucune série DICOM lisible.")
    best = max(ids, key=lambda s: len(reader.GetGDCMSeriesFileNames(d, s)))
    reader.SetFileNames(reader.GetGDCMSeriesFileNames(d, best))
    return reader.Execute()


def taubin_smooth(verts, faces, iterations=8, lam=0.5, mu=-0.53):
    n = len(verts)
    e = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    e = np.concatenate([e, e[:, ::-1]])
    deg = np.bincount(e[:, 0], minlength=n).astype(np.float32)
    deg[deg == 0] = 1
    v = verts.astype(np.float32)
    for _ in range(iterations):
        for f in (lam, mu):
            nb = np.zeros_like(v)
            np.add.at(nb, e[:, 0], v[e[:, 1]])
            v = v + f * (nb / deg[:, None] - v)
    return v


def mesh_bytes(vol: LabelVolume, mask: np.ndarray, step: int = 1, smooth: bool = True) -> bytes | None:
    """Maillage binaire : [nV:uint32][nF:uint32][positions RAS float32 x3nV][indices uint32 x3nF]."""
    if mask.sum() < 8:
        return None
    m = np.pad(mask, 1).astype(np.float32)
    sp = np.array(vol.spacing_kji)
    # coupes épaisses : sur-échantillonnage de chaque axe vers ~ la résolution dans le plan (max x4)
    zoom = np.clip(np.round(sp / sp.min()), 1, 4)
    if smooth and zoom.max() > 1:
        # interpolation par carte de distance signée (« shape-based ») : transitions douces entre coupes
        b = m > 0.5
        sdf = ndi.distance_transform_edt(b, sampling=sp) - ndi.distance_transform_edt(~b, sampling=sp)
        sdf = ndi.zoom(sdf.astype(np.float32), zoom, order=3)
        sdf = ndi.gaussian_filter(sdf, 0.8)
        m = 1.0 / (1.0 + np.exp(-sdf / sp.min()))   # sigmoïde : isosurface 0,5 = frontière
    elif smooth:
        m = ndi.gaussian_filter(m, 0.6)
    try:
        verts, faces, _, _ = marching_cubes(m, 0.5, step_size=step)
    except (ValueError, RuntimeError):
        return None
    if smooth:
        verts = verts / zoom
    w = vol.world_coords(verts - 1) * LPS_TO_RAS
    if smooth and len(verts) > 50:
        w = taubin_smooth(w, faces, iterations=8 + 6 * int(zoom.max() > 1))
    faces = faces.astype(np.uint32)
    if np.linalg.det(vol.ijk_to_world[:3, :3]) * np.prod(LPS_TO_RAS) > 0:
        faces = faces[:, ::-1]  # orientation des normales vers l'extérieur
    return struct.pack("<II", len(w), len(faces)) + np.ascontiguousarray(w, np.float32).tobytes() + \
        np.ascontiguousarray(faces).tobytes()


class Case:
    def __init__(self, name: str, ct: sitk.Image | None, labels: np.ndarray, ref: sitk.Image):
        self.name = name
        self.lock = threading.RLock()
        self.ref = ref
        self.ct = None if ct is None else sitk.GetArrayFromImage(ct).astype(np.int16)
        self.labels = labels.astype(np.uint8)
        self.vol = LabelVolume.from_spacing(self.labels, ref.GetSpacing(), ref.GetOrigin(), ref.GetDirection())
        self.anat = Anatomy(self.vol)
        self.meshes: dict[str, bytes] = {}
        self.result = None
        self.plane = None
        self.patient = PatientInfo()

    # ------------------------------------------------------------------ fabrication
    @classmethod
    def from_files(cls, ct_paths, label_path=None, name="Cas"):
        ct = read_image(ct_paths)
        if label_path:
            lab_img = sitk.ReadImage(label_path)
            lab_img = sitk.Resample(lab_img, ct, sitk.Transform(), sitk.sitkNearestNeighbor)
            labels = sitk.GetArrayFromImage(lab_img)
        else:
            raise ValueError("Segmentation requise (ou lancer la segmentation automatique).")
        return cls(name, ct, labels, ct)

    @classmethod
    def demo(cls):
        from HepatoPlanLib.phantom import make_phantom

        v = make_phantom()
        img = sitk.GetImageFromArray(v.array)
        img.SetSpacing(tuple(float(s) for s in v.spacing))
        # orientation LPS cohérente : x du fantôme = droite -> gauche du patient
        hu = {0: -100, L.TUMOR: 45, L.PORTAL_VEIN: 190, L.HEPATIC_VEIN: 175, L.IVC: 165, L.BILE_DUCT: 15}
        ct = np.full(v.array.shape, 105, np.int16)
        for lab, val in hu.items():
            ct[v.array == lab] = val
        ct = ndi.gaussian_filter(ct.astype(np.float32), 0.7)
        ct += np.random.default_rng(1).normal(0, 9, ct.shape)
        body = np.zeros(v.array.shape, bool)
        K, J, I = body.shape
        zz, yy, xx = np.ogrid[:K, :J, :I]
        body = ((xx - I / 2) / (I / 2)) ** 2 + ((yy - J / 2) / (J / 2)) ** 2 <= 1.0
        ct = np.where(body | (v.array > 0), ct, -1000).astype(np.int16)
        ct_img = sitk.GetImageFromArray(ct)
        ct_img.CopyInformation(img)
        return cls("Fantôme de démonstration", ct_img, v.array, img)

    # ------------------------------------------------------------------ informations
    def info(self):
        a = self.anat
        center = a.vol.world_coords(np.argwhere(a.liver)[::50]).mean(0)
        structures = []
        present = set(np.unique(self.labels).tolist())
        for key, labs, name, color, opacity, _ in STRUCTURES:
            ok = a.liver.any() if labs == "liver" else any(lab in present for lab in labs)
            if ok:
                structures.append({"key": key, "name": name, "color": color, "opacity": opacity,
                                   "group": "segments" if key.startswith("seg") else "anatomie"})
        return {
            "name": self.name,
            "shape": list(self.labels.shape),
            "spacing": [float(s) for s in self.vol.spacing],
            "liver_center_ras": (center * LPS_TO_RAS).tolist(),
            "structures": structures,
            "has_ct": self.ct is not None,
            "slices": self.slice_geometry(),
            "default_plane": self.default_plane(),
        }

    def default_plane(self):
        """Plan initial : passe à 1 cm de la tumeur, orienté vers elle (sinon plan sagittal médian)."""
        a = self.anat
        liver_c = a.vol.world_coords(np.argwhere(a.liver)[::50]).mean(0)
        if a.tumor.any():
            tum_c = a.vol.world_coords(np.argwhere(a.tumor)).mean(0)
            n = tum_c - liver_c
            n = n / (np.linalg.norm(n) + 1e-9)
            proj = a.vol.world_coords(np.argwhere(a.tumor)) @ n
            point = liver_c + ((proj.min() - 10.0) - liver_c @ n) * n
        else:
            n, point = np.array([1.0, 0, 0]), liver_c
        return {"point": (point * LPS_TO_RAS).tolist(), "normal": (n * LPS_TO_RAS).tolist()}

    # ------------------------------------------------------------------ maillages
    def mesh(self, key: str) -> bytes | None:
        with self.lock:
            if key in self.meshes:
                return self.meshes[key]
            a = self.anat
            if key == "liver":
                data = mesh_bytes(a.vol, a.liver, 2)
            elif key.startswith("risk_"):
                m = self.result.masks.get(key.replace("risk_", "at_risk_")) if self.result else None
                return None if m is None else mesh_bytes(a.vol, m, 1)
            else:
                labs = next((s[1] for s in STRUCTURES if s[0] == key), None)
                if labs is None:
                    return None
                step = next(s[5] for s in STRUCTURES if s[0] == key)
                data = mesh_bytes(a.vol, np.isin(a.vol.array, labs), step)
            self.meshes[key] = data
            return data

    # ------------------------------------------------------------------ coupes 2D
    def _flips(self):
        d = np.asarray(self.ref.GetDirection()).reshape(3, 3)
        return np.sign(np.diag(d))  # signe des axes i, j, k en LPS

    def slice_geometry(self):
        """Pour chaque vue : taille en pixels, taille physique, et transformation pixel -> monde RAS."""
        m = self.vol.ijk_to_world
        K, J, I = self.labels.shape
        sx, sy, sz = self._flips()
        sp = self.vol.spacing
        out = {}
        # axiale : colonnes = i (gauche patient à droite de l'écran), lignes = j (antérieur en haut)
        for axis, (cols, rows, ncol, nrow, fcol, frow, depth) in {
            "axial": (0, 1, I, J, sx < 0, sy < 0, K),
            "coronal": (0, 2, I, K, sx < 0, sz > 0, J),
            "sagittal": (1, 2, J, K, sy < 0, sz > 0, I),
        }.items():
            out[axis] = {"width": ncol, "height": nrow, "depth": depth,
                         "pixel_w": float(sp[cols]), "pixel_h": float(sp[rows]),
                         "flip_cols": bool(fcol), "flip_rows": bool(frow)}
        out["ijk_to_ras"] = (np.diag([*LPS_TO_RAS, 1.0]) @ m).tolist()
        return out

    def slice_png(self, axis: str, index: int, kind: str, wl: float = 60, ww: float = 400) -> bytes:
        from PIL import Image

        g = self.slice_geometry()[axis]
        index = int(np.clip(index, 0, g["depth"] - 1))
        if kind == "ct":
            src = self.ct if self.ct is not None else (self.labels > 0).astype(np.int16) * 100
        else:
            src = self.labels
        sl = {"axial": lambda a: a[index], "coronal": lambda a: a[:, index, :],
              "sagittal": lambda a: a[:, :, index]}[axis](src)
        # tableaux : axial (J, I) ; coronal (K, I) ; sagittal (K, J) -> lignes = 2e axe de la vue
        if g["flip_cols"]:
            sl = sl[:, ::-1]
        if g["flip_rows"]:
            sl = sl[::-1, :]
        if kind == "ct":
            lo = wl - ww / 2
            img = np.clip((sl.astype(np.float32) - lo) / ww * 255, 0, 255).astype(np.uint8)
            pil = Image.fromarray(img, "L")
        else:
            rgba = np.zeros((*sl.shape, 4), np.uint8)
            for lab, col in L.COLORS.items():
                if lab == L.LIVER:
                    continue
                m = sl == lab
                if m.any():
                    rgba[m] = (*(int(255 * c) for c in col), 170 if lab < 10 else 70)
            if kind == "overlay" and self.result is not None:
                rem = self._result_slice(axis, index, "remnant", g)
                res = self._result_slice(axis, index, "resected", g)
                risk = self._result_slice(axis, index, "risk", g)
                base = (sl == L.LIVER) | (sl >= 10)
                rgba[rem & base & (rgba[..., 3] < 100)] = (70, 200, 110, 70)
                rgba[res & base & (rgba[..., 3] < 100)] = (230, 80, 80, 80)
                rgba[risk & (rgba[..., 3] < 100)] = (255, 150, 30, 150)
            elif kind == "overlay":
                rgba[(sl == L.LIVER) & (rgba[..., 3] == 0)] = (200, 140, 120, 45)
            pil = Image.fromarray(rgba, "RGBA")
        buf = io.BytesIO()
        pil.save(buf, "PNG", compress_level=1)
        return buf.getvalue()

    def _result_slice(self, axis, index, which, g):
        a = self.anat
        if which == "risk":
            m = np.zeros(a.vol.array.shape, bool)
            for k, v in self.result.masks.items():
                if k.startswith("at_risk_"):
                    m |= v
        else:
            m = self.result.masks[which]
        full = a.uncrop(m)
        sl = {"axial": lambda x: x[index], "coronal": lambda x: x[:, index, :],
              "sagittal": lambda x: x[:, :, index]}[axis](full)
        if g["flip_cols"]:
            sl = sl[:, ::-1]
        if g["flip_rows"]:
            sl = sl[::-1, :]
        return sl

    # ------------------------------------------------------------------ analyse
    def analyze(self, point_ras, normal_ras, patient: PatientInfo, margin: float, flip: bool = False):
        with self.lock:
            plane = Plane(np.asarray(point_ras) * LPS_TO_RAS, np.asarray(normal_ras) * LPS_TO_RAS)
            plane = self.anat.default_resected_side(plane)
            if flip:
                plane = plane.flipped()
            res = analyze_resection(self.anat, plane, patient, margin)
            self.result, self.plane, self.patient = res, plane, patient
            d = res.to_dict()
            d["resected_normal_ras"] = (plane.normal * LPS_TO_RAS).tolist()
            d["risk_meshes"] = [k.replace("at_risk_", "risk_") for k in res.masks if k.startswith("at_risk_")]
            d["alerts"] = [{"level": lvl, "message": msg} for lvl, msg in res.alerts]
            return d

    def optimize(self, patient: PatientInfo, margin: float, progress=None):
        from HepatoPlanLib.optimize import optimize_plane

        with self.lock:
            cands = optimize_plane(self.anat, patient, margin, progress=progress)
        return [{
            "point": (c.plane.point * LPS_TO_RAS).tolist(),
            "normal": (c.plane.normal * LPS_TO_RAS).tolist(),
            "flr_pct": c.result.flr_pct, "flr_functional_pct": c.result.flr_functional_pct,
            "min_margin_mm": c.result.min_margin_mm, "score": c.result.score,
            "major_sections": sum(v.n_major_sections for v in c.result.vessels.values()),
        } for c in cands]

    def report_markdown(self):
        if self.result is None:
            return "Aucune analyse."
        return to_markdown(self.result, self.patient, title=f"Planification d'hépatectomie — {self.name}")

    def save_labels(self, path):
        out = sitk.GetImageFromArray(self.labels)
        out.CopyInformation(self.ref)
        sitk.WriteImage(out, path, True)
