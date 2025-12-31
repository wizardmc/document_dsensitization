# 文档脱敏工具 - 打包指南

本指南介绍如何将文档脱敏工具打包成独立的可执行程序，支持 Windows 和 macOS 平台。

## 🔒 源码保护说明

使用 PyInstaller 打包后，Python 源码会被编译成字节码并打包进可执行文件中，提供以下保护：

1. **字节码编译**：源码被编译为 `.pyc` 字节码，不易直接阅读
2. **单文件打包**：所有依赖打包成单个可执行文件
3. **符号剥离**：移除调试符号，减小体积并增加逆向难度
4. **优化级别**：使用 `-O2` 优化，移除断言和文档字符串

> ⚠️ 注意：字节码保护不是绝对安全的，专业人员仍可能逆向。如需更高级别保护，可考虑使用 Cython 编译或商业加密工具。

---

## 📋 前置要求

### 通用要求
- Python 3.10 或更高版本
- pip 包管理器
- 项目所有依赖已安装

### Windows 额外要求
- Windows 10/11
- Microsoft Visual C++ Redistributable

### macOS 额外要求
- macOS 10.15 (Catalina) 或更高版本
- Xcode Command Line Tools（可选，用于代码签名）

---

## 🚀 快速打包

### Windows 打包

1. **双击运行打包脚本**
   ```
   build_windows.bat
   ```

2. **或使用命令行**
   ```cmd
   # 激活虚拟环境
   call venv\Scripts\activate.bat
   
   # 安装打包工具
   pip install pyinstaller
   
   # 执行打包
   pyinstaller build_app.spec --clean --noconfirm
   ```

3. **输出位置**
   - 可执行文件：`dist/DocumentMasker.exe`

### macOS 打包

1. **运行打包脚本**
   ```bash
   chmod +x build_macos.sh
   ./build_macos.sh
   ```

2. **或使用命令行**
   ```bash
   # 激活虚拟环境
   source venv/bin/activate
   
   # 安装打包工具
   pip install pyinstaller
   
   # 执行打包
   pyinstaller build_app.spec --clean --noconfirm
   ```

3. **输出位置**
   - 应用程序：`dist/DocumentMasker.app`
   - DMG 安装包：`dist/DocumentMasker-Installer.dmg`（如果创建）

---

## 📁 打包文件结构

```
dist/
├── DocumentMasker.exe          # Windows 可执行文件
├── DocumentMasker.app/         # macOS 应用程序包
├── config.example.json         # 配置文件示例
└── 使用说明.txt               # 用户说明文档
```

---

## ⚙️ 高级配置

### 自定义打包配置

编辑 `build_app.spec` 文件可以自定义打包行为：

```python
# 修改应用名称
APP_NAME = 'YourAppName'

# 修改版本号
APP_VERSION = '2.0.0'

# 添加额外的数据文件
datas = [
    ('your_data_folder', 'destination_folder'),
    ...
]

# 添加隐式导入
hiddenimports = [
    'your_custom_module',
    ...
]
```

### 启用控制台窗口（调试用）

如果需要查看程序输出，修改 `build_app.spec`：

```python
exe = EXE(
    ...
    console=True,  # 改为 True 显示控制台
    ...
)
```

### 代码加密（可选）

PyInstaller 支持使用 `--key` 参数对字节码进行 AES 加密：

```bash
# 需要先安装 tinyaes
pip install tinyaes

# 使用密钥打包
pyinstaller build_app.spec --key=your-16-char-key
```

---

## 🔧 常见问题

### 1. Windows: 杀毒软件误报

**问题**：打包后的 exe 文件被杀毒软件标记为可疑

**解决方案**：
- 这是 PyInstaller 的常见问题，属于误报
- 可以将程序添加到杀毒软件白名单
- 或使用代码签名证书签名可执行文件

### 2. macOS: 无法打开应用程序

**问题**：提示"无法打开，因为无法验证开发者"

**解决方案**：
```bash
# 移除隔离属性
xattr -cr dist/DocumentMasker.app
```

或在 `系统偏好设置 > 安全性与隐私` 中点击"仍要打开"

### 3. 打包后程序无法找到配置文件

**问题**：程序运行时提示找不到 config.json

**解决方案**：
- 将 `config.example.json` 复制为 `config.json` 到程序同目录
- 或修改程序代码，使用打包后的资源路径

### 4. 打包体积过大

**问题**：生成的可执行文件体积很大

**解决方案**：
1. 使用 UPX 压缩（打包脚本已默认启用）
2. 排除不必要的模块：
   ```python
   excludes = [
       'matplotlib',
       'scipy',
       'pandas',
       ...
   ]
   ```
3. 使用虚拟环境，只安装必要依赖

### 5. 缺少模块错误

**问题**：运行时提示 ModuleNotFoundError

**解决方案**：
在 `build_app.spec` 的 `hiddenimports` 中添加缺失的模块：
```python
hiddenimports = [
    ...
    'missing_module_name',
]
```

---

## 🔐 增强源码保护（可选）

### 方法1：使用 Cython 编译

将关键 Python 文件编译为 C 扩展：

```bash
# 安装 Cython
pip install cython

# 创建 setup.py 编译脚本
# 将 .py 文件编译为 .so/.pyd 文件
```

### 方法2：使用 Nuitka

Nuitka 可以将 Python 代码编译为真正的机器码：

```bash
pip install nuitka

# 编译
nuitka --standalone --onefile --enable-plugin=pyqt5 Data_Masking/ui/gui_app.py
```

### 方法3：商业工具

- **PyArmor**：专业的 Python 代码加密工具
- **Enigma Virtual Box**：Windows 虚拟化打包工具

---

## 📝 分发清单

打包完成后，请确保分发包包含以下内容：

- [ ] 可执行文件（.exe 或 .app）
- [ ] 配置文件示例（config.example.json）
- [ ] 使用说明文档
- [ ] 版本说明/更新日志（可选）

---

## 📞 技术支持

如果在打包过程中遇到问题，请：

1. 检查 Python 版本是否符合要求
2. 确保所有依赖已正确安装
3. 查看打包日志中的错误信息
4. 参考 [PyInstaller 官方文档](https://pyinstaller.org/en/stable/)

