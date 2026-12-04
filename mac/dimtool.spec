# PyInstaller 配置：在 macOS（Apple Silicon）上构建 整车尺寸图.app
# 用法：见 mac/build_mac.sh
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

block_cipher = None
datas = collect_data_files("rapidocr")          # 含 config.yaml 与 models/*.onnx（构建前须先下载好模型）
datas += collect_data_files("tkinterdnd2")      # 含 tkdnd 的 macOS 原生库
binaries = collect_dynamic_libs("onnxruntime")

a = Analysis(
    ["launcher.py"],
    pathex=["../src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=collect_submodules("rapidocr") + ["tkinterdnd2"],
    excludes=["matplotlib", "PyQt5", "PySide6", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="dimtool",
    console=False,
    argv_emulation=False,      # 拖到图标上的文件由 Tk 的 ::tk::mac::OpenDocument 接收
    target_arch="arm64",
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="dimtool")
app = BUNDLE(
    coll,
    name="整车尺寸图.app",
    icon=None,
    bundle_identifier="com.lingdaoyi.dimtool",
    info_plist={
        "CFBundleDisplayName": "整车尺寸图",
        "CFBundleShortVersionString": "0.1.0",
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
        "NSAppleEventsUsageDescription": "需要控制 Adobe Illustrator，把提取结果另存为 .ai 文件。",
        "CFBundleDocumentTypes": [{
            "CFBundleTypeName": "PDF",
            "CFBundleTypeRole": "Viewer",
            "LSHandlerRank": "Alternate",
            "LSItemContentTypes": ["com.adobe.pdf", "public.folder"],
        }],
    },
)
