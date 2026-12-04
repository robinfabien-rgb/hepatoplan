"""Serveur local de l'application HepatoPlan (FastAPI). N'écoute que sur 127.0.0.1."""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import traceback
import uuid

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .case import Case, PatientInfo

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
app = FastAPI(title="HepatoPlan")
STATE: dict = {"case": None}
JOBS: dict[str, dict] = {}
REPORTS: dict[str, str] = {}
WORK = tempfile.mkdtemp(prefix="hepatoplan_app_")


def current() -> Case:
    c = STATE["case"]
    if c is None:
        raise HTTPException(404, "Aucun cas ouvert.")
    return c


def start_job(kind, fn):
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "kind": kind, "status": "running", "progress": 0.0, "log": [], "result": None, "error": None}
    JOBS[jid] = job

    def log(msg):
        job["log"].append(str(msg))

    def run():
        try:
            job["result"] = fn(job, log)
            job["status"] = "done"
            job["progress"] = 1.0
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            job["status"] = "error"
            job["error"] = str(e)

    threading.Thread(target=run, daemon=True).start()
    return job


# ------------------------------------------------------------------------------ pages
@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC), name="static")


# ------------------------------------------------------------------------------ cas
@app.post("/api/case/demo")
def open_demo():
    STATE["case"] = Case.demo()
    return STATE["case"].info()


@app.get("/api/case")
def case_info():
    if STATE["case"] is None:
        return Response(status_code=204)
    return STATE["case"].info()


@app.post("/api/case/upload")
async def upload_case(ct: list[UploadFile] = File(...), labels: UploadFile | None = File(None),
                      name: str = Form("Cas importé")):
    d = tempfile.mkdtemp(dir=WORK)
    ct_dir = os.path.join(d, "ct")
    os.makedirs(ct_dir)
    ct_paths = []
    for i, f in enumerate(ct):
        base = os.path.basename(f.filename or f"f{i}") or f"f{i}"
        p = os.path.join(ct_dir, f"{i:05d}_{base}" if len(ct) > 1 else base)
        with open(p, "wb") as out:
            shutil.copyfileobj(f.file, out)
        ct_paths.append(p)
    lab_path = None
    if labels is not None and labels.filename:
        lab_path = os.path.join(d, os.path.basename(labels.filename))
        with open(lab_path, "wb") as out:
            shutil.copyfileobj(labels.file, out)
    if lab_path is None:
        # pas de segmentation : on garde le scanner et on propose la segmentation automatique
        STATE["pending_ct"] = ct_paths
        STATE["pending_name"] = name
        return {"needs_segmentation": True}
    try:
        STATE["case"] = Case.from_files(ct_paths, lab_path, name)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Lecture impossible : {e}") from e
    return STATE["case"].info()


@app.get("/api/segmentation/available")
def seg_available():
    from HepatoPlanLib.segmentation import totalsegmentator_available

    return {"available": totalsegmentator_available()}


@app.post("/api/segmentation/start")
def seg_start(fast: bool = Form(True)):
    paths = STATE.get("pending_ct")
    if not paths:
        raise HTTPException(400, "Importer d'abord un scanner.")
    from HepatoPlanLib.segmentation import segment_ct, totalsegmentator_available

    from .case import read_image

    if not totalsegmentator_available():
        raise HTTPException(400, "TotalSegmentator n'est pas installé (pip install TotalSegmentator).")

    def run(job, log):
        import SimpleITK as sitk

        work = tempfile.mkdtemp(dir=WORK)
        ct_img = read_image(paths)
        ct_path = os.path.join(work, "ct.nii.gz")
        sitk.WriteImage(ct_img, ct_path)
        out = os.path.join(work, "labels.nii.gz")
        steps = {"1/3": 0.1, "2/3": 0.45, "3/3": 0.75}

        def log2(msg):
            log(msg)
            for k, v in steps.items():
                if str(msg).startswith(k):
                    job["progress"] = v
        segment_ct(ct_path, out, fast=fast, work_dir=work, log=log2)
        STATE["case"] = Case.from_files([ct_path], out, STATE.get("pending_name", "Cas"))
        return STATE["case"].info()

    return start_job("segmentation", run)


@app.get("/api/jobs/{jid}")
def job_status(jid: str):
    if jid not in JOBS:
        raise HTTPException(404)
    j = JOBS[jid]
    return {k: j[k] for k in ("id", "kind", "status", "progress", "log", "result", "error")}


# ------------------------------------------------------------------------------ données d'affichage
@app.get("/api/mesh/{key}")
def mesh(key: str):
    data = current().mesh(key)
    if data is None:
        return Response(status_code=204)
    return Response(data, media_type="application/octet-stream")


@app.get("/api/slice/{axis}/{index}")
def slice_png(axis: str, index: int, kind: str = "ct", wl: float = 60, ww: float = 400):
    if axis not in ("axial", "coronal", "sagittal") or kind not in ("ct", "labels", "overlay"):
        raise HTTPException(400)
    return Response(current().slice_png(axis, index, kind, wl, ww), media_type="image/png",
                    headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------------------ analyse
class PatientModel(BaseModel):
    quality: str = "normal"
    weight: float | None = None
    height: float | None = None


class AnalyzeModel(BaseModel):
    point: list[float]
    normal: list[float]
    patient: PatientModel = PatientModel()
    margin: float = 10.0
    flip: bool = False


def _patient(p: PatientModel):
    return PatientInfo(p.quality, p.weight or None, p.height or None)


@app.post("/api/analyze")
def analyze(req: AnalyzeModel):
    return current().analyze(req.point, req.normal, _patient(req.patient), req.margin, req.flip)


class OptimizeModel(BaseModel):
    patient: PatientModel = PatientModel()
    margin: float = 10.0


@app.post("/api/optimize")
def optimize(req: OptimizeModel):
    case = current()

    def run(job, log):
        def prog(i, n):
            job["progress"] = 0.15 + 0.85 * i / max(n, 1)
            log(f"Analyse détaillée du candidat {i + 1}/{n}")
        log("Exploration de 2000 orientations…")
        return case.optimize(_patient(req.patient), req.margin, prog)

    return start_job("optimize", run)


class ReportModel(BaseModel):
    html: str


@app.post("/api/report")
def save_report(req: ReportModel):
    """Enregistre le rapport HTML et l'ouvre dans le navigateur par défaut (fiable aussi en fenêtre native)."""
    import webbrowser

    path = os.path.join(WORK, f"rapport_{uuid.uuid4().hex[:6]}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(req.html)
    name = os.path.basename(path)
    REPORTS[name] = path
    url = f"/api/report/{name}"
    return {"url": url, "opened": webbrowser.open(STATE.get("base_url", "") + url) if STATE.get("base_url") else False}


@app.get("/api/report/{name}", response_class=HTMLResponse)
def get_report(name: str):
    if name not in REPORTS:
        raise HTTPException(404)
    return FileResponse(REPORTS[name], media_type="text/html")


@app.get("/api/report.md", response_class=PlainTextResponse)
def report_md():
    return current().report_markdown()


@app.get("/api/labels.nii.gz")
def labels_file():
    p = os.path.join(WORK, "segmentation.nii.gz")
    current().save_labels(p)
    return FileResponse(p, filename="segmentation_hepatoplan.nii.gz")
