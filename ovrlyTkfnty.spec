# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

project_root = Path(SPECPATH)

datas = [
    (str(project_root / "templates"), "templates"),
    (str(project_root / "static"), "static"),
]

# Bundle all SQLite migration scripts so datas/init.py can load them dynamically
for mig_file in sorted((project_root / "datas").glob("migrate_*.py")):
    datas.append((str(mig_file), "datas"))

binaries = []
hiddenimports = [
    "engineio.async_drivers.threading",
    "flask_socketio",
    "socketio",
    "engineio",
    "simple_websocket",
    "wsproto",
    "werkzeug.serving",
    "jinja2.ext",
    "sqlite3",
    "tkinter",
    "tkinter.scrolledtext",
    "websockets",
    "websockets_proxy",
    "httpx",
    "httpcore",
    "h11",
    "h2",
    "anyio",
    "anyio._backends._asyncio",
    "sniffio",
    "pyee",
    "pyee.asyncio",
    "pydantic",
    "pydantic_core",
    "mashumaro",
]

for pkg in ("TikTokLive", "TikTokLiveProto", "EulerApiSdk", "betterproto2", "certifi"):
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(pkg)
        datas += pkg_datas
        binaries += pkg_binaries
        hiddenimports += pkg_hidden
    except Exception:
        pass

excludes = [
    "torch",
    "torchaudio",
    "torchvision",
    "tensorflow",
    "tensorboard",
    "keras",
    "scipy",
    "numpy",
    "pandas",
    "polars",
    "matplotlib",
    "seaborn",
    "plotly",
    "cv2",
    "PyQt5",
    "PyQtWebEngine",
    "sklearn",
    "ultralytics",
    "transformers",
    "diffusers",
    "accelerate",
    "bitsandbytes",
    "safetensors",
    "huggingface_hub",
    "kivy",
    "pygame",
    "PIL",
    "IPython",
    "ipykernel",
    "jupyter",
    "jupyter_client",
    "jupyter_core",
    "selenium",
    "numba",
    "llvmlite",
    "mediapipe",
    "whisper",
    "sympy",
    "pyzmq",
    "firebase_admin",
    "google.cloud",
    "grpc",
    "fastapi",
    "starlette",
    "eventlet",
    "gevent",
    "tornado",
    "trio",
]

a = Analysis(
    [str(project_root / "main.py")],
    pathex=[str(project_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ovrlyTkfnty",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
