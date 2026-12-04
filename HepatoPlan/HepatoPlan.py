"""HepatoPlan — module 3D Slicer de planification d'hépatectomie (outil de recherche).

Flux de travail :
  1. Données : scanner (temps portal), IRM T2 / bili-IRM optionnelle, segmentation.
  2. Segmentation automatique (TotalSegmentator) ou import d'une segmentation existante.
  3. Voies biliaires depuis la bili-IRM (recalage IRM -> scanner + filtre de tubularité).
  4. Plan de coupe : placé à la main (markup plan) ou proposé par l'optimiseur.
  5. Analyse : volumétrie, FLR, marges, sections vasculo-biliaires, territoires à risque.
"""
import logging
import os
import tempfile

import numpy as np
import qt
import slicer
import vtk
from slicer.ScriptedLoadableModule import (ScriptedLoadableModule, ScriptedLoadableModuleLogic,
                                           ScriptedLoadableModuleTest, ScriptedLoadableModuleWidget)
from slicer.util import VTKObservationMixin

from HepatoPlanLib import labels as L
from HepatoPlanLib.analysis import QUALITY_LABELS, Anatomy, PatientInfo, analyze_resection
from HepatoPlanLib.geometry import LabelVolume, Plane
from HepatoPlanLib.report import DISCLAIMER, to_json, to_markdown

RESULT_SEGMENTS = {  # nom -> (couleur, opacité 3D)
    "Foie restant": ((0.25, 0.80, 0.35), 0.35),
    "Zone réséquée": ((0.90, 0.25, 0.25), 0.25),
    "Territoire dévascularisé": ((1.00, 0.55, 0.00), 0.70),
    "Territoire congestif": ((0.60, 0.30, 0.90), 0.70),
}


class HepatoPlan(ScriptedLoadableModule):
    def __init__(self, parent):
        ScriptedLoadableModule.__init__(self, parent)
        parent.title = "HepatoPlan"
        parent.categories = ["Chirurgie"]
        parent.dependencies = []
        parent.contributors = ["Projet de recherche HepatoPlan"]
        parent.helpText = (
            "Planification 3D d'hépatectomie : segmentation du foie, des vaisseaux et des voies biliaires, "
            "plan de coupe virtuel, volumétrie du foie restant, marges et territoires à risque.<br><b>"
            + DISCLAIMER + "</b>")
        parent.acknowledgementText = ("Utilise TotalSegmentator (Wasserthal et al., Radiology: AI 2023), "
                                      "SimpleITK, scikit-image.")


# =============================================================================================== Widget
class HepatoPlanWidget(ScriptedLoadableModuleWidget, VTKObservationMixin):
    def __init__(self, parent=None):
        ScriptedLoadableModuleWidget.__init__(self, parent)
        VTKObservationMixin.__init__(self)
        self.logic = None
        self._planeObserved = None
        self._timer = qt.QTimer()
        self._timer.setSingleShot(True)
        self._timer.setInterval(600)
        self._timer.connect("timeout()", self.onAnalyze)
        self.lastResult = None

    # ------------------------------------------------------------------ interface
    def setup(self):
        ScriptedLoadableModuleWidget.setup(self)
        self.logic = HepatoPlanLogic()
        import ctk

        def selector(cls, none=False, tip=""):
            s = slicer.qMRMLNodeComboBox()
            s.nodeTypes = [cls]
            s.noneEnabled = none
            s.addEnabled = cls != "vtkMRMLScalarVolumeNode"
            s.removeEnabled = False
            s.renameEnabled = True
            s.setMRMLScene(slicer.mrmlScene)
            s.setToolTip(tip)
            return s

        # ---- 1. Données
        box = ctk.ctkCollapsibleButton(); box.text = "1. Données"; self.layout.addWidget(box)
        f = qt.QFormLayout(box)
        self.ctSel = selector("vtkMRMLScalarVolumeNode", tip="Scanner injecté (temps portal de préférence)")
        self.mrSel = selector("vtkMRMLScalarVolumeNode", none=True, tip="Bili-IRM / IRM T2 (optionnel)")
        self.segSel = selector("vtkMRMLSegmentationNode", none=True, tip="Segmentation (foie, tumeur, vaisseaux…)")
        f.addRow("Scanner :", self.ctSel)
        f.addRow("IRM (optionnel) :", self.mrSel)
        f.addRow("Segmentation :", self.segSel)
        self.fastCheck = qt.QCheckBox("mode rapide (moins précis, conseillé sans GPU)")
        f.addRow("", self.fastCheck)
        b = qt.QPushButton("Segmenter le scanner (TotalSegmentator)"); b.connect("clicked()", self.onSegmentCT)
        f.addRow(b)
        b = qt.QPushButton("Voies biliaires depuis l'IRM"); b.connect("clicked()", self.onBile)
        f.addRow(b)
        b = qt.QPushButton("Charger le fantôme de démonstration"); b.connect("clicked()", self.onPhantom)
        f.addRow(b)

        # ---- 2. Patient
        box = ctk.ctkCollapsibleButton(); box.text = "2. Patient"; self.layout.addWidget(box)
        f = qt.QFormLayout(box)
        self.qualityCombo = qt.QComboBox()
        for k, v in QUALITY_LABELS.items():
            self.qualityCombo.addItem(v, k)
        f.addRow("Parenchyme :", self.qualityCombo)
        self.weightSpin = qt.QDoubleSpinBox(); self.weightSpin.setRange(0, 250); self.weightSpin.setSuffix(" kg")
        self.heightSpin = qt.QDoubleSpinBox(); self.heightSpin.setRange(0, 230); self.heightSpin.setSuffix(" cm")
        self.weightSpin.setSpecialValueText("—"); self.heightSpin.setSpecialValueText("—")
        f.addRow("Poids :", self.weightSpin)
        f.addRow("Taille :", self.heightSpin)
        self.marginSpin = qt.QDoubleSpinBox(); self.marginSpin.setRange(0, 30); self.marginSpin.setValue(10)
        self.marginSpin.setSuffix(" mm")
        f.addRow("Marge cible :", self.marginSpin)

        # ---- 3. Plan de coupe
        box = ctk.ctkCollapsibleButton(); box.text = "3. Plan de coupe"; self.layout.addWidget(box)
        f = qt.QFormLayout(box)
        self.planeSel = selector("vtkMRMLMarkupsPlaneNode", none=True, tip="Plan de résection")
        f.addRow("Plan :", self.planeSel)
        row = qt.QHBoxLayout()
        b = qt.QPushButton("Placer un plan"); b.connect("clicked()", self.onPlacePlane); row.addWidget(b)
        b = qt.QPushButton("Proposer un plan (optimisation)"); b.connect("clicked()", self.onOptimize); row.addWidget(b)
        f.addRow(row)
        self.flipCheck = qt.QCheckBox("Inverser le côté réséqué")
        self.autoCheck = qt.QCheckBox("Recalculer quand le plan bouge"); self.autoCheck.checked = True
        f.addRow(self.flipCheck); f.addRow(self.autoCheck)
        self.planeSel.connect("currentNodeChanged(vtkMRMLNode*)", self.onPlaneChanged)
        self.flipCheck.connect("toggled(bool)", lambda _: self.onAnalyze())
        self.analyzeButton = qt.QPushButton("Analyser la résection")
        self.analyzeButton.setStyleSheet("font-weight: bold; padding: 6px")
        self.analyzeButton.connect("clicked()", self.onAnalyze)
        f.addRow(self.analyzeButton)

        # ---- 4. Résultats
        box = ctk.ctkCollapsibleButton(); box.text = "4. Résultats"; self.layout.addWidget(box)
        v = qt.QVBoxLayout(box)
        self.resultView = qt.QTextBrowser(); self.resultView.setMinimumHeight(380)
        v.addWidget(self.resultView)
        b = qt.QPushButton("Exporter le rapport (Markdown + JSON)"); b.connect("clicked()", self.onExport)
        v.addWidget(b)
        self.layout.addStretch(1)
        self.addObserver(slicer.mrmlScene, slicer.mrmlScene.EndCloseEvent, lambda *a: self.logic.invalidate())

    def cleanup(self):
        self.removeObservers()

    # ------------------------------------------------------------------ helpers
    def patient(self):
        return PatientInfo(self.qualityCombo.currentData, self.weightSpin.value or None, self.heightSpin.value or None)

    def requireInputs(self, need_seg=True):
        ct, seg = self.ctSel.currentNode(), self.segSel.currentNode()
        if ct is None:
            raise ValueError("Choisir un scanner.")
        if need_seg and seg is None:
            raise ValueError("Choisir (ou créer) une segmentation.")
        return ct, seg

    # ------------------------------------------------------------------ actions
    def onPhantom(self):
        with slicer.util.tryWithErrorDisplay("Échec du chargement du fantôme", waitCursor=True):
            ct, seg = self.logic.loadPhantom()
            self.ctSel.setCurrentNode(ct); self.segSel.setCurrentNode(seg)
            plane = self.logic.createPlane(seg, ct, point=(-110, -85, 75), normal=(1, 0, 0))
            self.planeSel.setCurrentNode(plane)
            self.onAnalyze()

    def onSegmentCT(self):
        with slicer.util.tryWithErrorDisplay("Échec de la segmentation", waitCursor=True):
            ct, _ = self.requireInputs(need_seg=False)
            seg = self.logic.segmentCT(ct, fast=self.fastCheck.checked, log=self.log)
            self.segSel.setCurrentNode(seg)

    def onBile(self):
        with slicer.util.tryWithErrorDisplay("Échec de l'extraction biliaire", waitCursor=True):
            ct, seg = self.requireInputs()
            mr = self.mrSel.currentNode()
            if mr is None:
                raise ValueError("Choisir une IRM (bili-IRM / T2).")
            n = self.logic.addBileDucts(ct, mr, seg, log=self.log)
            self.log(f"Voies biliaires : {n} voxels ajoutés. Vérifier et corriger dans Segment Editor.")

    def onPlacePlane(self):
        ct, seg = self.requireInputs()
        plane = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLMarkupsPlaneNode", "Plan de résection")
        plane.SetPlaneType(plane.PlaneType3Points)
        self.planeSel.setCurrentNode(plane)
        slicer.modules.markups.logic().SetActiveList(plane)
        slicer.modules.markups.logic().StartPlaceMode(0)
        self.log("Cliquer 3 points sur le futur plan de transection (vues 2D ou 3D).")

    def onOptimize(self):
        with slicer.util.tryWithErrorDisplay("Échec de l'optimisation", waitCursor=True):
            ct, seg = self.requireInputs()
            dlg = slicer.util.createProgressDialog(labelText="Recherche du plan…", maximum=100)
            try:
                def prog(i, n):
                    dlg.setValue(int(100 * (i + 1) / (n + 1))); slicer.app.processEvents()
                cands = self.logic.optimize(ct, seg, self.patient(), self.marginSpin.value, progress=prog)
            finally:
                dlg.close()
            best = cands[0]
            plane = self.logic.createPlane(seg, ct, best.plane.point, best.plane.normal, name="Plan proposé")
            self.flipCheck.checked = False
            self.planeSel.setCurrentNode(plane)
            lines = ["<b>Candidats</b> (score = FLR fonctionnel − pénalités) :<br>"]
            for i, c in enumerate(cands, 1):
                r = c.result
                lines.append(f"{i}. FLR {r.flr_pct} % · fonctionnel {r.flr_functional_pct} % · "
                             f"marge {r.min_margin_mm} mm · score {r.score}<br>")
            self._candidatesHtml = "".join(lines)
            self.onAnalyze()

    def onPlaneChanged(self, node):
        if self._planeObserved is not None:
            self.removeObserver(self._planeObserved, slicer.vtkMRMLMarkupsNode.PointModifiedEvent, self.onPlaneMoved)
            self.removeObserver(self._planeObserved, slicer.vtkMRMLMarkupsNode.PointPositionDefinedEvent, self.onPlaneMoved)
        self._planeObserved = node
        # un seul plan visible à la fois : celui qui est analysé
        for other in slicer.util.getNodesByClass("vtkMRMLMarkupsPlaneNode"):
            d = other.GetDisplayNode()
            if d:
                d.SetVisibility(other is node)
        if node is not None:
            self.addObserver(node, slicer.vtkMRMLMarkupsNode.PointModifiedEvent, self.onPlaneMoved)
            self.addObserver(node, slicer.vtkMRMLMarkupsNode.PointPositionDefinedEvent, self.onPlaneMoved)

    def onPlaneMoved(self, *args):
        if self.autoCheck.checked:
            self._timer.start()

    def onAnalyze(self):
        plane = self.planeSel.currentNode()
        if plane is None or not self.logic.planeIsDefined(plane):
            return
        with slicer.util.tryWithErrorDisplay("Échec de l'analyse", waitCursor=True):
            ct, seg = self.requireInputs()
            res = self.logic.analyze(ct, seg, plane, self.patient(), self.marginSpin.value, flip=self.flipCheck.checked)
            self.lastResult = res
            html = self._mdToHtml(to_markdown(res, self.patient()))
            self.resultView.setHtml(getattr(self, "_candidatesHtml", "") + html)
            self._candidatesHtml = ""

    def onExport(self):
        if self.lastResult is None:
            slicer.util.warningDisplay("Lancer d'abord une analyse.")
            return
        path = qt.QFileDialog.getSaveFileName(None, "Exporter le rapport", "planification.md", "Markdown (*.md)")
        if path:
            open(path, "w", encoding="utf-8").write(to_markdown(self.lastResult, self.patient()))
            open(os.path.splitext(path)[0] + ".json", "w", encoding="utf-8").write(to_json(self.lastResult))
            self.log(f"Rapport exporté : {path}")

    def log(self, msg):
        logging.info(msg)
        slicer.util.showStatusMessage(msg, 4000)
        slicer.app.processEvents()

    @staticmethod
    def _mdToHtml(md):
        doc = qt.QTextDocument()
        if hasattr(doc, "setMarkdown"):
            doc.setMarkdown(md)
            return doc.toHtml()
        return "<pre>" + md + "</pre>"


# =============================================================================================== Logic
class HepatoPlanLogic(ScriptedLoadableModuleLogic):
    """Lien entre la scène Slicer et HepatoPlanLib (calcul pur numpy, testable hors Slicer)."""

    def __init__(self):
        ScriptedLoadableModuleLogic.__init__(self)
        self._cacheKey = None
        self._anatomy = None
        self._labelVolume = None

    def invalidate(self):
        self._cacheKey = None
        self._anatomy = None

    # ------------------------------------------------------------------ conversions
    @staticmethod
    def ijkToRas(volumeNode):
        m = vtk.vtkMatrix4x4()
        volumeNode.GetIJKToRASMatrix(m)
        return slicer.util.arrayFromVTKMatrix(m)

    def labelVolumeFromSegmentation(self, segNode, refVolume) -> LabelVolume:
        """Segmentation Slicer -> carte d'étiquettes HepatoPlan dans la grille du scanner."""
        seg = segNode.GetSegmentation()
        shape = slicer.util.arrayFromVolume(refVolume).shape
        out = np.zeros(shape, np.uint8)
        per_label = {}
        for i in range(seg.GetNumberOfSegments()):
            sid = seg.GetNthSegmentID(i)
            s = seg.GetSegment(sid)
            tag = vtk.mutable("")
            lab = int(str(tag)) if s.GetTag(L.TAG, tag) and str(tag) else L.label_from_name(s.GetName())
            if lab is None:
                continue
            per_label.setdefault(lab, []).append(sid)
        for lab in L.PAINT_ORDER:
            for sid in per_label.get(lab, []):
                a = slicer.util.arrayFromSegmentBinaryLabelmap(segNode, sid, refVolume)
                out[a > 0] = lab
        if not np.isin(out, list(L.parenchyma_labels())).any():
            raise ValueError("Aucun segment « Foie » (ou segments de Couinaud) reconnu dans la segmentation.")
        return LabelVolume(out, self.ijkToRas(refVolume))

    def _segmentationModifiedTime(self, segNode):
        seg = segNode.GetSegmentation()
        t = segNode.GetMTime()
        for i in range(seg.GetNumberOfSegments()):
            t = max(t, seg.GetNthSegment(i).GetMTime())
        return t

    def anatomy(self, ct, segNode):
        key = (ct.GetID(), segNode.GetID(), self._segmentationModifiedTime(segNode))
        if key != self._cacheKey:
            self._labelVolume = self.labelVolumeFromSegmentation(segNode, ct)
            self._anatomy = Anatomy(self._labelVolume)
            self._cacheKey = key
        return self._anatomy

    def setLabelSegments(self, segNode, refVolume, labelArray, labelsToWrite=None):
        """Écrit une carte d'étiquettes HepatoPlan dans des segments nommés et colorés."""
        seg = segNode.GetSegmentation()
        present = [int(v) for v in np.unique(labelArray) if v]
        for lab in present:
            if labelsToWrite and lab not in labelsToWrite:
                continue
            name = L.NAMES.get(lab, f"Label {lab}")
            sid = seg.GetSegmentIdBySegmentName(name) or seg.AddEmptySegment(name, name, L.COLORS.get(lab, (1, 1, 1)))
            seg.GetSegment(sid).SetTag(L.TAG, str(lab))
            slicer.util.updateSegmentBinaryLabelmapFromArray((labelArray == lab).astype(np.uint8), segNode, sid, refVolume)
        segNode.CreateClosedSurfaceRepresentation()
        disp = segNode.GetDisplayNode()
        if disp:
            for lab in L.parenchyma_labels() - {L.TUMOR}:
                sid = seg.GetSegmentIdBySegmentName(L.NAMES[lab])
                if sid:
                    disp.SetSegmentOpacity3D(sid, 0.25)
        self.invalidate()

    # ------------------------------------------------------------------ plan
    @staticmethod
    def planeIsDefined(planeNode):
        return planeNode.GetIsPlaneValid() if hasattr(planeNode, "GetIsPlaneValid") else \
            planeNode.GetNumberOfDefinedControlPoints() >= 3

    def createPlane(self, segNode, ct, point, normal, name="Plan de résection"):
        plane = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLMarkupsPlaneNode", name)
        plane.SetOriginWorld(list(map(float, point)))
        plane.SetNormalWorld(list(map(float, normal)))
        plane.SetSize(180, 180)
        d = plane.GetDisplayNode()
        if d:
            d.SetOpacity(0.4)
            d.SetSelectedColor(0.95, 0.95, 0.2)
        return plane

    @staticmethod
    def planeFromNode(planeNode):
        o, n = [0.0] * 3, [0.0] * 3
        planeNode.GetOriginWorld(o)
        planeNode.GetNormalWorld(n)
        return Plane(o, n)

    # ------------------------------------------------------------------ calculs
    def analyze(self, ct, segNode, planeNode, patient, margin_mm=10.0, flip=False, showResult=True):
        anat = self.anatomy(ct, segNode)
        plane = anat.default_resected_side(self.planeFromNode(planeNode))
        if flip:
            plane = plane.flipped()
        res = analyze_resection(anat, plane, patient, margin_mm)
        if showResult:
            self.showResultSegments(ct, anat, res)
        return res

    def optimize(self, ct, segNode, patient, margin_mm=10.0, progress=None):
        from HepatoPlanLib.optimize import optimize_plane

        return optimize_plane(self.anatomy(ct, segNode), patient, margin_mm, progress=progress)

    def showResultSegments(self, ct, anat, res):
        node = slicer.mrmlScene.GetFirstNodeByName("HepatoPlan - résultat")
        if node is None:
            node = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "HepatoPlan - résultat")
            node.CreateDefaultDisplayNodes()
            node.SetReferenceImageGeometryParameterFromVolumeNode(ct)
        seg = node.GetSegmentation()
        devasc = np.zeros(anat.full_shape, bool)
        congest = np.zeros(anat.full_shape, bool)
        for k, m in res.masks.items():
            if k.startswith("at_risk_"):
                target = congest if int(k.split("_")[-1]) == L.HEPATIC_VEIN else devasc
                target |= anat.uncrop(m)
        arrays = {
            "Foie restant": anat.uncrop(res.masks["remnant"]) & ~devasc & ~congest,
            "Zone réséquée": anat.uncrop(res.masks["resected"]),
            "Territoire dévascularisé": devasc,
            "Territoire congestif": congest & ~devasc,
        }
        for name, arr in arrays.items():
            color, opacity = RESULT_SEGMENTS[name]
            sid = seg.GetSegmentIdBySegmentName(name) or seg.AddEmptySegment(name, name, color)
            slicer.util.updateSegmentBinaryLabelmapFromArray(arr.astype(np.uint8), node, sid, ct)
            node.GetDisplayNode().SetSegmentOpacity3D(sid, opacity)
        node.CreateClosedSurfaceRepresentation()

    # ------------------------------------------------------------------ segmentation
    def segmentCT(self, ct, fast=False, log=print):
        from HepatoPlanLib import segmentation as S

        if not S.totalsegmentator_available():
            if not slicer.util.confirmOkCancelDisplay(
                    "TotalSegmentator n'est pas installé dans le Python de Slicer. L'installer maintenant "
                    "(PyTorch inclus, plusieurs Go) ?"):
                raise RuntimeError("TotalSegmentator requis.")
            slicer.util.pip_install("TotalSegmentator")
        work = tempfile.mkdtemp(prefix="hepatoplan_")
        ct_path = os.path.join(work, "ct.nii.gz")
        out_path = os.path.join(work, "labels.nii.gz")
        slicer.util.saveNode(ct, ct_path)
        S.segment_ct(ct_path, out_path, fast=fast, work_dir=work, log=log)
        return self.importLabelFile(out_path, ct, name=ct.GetName() + " - segmentation")

    def importLabelFile(self, path, ct, name="Segmentation HepatoPlan"):
        lm = slicer.util.loadLabelVolume(path)
        arr = slicer.util.arrayFromVolume(lm).astype(np.uint8)
        if arr.shape != slicer.util.arrayFromVolume(ct).shape:
            raise ValueError("La segmentation n'a pas la même grille que le scanner.")
        slicer.mrmlScene.RemoveNode(lm)
        segNode = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", name)
        segNode.CreateDefaultDisplayNodes()
        segNode.SetReferenceImageGeometryParameterFromVolumeNode(ct)
        self.setLabelSegments(segNode, ct, arr)
        return segNode

    def addBileDucts(self, ct, mr, segNode, log=print):
        import sitkUtils

        from HepatoPlanLib.segmentation import enhance_bile_ducts, register_mr_to_ct

        lv = self.labelVolumeFromSegmentation(segNode, ct)
        liver = np.isin(lv.array, list(L.parenchyma_labels()))
        ct_img = sitkUtils.PullVolumeFromSlicer(ct)
        mr_img = sitkUtils.PullVolumeFromSlicer(mr)
        mr_reg, _ = register_mr_to_ct(ct_img, mr_img, liver, log=log)
        import SimpleITK as sitk

        regNode = sitkUtils.PushVolumeToSlicer(mr_reg, name=mr.GetName() + " (recalée)")
        bile, _ = enhance_bile_ducts(sitk.GetArrayFromImage(mr_reg), liver, lv.spacing_kji)
        bile &= lv.array != L.TUMOR
        arr = np.zeros_like(lv.array)
        arr[bile] = L.BILE_DUCT
        self.setLabelSegments(segNode, ct, arr, labelsToWrite={L.BILE_DUCT})
        slicer.util.setSliceViewerLayers(background=ct, foreground=regNode, foregroundOpacity=0.5)
        return int(bile.sum())

    def loadPhantom(self):
        """Fantôme synthétique (scanner simulé + segmentation) pour découvrir le module."""
        from HepatoPlanLib.phantom import make_phantom

        v = make_phantom()
        # repère du fantôme (x, y, z) -> RAS : on retourne x et y pour un affichage conventionnel
        v.ijk_to_world = np.diag([-1.0, -1.0, 1.0, 1.0]) @ v.ijk_to_world
        hu = {0: -100, L.TUMOR: 40, L.PORTAL_VEIN: 180, L.HEPATIC_VEIN: 170, L.IVC: 160, L.BILE_DUCT: 10}
        ct_arr = np.full(v.array.shape, 110, np.int16)
        for lab, val in hu.items():
            ct_arr[v.array == lab] = val
        ct_arr += np.random.default_rng(0).normal(0, 12, ct_arr.shape).astype(np.int16)
        ct = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLScalarVolumeNode", "Fantôme - scanner")
        slicer.util.updateVolumeFromArray(ct, ct_arr)
        m = vtk.vtkMatrix4x4()
        for r in range(4):
            for c in range(4):
                m.SetElement(r, c, v.ijk_to_world[r, c])
        ct.SetIJKToRASMatrix(m)
        ct.CreateDefaultDisplayNodes()
        ct.GetDisplayNode().SetWindowLevel(400, 60)
        segNode = slicer.mrmlScene.AddNewNodeByClass("vtkMRMLSegmentationNode", "Fantôme - segmentation")
        segNode.CreateDefaultDisplayNodes()
        segNode.SetReferenceImageGeometryParameterFromVolumeNode(ct)
        self.setLabelSegments(segNode, ct, v.array)
        slicer.util.setSliceViewerLayers(background=ct, fit=True)
        return ct, segNode


# =============================================================================================== Test
class HepatoPlanTest(ScriptedLoadableModuleTest):
    def setUp(self):
        slicer.mrmlScene.Clear()

    def runTest(self):
        self.setUp()
        self.test_phantom_right_hepatectomy()

    def test_phantom_right_hepatectomy(self):
        self.delayDisplay("Fantôme : hépatectomie droite")
        logic = HepatoPlanLogic()
        ct, seg = logic.loadPhantom()
        plane = logic.createPlane(seg, ct, point=(-110, -85, 75), normal=(1, 0, 0))
        res = logic.analyze(ct, seg, plane, PatientInfo())
        self.assertGreater(res.flr_pct, 25)
        self.assertLess(res.flr_pct, 50)
        self.assertGreater(res.min_margin_mm, 10)
        self.assertIn("Segment VII", res.segments)
        self.delayDisplay("Test réussi")
