"""Volumes étiquetés, repères et plans de résection.

Les tableaux sont indexés [k, j, i] (convention numpy de Slicer et de
SimpleITK.GetArrayFromImage). La matrice ``ijk_to_world`` (4x4) relie les
indices voxel (i, j, k) aux coordonnées physiques en mm. Le repère "monde"
(RAS dans Slicer, LPS dans SimpleITK) n'a pas d'importance tant que le plan
de coupe est exprimé dans le même repère que le volume.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class LabelVolume:
    array: np.ndarray          # entiers, forme (K, J, I)
    ijk_to_world: np.ndarray   # 4x4

    @property
    def spacing(self) -> np.ndarray:
        """Taille de voxel (i, j, k) en mm."""
        return np.linalg.norm(self.ijk_to_world[:3, :3], axis=0)

    @property
    def spacing_kji(self) -> tuple:
        return tuple(float(s) for s in self.spacing[::-1])

    @property
    def voxel_volume_ml(self) -> float:
        return float(abs(np.linalg.det(self.ijk_to_world[:3, :3]))) / 1000.0

    @classmethod
    def from_spacing(cls, array, spacing=(1.0, 1.0, 1.0), origin=(0.0, 0.0, 0.0), direction=None):
        m = np.eye(4)
        d = np.eye(3) if direction is None else np.asarray(direction, float).reshape(3, 3)
        m[:3, :3] = d @ np.diag(spacing)
        m[:3, 3] = origin
        return cls(np.asarray(array), m)

    def crop(self, mask: np.ndarray, margin_mm: float = 15.0) -> "LabelVolume":
        """Recadre sur la boîte englobante de ``mask`` (+ marge) en conservant le repère."""
        idx = np.argwhere(mask)
        if idx.size == 0:
            raise ValueError("Masque vide : impossible de recadrer.")
        marg = np.ceil(margin_mm / np.array(self.spacing_kji)).astype(int)
        lo = np.maximum(idx.min(0) - marg, 0)
        hi = np.minimum(idx.max(0) + marg + 1, self.array.shape)
        sl = tuple(slice(a, b) for a, b in zip(lo, hi))
        t = np.eye(4)
        t[:3, 3] = lo[::-1]  # (i0, j0, k0)
        return LabelVolume(self.array[sl], self.ijk_to_world @ t)

    def world_coords(self, kji: np.ndarray) -> np.ndarray:
        """Indices (N,3) en ordre k,j,i -> coordonnées monde (N,3)."""
        ijk = np.asarray(kji, float)[:, ::-1]
        return ijk @ self.ijk_to_world[:3, :3].T + self.ijk_to_world[:3, 3]


@dataclass
class Plane:
    point: np.ndarray   # mm, repère monde
    normal: np.ndarray  # pointe vers le côté RÉSÉQUÉ

    def __post_init__(self):
        self.point = np.asarray(self.point, float)
        n = np.asarray(self.normal, float)
        self.normal = n / np.linalg.norm(n)

    def signed_distance(self, vol: LabelVolume) -> np.ndarray:
        """Distance signée (mm) de chaque voxel au plan ; > 0 côté réséqué."""
        m = vol.ijk_to_world
        g = self.normal @ m[:3, :3]                 # gradient en (i, j, k)
        c = float(self.normal @ (m[:3, 3] - self.point))
        K, J, I = vol.array.shape
        k = (np.arange(K, dtype=np.float32) * g[2]).reshape(-1, 1, 1)
        j = (np.arange(J, dtype=np.float32) * g[1]).reshape(1, -1, 1)
        i = (np.arange(I, dtype=np.float32) * g[0]).reshape(1, 1, -1)
        return (k + j + i + np.float32(c)).astype(np.float32)

    def side_mask(self, vol: LabelVolume) -> np.ndarray:
        return self.signed_distance(vol) > 0

    def flipped(self) -> "Plane":
        return Plane(self.point.copy(), -self.normal)


def fibonacci_directions(n: int, hemisphere: bool = True) -> np.ndarray:
    """Directions quasi uniformes sur la sphère (ou la demi-sphère z >= 0)."""
    m = 2 * n if hemisphere else n
    k = np.arange(m) + 0.5
    phi = np.arccos(1 - 2 * k / m)
    theta = np.pi * (1 + 5 ** 0.5) * k
    d = np.stack([np.cos(theta) * np.sin(phi), np.sin(theta) * np.sin(phi), np.cos(phi)], 1)
    if hemisphere:
        d = d[d[:, 2] >= 0][:n]
    return d
