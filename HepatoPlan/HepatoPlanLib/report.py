"""Rapport de planification (texte / Markdown / JSON)."""
from __future__ import annotations

import json

from .analysis import QUALITY_LABELS, PatientInfo, ResectionResult

DISCLAIMER = ("Outil de recherche — non certifié dispositif médical. "
              "Les résultats ne doivent pas guider seuls une décision chirurgicale.")


def to_markdown(res: ResectionResult, patient: PatientInfo | None = None, title: str = "Planification d'hépatectomie") -> str:
    p = patient or PatientInfo()
    out = [f"# {title}", "", f"> {DISCLAIMER}", ""]
    out += ["## Volumétrie", "",
            "| Mesure | Valeur |", "|---|---|",
            f"| Foie total | {res.total_liver_ml:.0f} mL |",
            f"| Tumeur(s) | {res.tumor_ml:.1f} mL |",
            f"| Volume réséqué | {res.resected_ml:.0f} mL |",
            f"| Foie restant (FLR) | {res.remnant_ml:.0f} mL — **{res.flr_pct:.1f} %** |",
            f"| FLR fonctionnel (hors territoires à risque) | {res.flr_functional_ml:.0f} mL — **{res.flr_functional_pct:.1f} %** |"]
    if res.sflr_pct is not None:
        out.append(f"| FLR standardisé (Vauthey, SC {p.bsa:.2f} m²) | {res.sflr_pct:.1f} % |")
    out.append(f"| Seuil retenu ({QUALITY_LABELS.get(p.liver_quality, p.liver_quality)}) | {res.flr_threshold_pct:.0f} % |")
    out.append("")
    if res.tumors:
        out += ["## Marges tumorales", "", "| Tumeur | Volume | Marge | Dans le foie restant |", "|---|---|---|---|"]
        for t in res.tumors:
            m = f"{t.margin_mm:.1f} mm" if t.margin_mm >= 0 else "**traversée**"
            out.append(f"| {t.index} | {t.volume_ml:.1f} mL | {m} | {t.in_remnant_pct:.0f} % |")
        out.append("")
    if res.vessels:
        out += ["## Réseaux vasculaires et biliaires", "",
                "| Réseau | Sections | ≥ 5 mm | Diamètres (mm) | Territoire du FLR à risque |", "|---|---|---|---|---|"]
        for v in res.vessels.values():
            diam = ", ".join(f"{d:.1f}" for d in v.section_diameters_mm[:6]) + (" …" if len(v.section_diameters_mm) > 6 else "")
            out.append(f"| {v.name} | {v.n_sections} | {v.n_major_sections} | {diam or '—'} | "
                       f"{v.at_risk_ml:.0f} mL ({v.at_risk_pct_of_flr:.1f} %) |")
        out.append("")
    if res.segments:
        out += ["## Segments de Couinaud", "", "| Segment | Volume | Réséqué |", "|---|---|---|"]
        for name, s in res.segments.items():
            out.append(f"| {name} | {s['volume_ml']:.0f} mL | {s['resected_pct']:.0f} % |")
        out.append("")
    out += ["## Alertes", ""]
    out += [f"- **{lvl}** — {msg}" for lvl, msg in res.alerts] or ["- Aucune alerte."]
    out.append("")
    return "\n".join(out)


def to_json(res: ResectionResult) -> str:
    return json.dumps(res.to_dict(), ensure_ascii=False, indent=2, default=float)
