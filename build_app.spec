# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller 打包配置文件
用于将文档脱敏工具打包成独立可执行程序

使用方法：
    Windows: pyinstaller build_app.spec
    macOS:   pyinstaller build_app.spec
"""

import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# 获取项目根目录
project_root = os.path.dirname(os.path.abspath(SPEC))

# 应用基本信息
APP_NAME = 'DocumentMasker'
APP_VERSION = '1.0.0'

# 入口脚本
ENTRY_SCRIPT = os.path.join(project_root, 'Data_Masking', 'ui', 'gui_app.py')

# 收集所有需要包含的数据文件
datas = [
    # UI 模板文件
    (os.path.join(project_root, 'Data_Masking', 'ui', 'templates'), 'Data_Masking/ui/templates'),
    # 映射文件目录（运行时会创建，但需要包含目录结构）
    (os.path.join(project_root, 'Data_Masking', 'ui', 'maps'), 'Data_Masking/ui/maps'),
    # 默认配置文件（不含 API Key，用户首次运行时需要配置）
    (os.path.join(project_root, 'config.default.json'), '.'),
    # 图标文件
    (os.path.join(project_root, 'pic', 'icon.jpeg'), 'pic'),
]

# 过滤掉不存在的数据文件
datas = [(src, dst) for src, dst in datas if os.path.exists(src)]

# 隐式导入（确保这些模块被包含）
hiddenimports = [
    # PyQt5 相关
    'PyQt5',
    'PyQt5.QtWidgets',
    'PyQt5.QtCore',
    'PyQt5.QtGui',
    'PyQt5.sip',
    
    # 项目模块
    'Data_Masking',
    'Data_Masking.masking',
    'Data_Masking.NER_model',
    'Data_Masking.remote_ner_model',
    'Data_Masking.maskers',
    'Data_Masking.maskers.data_masker',
    'Data_Masking.maskers.document_masker',
    'Data_Masking.strategies',
    'Data_Masking.strategies.base_strategy',
    'Data_Masking.strategies.context_aware_strategy',
    'Data_Masking.strategies.custom_replacement_strategy',
    'Data_Masking.strategies.hash_strategy',
    'Data_Masking.strategies.hybrid_context_strategy',
    'Data_Masking.strategies.replacement_strategy',
    'Data_Masking.strategies.type_based_strategy',
    'Data_Masking.ui',
    'Data_Masking.ui.custom_words_handler',
    'Data_Masking.ui.model_manager',
    'Data_Masking.ui.download_models_dialog',
    'Data_Masking.ui.remote_model_config_dialog',
    'Data_Masking.ui.progress_steps',
    'Data_Masking.ui.ui_components',
    'Data_Masking.ui.ui_components.temp_file_handler',
    'Data_Masking.ui.ui_components.text_input',
    
    # 第三方依赖
    'requests',
    'openai',
    'tqdm',
    'json',
    'pickle',
    'tempfile',
    'hashlib',
    're',
    
    # torch 需要的依赖
    'unittest',
    'unittest.mock',
    
    # PDF 处理依赖
    'cv2',
    'magic_pdf',
    'magic_pdf.data',
    'magic_pdf.data.data_reader_writer',
    'magic_pdf.data.dataset',
    'magic_pdf.model',
    'magic_pdf.config',
    'magic_pdf.utils',
    
    # YOLO/目标检测依赖
    'ultralytics',
    'ultralytics.nn',
    'ultralytics.utils',
    'ultralytics.engine',
    
    # Word 文档处理
    'docx',
    'docx.document',
    'docx.opc',
]

# 排除不需要的模块（减小包体积）
excludes = [
    'tkinter',
    'matplotlib',
    'scipy',
    'pandas',
    'numpy.distutils',
    'test',
    # 注意：不要排除 unittest，torch 需要 unittest.mock
    'xmlrpc',
    'email.test',
    'setuptools._distutils',  # Python 3.12+ 使用 setuptools 内置的 distutils
    # 排除不必要的大型依赖
    'torch.utils.tensorboard',
    'tensorboard',
]

# Python 3.12+ 兼容性：distutils 已被移除，需要特殊处理
import sys
if sys.version_info >= (3, 12):
    # 不排除 distutils，让 setuptools 提供兼容层
    pass
else:
    excludes.append('distutils')

# Analysis 配置
a = Analysis(
    [ENTRY_SCRIPT],
    pathex=[project_root],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={
        # 禁用 distutils 钩子（Python 3.12+ 兼容）
        'gi': {
            'module-versions': {},
        },
    },
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,  # 改为 0，避免某些模块优化问题
    module_collection_mode={
        # 对于某些模块使用 py 模式而非 pyz 模式
        'torch': 'py',
    },
)

# PYZ 配置 - 将 Python 模块打包成 .pyz 归档文件
pyz = PYZ(
    a.pure,
    a.zipped_data,
    cipher=None,  # 如需加密可以在这里设置
)

# EXE 配置 - 生成可执行文件
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=True,  # 移除符号表，减小体积
    upx=True,  # 使用 UPX 压缩（如果可用）
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # False = GUI 应用，不显示控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(project_root, 'pic', 'icon.jpeg') if os.path.exists(os.path.join(project_root, 'pic', 'icon.jpeg')) else None,
)

# macOS 专用：创建 .app 包
if sys.platform == 'darwin':
    app = BUNDLE(
        exe,
        name=f'{APP_NAME}.app',
        icon=os.path.join(project_root, 'pic', 'icon.jpeg') if os.path.exists(os.path.join(project_root, 'pic', 'icon.jpeg')) else None,
        bundle_identifier='com.documentmasker.app',
        info_plist={
            'CFBundleName': APP_NAME,
            'CFBundleDisplayName': '文档脱敏工具',
            'CFBundleVersion': APP_VERSION,
            'CFBundleShortVersionString': APP_VERSION,
            'NSHighResolutionCapable': True,
            'NSRequiresAquaSystemAppearance': False,  # 支持深色模式
        },
    )

