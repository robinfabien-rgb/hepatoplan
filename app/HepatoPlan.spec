# PyInstaller : pyinstaller HepatoPlan.spec  ->  dist/HepatoPlan(.exe | .app)
import os, sys
from PyInstaller.utils.hooks import collect_submodules

root = os.path.abspath(os.path.join(SPECPATH, ".."))
datas = [
    (os.path.join(SPECPATH, "hepatoplan_app", "static"), os.path.join("hepatoplan_app", "static")),
    (os.path.join(root, "HepatoPlan", "HepatoPlanLib"), os.path.join("HepatoPlan", "HepatoPlanLib")),
]
hidden = collect_submodules("uvicorn") + collect_submodules("HepatoPlanLib") + ["skimage.measure", "skimage.segmentation", "skimage.filters"]

a = Analysis([os.path.join(SPECPATH, "run_hepatoplan.py")], pathex=[SPECPATH, os.path.join(root, "HepatoPlan")],
             datas=datas, hiddenimports=hidden, excludes=["torch", "matplotlib", "tkinter", "IPython", "pandas", "pyarrow", "sklearn", "aiohttp", "lxml", "cryptography", "totalsegmentator", "nnunetv2"])
pyz = PYZ(a.pure)
icon = os.path.join(SPECPATH, "icons", "HepatoPlan.ico" if sys.platform == "win32" else "HepatoPlan.icns")
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="HepatoPlan", console=False,
          icon=icon if os.path.exists(icon) else None)
coll = COLLECT(exe, a.binaries, a.datas, name="HepatoPlan")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="HepatoPlan.app", icon=icon if os.path.exists(icon) else None,
                 bundle_identifier="org.hepatoplan.app",
                 info_plist={"NSHighResolutionCapable": True, "CFBundleDisplayName": "HepatoPlan"})
