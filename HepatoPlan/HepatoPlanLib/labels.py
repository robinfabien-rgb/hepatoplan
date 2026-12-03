"""Convention d'étiquettes (label map unique) utilisée dans tout HepatoPlan.

Toutes les structures sont stockées dans une seule carte d'étiquettes 3D
(entiers), ce qui simplifie l'échange entre Slicer, la ligne de commande et
les jeux de données publics.
"""

LIVER = 1
TUMOR = 2
PORTAL_VEIN = 3
HEPATIC_VEIN = 4
HEPATIC_ARTERY = 5
BILE_DUCT = 6
IVC = 7  # veine cave inférieure

# Segments de Couinaud : 11 = segment I ... 18 = segment VIII
COUINAUD_OFFSET = 10
COUINAUD = {s: COUINAUD_OFFSET + s for s in range(1, 9)}

NAMES = {
    LIVER: "Foie",
    TUMOR: "Tumeur",
    PORTAL_VEIN: "Veine porte",
    HEPATIC_VEIN: "Veines sus-hépatiques",
    HEPATIC_ARTERY: "Artère hépatique",
    BILE_DUCT: "Voies biliaires",
    IVC: "Veine cave inférieure",
}
ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII"]
for _s in range(1, 9):
    NAMES[COUINAUD[_s]] = f"Segment {ROMAN[_s - 1]}"

# Couleurs RGB 0-1 (proches des conventions de planification hépatique)
COLORS = {
    LIVER: (0.80, 0.55, 0.45),
    TUMOR: (0.95, 0.90, 0.20),
    PORTAL_VEIN: (0.20, 0.40, 0.90),
    HEPATIC_VEIN: (0.45, 0.75, 0.95),
    HEPATIC_ARTERY: (0.90, 0.15, 0.15),
    BILE_DUCT: (0.20, 0.75, 0.30),
    IVC: (0.30, 0.55, 0.85),
}
_SEG_COLORS = [
    (0.98, 0.60, 0.60), (0.60, 0.80, 0.98), (0.70, 0.95, 0.70), (0.98, 0.85, 0.55),
    (0.85, 0.70, 0.98), (0.55, 0.95, 0.90), (0.98, 0.70, 0.90), (0.80, 0.80, 0.55),
]
for _s in range(1, 9):
    COLORS[COUINAUD[_s]] = _SEG_COLORS[_s - 1]

VESSEL_LABELS = (PORTAL_VEIN, HEPATIC_VEIN, HEPATIC_ARTERY, BILE_DUCT)

# Ce que la section d'un réseau entraîne dans le foie restant
VESSEL_CONSEQUENCE = {
    PORTAL_VEIN: "dévascularisation portale",
    HEPATIC_ARTERY: "dévascularisation artérielle",
    HEPATIC_VEIN: "congestion veineuse (défaut de drainage)",
    BILE_DUCT: "défaut de drainage biliaire (cholestase / fistule)",
}


def parenchyma_labels():
    """Étiquettes qui font partie du volume hépatique."""
    return {LIVER, TUMOR, *COUINAUD.values()}


TAG = "HepatoPlan.Label"

_KEYWORDS = [  # (mots-clés, étiquette) — testés dans l'ordre
    (("tumor", "tumour", "tumeur", "lesion", "lésion", "metast", "mets"), TUMOR),
    (("portal", "porte"), PORTAL_VEIN),
    (("hepatic vein", "hepatic_vein", "sus-hép", "sus-hep", "suprahep"), HEPATIC_VEIN),
    (("arter", "artère"), HEPATIC_ARTERY),
    (("bile", "bili", "choled", "cholangio"), BILE_DUCT),
    (("vena cava", "vena_cava", "cave", "ivc", "vci"), IVC),
    (("liver", "foie", "hepar"), LIVER),
]
# segments « vaisseaux hépatiques » non différenciés (ex. TotalSegmentator liver_vessels)
MIXED_VESSEL_KEYWORDS = ("liver_vessel", "liver vessel", "vaisseaux", "hepatic_vessel", "hepatic vessel")


def label_from_name(name: str):
    """Devine l'étiquette HepatoPlan d'un segment à partir de son nom (FR/EN, TotalSegmentator)."""
    n = name.strip().lower()
    import re

    if any(k in n for k in MIXED_VESSEL_KEYWORDS):
        return PORTAL_VEIN  # à séparer ensuite (segmentation.split_portal_hepatic)
    m = re.search(r"segment[\s_]*([1-8]|viii|vii|vi|iv|v|iii|ii|i)\b", n)
    if m:
        tok = m.group(1)
        s = int(tok) if tok.isdigit() else ROMAN.index(tok.upper()) + 1
        return COUINAUD[s]
    for keys, lab in _KEYWORDS:
        if any(k in n for k in keys):
            return lab
    return None


# priorité d'écriture lors de la fusion (les dernières écrasent les premières)
PAINT_ORDER = [LIVER, *COUINAUD.values(), IVC, HEPATIC_VEIN, BILE_DUCT, HEPATIC_ARTERY, PORTAL_VEIN, TUMOR]
