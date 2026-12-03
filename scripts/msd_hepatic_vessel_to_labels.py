"""Convertit un cas MSD Task08 (Hepatic Vessel) en carte d'étiquettes HepatoPlan.

MSD fournit les vaisseaux intra-hépatiques (porte + sus-hépatiques confondus)
et la tumeur, annotés par des experts, mais pas le foie. Le foie, la VCI et le
tronc porte viennent de TotalSegmentator (tâche ``total``) ; les vaisseaux
sont ensuite séparés en porte / sus-hépatiques.

    TotalSegmentator -i img.nii.gz -o ts_total --roi_subset liver inferior_vena_cava portal_vein_and_splenic_vein
    python scripts/msd_hepatic_vessel_to_labels.py img.nii.gz lab.nii.gz ts_total out.nii.gz
"""
import os
import sys

import numpy as np
import SimpleITK as sitk

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "HepatoPlan"))
from HepatoPlanLib.segmentation import merge_labels  # noqa: E402


def main(img_path, msd_label_path, ts_dir, out_path):
    ref = sitk.ReadImage(img_path)
    msd = sitk.GetArrayFromImage(sitk.ReadImage(msd_label_path))

    def ts(name):
        p = os.path.join(ts_dir, name + ".nii.gz")
        if not os.path.exists(p):
            return None
        img = sitk.Resample(sitk.ReadImage(p), ref, sitk.Transform(), sitk.sitkNearestNeighbor)
        return sitk.GetArrayFromImage(img) > 0

    liver = ts("liver")
    vessels = msd == 1
    tumor = msd == 2
    liver = liver | tumor  # TotalSegmentator exclut parfois les grosses tumeurs du foie
    lab = merge_labels(liver, tumor, vessels, ts("portal_vein_and_splenic_vein"), ts("inferior_vena_cava"))
    out = sitk.GetImageFromArray(lab)
    out.CopyInformation(ref)
    sitk.WriteImage(out, out_path, True)
    print(out_path, np.bincount(lab.ravel()))


if __name__ == "__main__":
    main(*sys.argv[1:5])
