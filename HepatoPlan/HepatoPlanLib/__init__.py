"""HepatoPlan — planification 3D d'hépatectomie (outil de recherche)."""
from .geometry import LabelVolume, Plane
from .analysis import Anatomy, PatientInfo, analyze_resection
from .optimize import optimize_plane

__version__ = "0.1.0"
