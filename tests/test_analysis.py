import numpy as np
import pytest
from scipy import ndimage as ndi

from HepatoPlanLib import Anatomy, PatientInfo, Plane, analyze_resection, labels as L
from HepatoPlanLib.geometry import LabelVolume
from HepatoPlanLib.optimize import optimize_plane
from HepatoPlanLib.phantom import make_phantom
from HepatoPlanLib.report import to_json, to_markdown
from HepatoPlanLib.segmentation import split_portal_hepatic, couinaud_from_portal_branches


@pytest.fixture(scope="module")
def anat():
    return Anatomy(make_phantom())


RIGHT_HEPATECTOMY = Plane((110, 85, 75), (-1, 0, 0))


def test_volumes_are_conserved(anat):
    r = analyze_resection(anat, RIGHT_HEPATECTOMY)
    assert r.resected_ml + r.remnant_ml + 0 == pytest.approx(r.total_liver_ml - 0, abs=r.tumor_ml + 1)
    assert 0 < r.flr_pct < 100


def test_right_hepatectomy(anat):
    r = analyze_resection(anat, RIGHT_HEPATECTOMY, PatientInfo(weight_kg=70, height_cm=170))
    for s in ("V", "VI", "VII", "VIII"):
        assert r.segments[f"Segment {s}"]["resected_pct"] > 95
    for s in ("II", "III"):
        assert r.segments[f"Segment {s}"]["resected_pct"] == 0
    assert r.min_margin_mm > 10
    portal = r.vessels[L.PORTAL_VEIN]
    assert portal.n_sections >= 1 and portal.n_major_sections >= 1
    assert portal.at_risk_ml < 5          # le foie gauche reste perfusé
    assert not portal.trunk_removed
    assert r.sflr_pct is not None


def test_plane_orientation_follows_tumor(anat):
    p = anat.default_resected_side(RIGHT_HEPATECTOMY.flipped())
    assert p.normal[0] < 0


def test_tumor_crossed_by_plane_is_flagged(anat):
    r = analyze_resection(anat, Plane((55, 90, 80), (-1, 0, 0)))
    assert r.min_margin_mm < 0
    assert any(lvl == "critique" and "traversée" in msg for lvl, msg in r.alerts)


def test_disconnected_territory_detected(anat):
    """Résection en tranche à travers la branche portale gauche : le foie gauche distal perd sa perfusion."""
    K, J, I = anat.vol.array.shape
    x = anat.vol.world_coords(np.stack(np.meshgrid(np.arange(K), np.arange(J), np.arange(I), indexing="ij"), -1)
                              .reshape(-1, 3))[:, 0].reshape(K, J, I)
    slab = (x > 132) & (x < 142)
    r = analyze_resection(anat, slab)
    assert r.vessels[L.PORTAL_VEIN].at_risk_ml > 20
    assert r.flr_functional_pct < r.flr_pct


def test_low_flr_alert_cirrhosis(anat):
    r = analyze_resection(anat, Plane((140, 85, 75), (-1, 0, 0)), PatientInfo("cirrhose"))
    assert r.flr_threshold_pct == 40
    assert any(lvl == "critique" and "FLR" in msg for lvl, msg in r.alerts)


def test_optimizer_respects_margin_and_beats_right_hepatectomy(anat):
    cands = optimize_plane(anat, target_margin_mm=10, n_directions=600, n_refine=4)
    best = cands[0].result
    assert best.min_margin_mm >= 9.5
    assert best.flr_pct > analyze_resection(anat, RIGHT_HEPATECTOMY).flr_pct


def test_crop_and_uncrop_roundtrip(anat):
    full = anat.uncrop(anat.liver)
    assert full.shape == anat.full_shape
    assert full.sum() == anat.liver.sum()


def test_signed_distance_with_rotated_grid():
    arr = np.zeros((10, 10, 10), np.uint8)
    rot = np.array([[0, -1, 0], [1, 0, 0], [0, 0, 1]], float)
    v = LabelVolume.from_spacing(arr, (2, 1, 3), origin=(5, 0, 0), direction=rot)
    sd = Plane((0, 0, 0), (0, 1, 0)).signed_distance(v)
    # y_monde = 2 * i  (direction tourne i vers y)
    assert sd[0, 0, 3] == pytest.approx(6.0)
    assert sd[4, 7, 3] == pytest.approx(6.0)


def test_reports(anat):
    r = analyze_resection(anat, RIGHT_HEPATECTOMY)
    md = to_markdown(r)
    assert "Volumétrie" in md and "Veine porte" in md
    assert '"flr_pct"' in to_json(r)


def test_split_portal_hepatic():
    v = make_phantom()
    a = v.array
    vessels = np.isin(a, [L.PORTAL_VEIN, L.HEPATIC_VEIN])
    parench = np.isin(a, list(L.parenchyma_labels()))
    trunk = (a == L.PORTAL_VEIN) & ~ndi.binary_dilation(parench, iterations=2)  # tronc extra-hépatique
    assert trunk.any()
    portal, hepatic = split_portal_hepatic(vessels, trunk, a == L.IVC)
    truth_p = a == L.PORTAL_VEIN
    truth_h = a == L.HEPATIC_VEIN
    acc_p = (portal & truth_p).sum() / truth_p.sum()
    acc_h = (hepatic & truth_h).sum() / truth_h.sum()
    assert acc_p > 0.9 and acc_h > 0.9


def test_couinaud_from_branches():
    liver = np.ones((20, 20, 20), bool)
    br = np.zeros_like(liver, np.uint8)
    br[10, 10, 2] = 6
    br[10, 10, 17] = 3
    seg = couinaud_from_portal_branches(liver, br, (1, 1, 1))
    assert seg[5, 5, 0] == 6 and seg[5, 5, 19] == 3


@pytest.mark.parametrize("name,lab", [
    ("liver", L.LIVER), ("Foie", L.LIVER), ("liver_tumor", L.TUMOR), ("Tumeur 1", L.TUMOR),
    ("portal_vein_and_splenic_vein", L.PORTAL_VEIN), ("Veines sus-hépatiques", L.HEPATIC_VEIN),
    ("Artère hépatique", L.HEPATIC_ARTERY), ("Voies biliaires", L.BILE_DUCT),
    ("inferior_vena_cava", L.IVC), ("liver_vessels", L.PORTAL_VEIN), ("liver_segment_7", L.COUINAUD[7]), ("Segment IV", L.COUINAUD[4]),
    ("Segment VIII", L.COUINAUD[8]), ("spleen", None),
])
def test_label_from_name(name, lab):
    assert L.label_from_name(name) == lab
