# -*- mode: python ; coding: utf-8 -*-
# KotobaWhisperIME v2.0 ビルド用 spec ファイル
# 実行: v2.0_dev/ で pyinstaller KotobaWhisperIME.spec

from PyInstaller.utils.hooks import collect_all
import os

# specファイルのあるディレクトリ (v2.0_dev/)
BASE = os.path.dirname(os.path.abspath(SPEC))

datas = [
    (os.path.join(BASE, 'ui'),     'ui'),
    (os.path.join(BASE, 'assets'), 'assets'),
    (os.path.join(BASE, 'sounds'), 'sounds'),
]
# nvidia CUDA DLLs（ctranslate2のCUDA推論に必要な最小セット）- フィルタ後に追加する
_venv = os.path.join(os.path.dirname(BASE), 'venv')
_sp = os.path.join(_venv, 'Lib', 'site-packages', 'nvidia')
_cuda_dlls = [
    ('cublas', 'bin', 'cublas64_12.dll'),
    ('cublas', 'bin', 'cublasLt64_12.dll'),
    ('cuda_runtime', 'bin', 'cudart64_12.dll'),
]
binaries = []
hiddenimports = []

for pkg in [
    'tokenizers',
    'faster_whisper',
    'ctranslate2',
    'huggingface_hub',
    'PIL',
    'webview',
    'pystray',
    'sounddevice',
    'pynvml',
    'keyboard',
]:
    try:
        tmp = collect_all(pkg)
        datas    += tmp[0]
        binaries += tmp[1]
        hiddenimports += tmp[2]
    except Exception:
        pass

# nvidia配下・onnxruntime・不要なものをbinaries/datasから除外
def _is_unwanted(path):
    p = path.replace('\\', '/').lower()
    return (
        'site-packages/nvidia/' in p or
        'onnxruntime' in p or
        '/av.libs/' in p
    )

binaries = [(src, dst) for src, dst in binaries if not _is_unwanted(src)]
datas    = [(src, dst) for src, dst in datas    if not _is_unwanted(src)]

# フィルタ後にCUDA DLLを追加（フィルタに引っかからないよう後付け）
for pkg, subdir, dll in _cuda_dlls:
    src = os.path.join(_sp, pkg, subdir, dll)
    if os.path.exists(src):
        binaries.append((src, '.'))

a = Analysis(
    [os.path.join(BASE, 'src', 'main.py')],
    pathex=[os.path.join(BASE, 'src')],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports + [
        'webview.platforms.winforms',
        'clr',
        'pystray._win32',
        'PySide6.QtWidgets',
        'PySide6.QtCore',
        'PySide6.QtGui',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter', 'matplotlib', 'numpy.distutils',
        'torch', 'transformers', 'safetensors',
        'av', 'hf_xet',
        'PySide6.Qt3DAnimation', 'PySide6.Qt3DCore', 'PySide6.Qt3DExtras',
        'PySide6.Qt3DInput', 'PySide6.Qt3DLogic', 'PySide6.Qt3DRender',
        'PySide6.QtBluetooth', 'PySide6.QtCharts', 'PySide6.QtDataVisualization',
        'PySide6.QtDesigner', 'PySide6.QtHelp', 'PySide6.QtLocation',
        'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets',
        'PySide6.QtNfc', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets',
        'PySide6.QtPositioning', 'PySide6.QtPrintSupport',
        'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuick3D',
        'PySide6.QtQuickControls2', 'PySide6.QtQuickWidgets',
        'PySide6.QtRemoteObjects', 'PySide6.QtScxml', 'PySide6.QtSensors',
        'PySide6.QtSerialBus', 'PySide6.QtSerialPort', 'PySide6.QtSpatialAudio',
        'PySide6.QtSql', 'PySide6.QtStateMachine', 'PySide6.QtSvg',
        'PySide6.QtSvgWidgets', 'PySide6.QtTest', 'PySide6.QtTextToSpeech',
        'PySide6.QtUiTools', 'PySide6.QtVirtualKeyboard',
        'PySide6.QtWebChannel', 'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineQuick', 'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebSockets', 'PySide6.QtXml',
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='KotobaWhisperIME',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(BASE, 'assets', 'kotoba-whisper-ime.ico'),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='KotobaWhisperIME',
)

# ビルド後に不要フォルダを削除（PyInstallerが依存解決で自動追加するため）
import shutil, time
time.sleep(3)  # Defenderのスキャン待ち
_dist_internal = os.path.join(BASE, 'dist', 'KotobaWhisperIME', '_internal')
for _unwanted_dir in ['nvidia', 'onnxruntime', 'av.libs', '_rocm_sdk_core', 'hf_xet', 'av']:
    _p = os.path.join(_dist_internal, _unwanted_dir)
    if os.path.isdir(_p):
        try:
            shutil.rmtree(_p)
            print(f'[post-build] Removed: {_p}')
        except Exception as e:
            print(f'[post-build] WARNING: Could not remove {_p}: {e}')
