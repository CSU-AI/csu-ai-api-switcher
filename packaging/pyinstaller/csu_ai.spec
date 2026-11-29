# PyInstaller spec for the frozen csu-ai sidecar (--onedir, console).
# Build with packaging/pyinstaller/build_sidecar.py, not by hand.
#
# CSU_AI_BUILD_DEFAULTS=<path to defaults.toml> bakes release settings into the
# bundle (lands in _internal/, which is sys._MEIPASS; config.py looks there).
# ruff: noqa
import os
import sys

from PyInstaller.utils.hooks import copy_metadata

here = os.path.abspath(SPECPATH)  # noqa: F821 (PyInstaller global)

datas = copy_metadata("csu-ai")  # importlib.metadata.version("csu-ai") for `status`
defaults = os.environ.get("CSU_AI_BUILD_DEFAULTS")
if defaults:
    datas.append((os.path.abspath(defaults), "."))

hiddenimports = [
    # Imported lazily inside functions; listed so a refactor cannot drop them.
    "csu_ai.api",
    "csu_ai.desktop",
    "csu_ai.statusline",
    "csu_ai.gateway",
    "msal_extensions.persistence",
]
if sys.platform == "darwin":
    hiddenimports += ["msal_extensions.osx"]
if sys.platform.startswith("linux"):
    hiddenimports += ["secretstorage", "msal_extensions.libsecret"]
if sys.platform.startswith("win"):
    hiddenimports += ["msal_extensions.windows"]

excludes = [
    "tkinter",
    "_tkinter",
    "unittest",
    "test",
    "idlelib",
    "lib2to3",
    "pydoc_data",
    "turtle",
    "turtledemo",
    "curses",
    "sqlite3",
    "pip",
    "setuptools",
    "pkg_resources",
    "pytest",
    "_pytest",
    "ruff",
]

a = Analysis(  # noqa: F821
    [os.path.join(here, "csu_ai_entry.py")],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="csu-ai",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,  # signed afterwards by build_sidecar.py
    entitlements_file=None,
)
coll = COLLECT(  # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="csu-ai",
)
