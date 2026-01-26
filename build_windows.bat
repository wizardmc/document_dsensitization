@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

echo ===================================================
echo 文档脱敏工具 - Windows 打包脚本
echo ===================================================
echo.

:: 检查 Python 环境
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [错误] 未检测到 Python 环境
    echo 请安装 Python 3.10 或更高版本
    pause
    exit /b 1
)

:: 检查虚拟环境
if not exist "venv\" (
    echo 正在创建虚拟环境...
    python -m venv venv
)

:: 激活虚拟环境
call venv\Scripts\activate.bat

:: 安装/更新打包依赖
echo 正在安装打包依赖...
pip install pyinstaller -i https://mirrors.aliyun.com/pypi/simple/ -q

:: 安装项目依赖
echo 正在安装项目依赖...
pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/ -q

:: 验证依赖
echo.
echo ===================================================
echo 验证依赖安装...
echo ===================================================
echo.

python verify_dependencies.py

if %errorlevel% neq 0 (
    echo.
    echo [错误] 依赖验证失败！
    echo 请确保所有必需的依赖都已正确安装
    echo.
    echo 修复方法:
    echo 1. 删除虚拟环境: rmdir /s /q venv
    echo 2. 重新运行此脚本
    echo.
    pause
    exit /b 1
)

:: 清理旧的构建文件
echo.
echo 正在清理旧的构建文件...
if exist "build" rmdir /s /q build
if exist "dist" rmdir /s /q dist

:: 开始打包
echo.
echo ===================================================
echo 开始打包应用程序...
echo ===================================================
echo.

:: 使用 spec 文件打包
pyinstaller build_app.spec --clean --noconfirm

if %errorlevel% neq 0 (
    echo.
    echo [错误] 打包失败！
    echo 请检查错误信息并重试
    pause
    exit /b 1
)

echo.
echo ===================================================
echo 打包成功！
echo ===================================================
echo.
echo 可执行文件位置: dist\DocumentMasker.exe
echo.
echo 注意事项:
echo 1. 首次运行需要配置 config.json 文件
echo 2. 如果使用本地模型，需要下载模型文件
echo 3. 建议将 config.example.json 复制为 config.json 并修改配置
echo.

:: 复制配置文件到 dist 目录
if exist "config.example.json" (
    copy config.example.json dist\config.example.json >nul
    echo 已复制配置文件示例到 dist 目录
)

:: 创建运行说明
echo 创建运行说明...
(
echo 文档脱敏工具 - 使用说明
echo ========================
echo.
echo 1. 首次使用请将 config.example.json 复制为 config.json
echo 2. 修改 config.json 中的 API 配置信息
echo 3. 双击 DocumentMasker.exe 运行程序
echo.
echo 如有问题请联系开发者
) > dist\使用说明.txt

echo.
pause

