#!/bin/bash

# ===================================================
# 文档脱敏工具 - macOS 打包脚本
# ===================================================

set -e  # 遇到错误立即退出

echo "==================================================="
echo "文档脱敏工具 - macOS 打包脚本"
echo "==================================================="
echo ""

# 检查 Python 环境
if ! command -v python3 &> /dev/null; then
    echo "[错误] 未检测到 Python 环境"
    echo "请安装 Python 3.10 或更高版本"
    exit 1
fi

PYTHON_VERSION=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
echo "Python 版本: $(python3 --version)"

# 检查 Python 版本 - 推荐使用 3.10 或 3.11
MAJOR=$(echo $PYTHON_VERSION | cut -d. -f1)
MINOR=$(echo $PYTHON_VERSION | cut -d. -f2)

if [ "$MINOR" -ge 12 ]; then
    echo ""
    echo "⚠️  警告: 检测到 Python $PYTHON_VERSION"
    echo "PyInstaller 对 Python 3.12+ 的支持可能不稳定"
    echo ""
    echo "推荐方案："
    echo "1. 使用 Python 3.10 或 3.11 进行打包"
    echo "2. 安装方法: brew install python@3.11"
    echo "3. 然后运行: python3.11 -m venv venv && source venv/bin/activate"
    echo ""
    read -p "是否继续使用 Python $PYTHON_VERSION? (y/n): " continue_build
    if [ "$continue_build" != "y" ] && [ "$continue_build" != "Y" ]; then
        echo "已取消打包"
        exit 0
    fi
fi

# 检查/创建虚拟环境
if [ ! -d "venv" ]; then
    echo "正在创建虚拟环境..."
    python3 -m venv venv
fi

# 激活虚拟环境
source venv/bin/activate

# 确保使用最新的 pip 和 setuptools
pip install --upgrade pip setuptools -q

# 安装/更新打包依赖
echo "正在安装打包依赖..."
pip install pyinstaller -i https://mirrors.aliyun.com/pypi/simple/ -q

# 安装项目依赖
echo "正在安装项目依赖..."
pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/ -q

# 验证依赖
echo ""
echo "==================================================="
echo "验证依赖安装..."
echo "==================================================="
echo ""

python3 verify_dependencies.py

if [ $? -ne 0 ]; then
    echo ""
    echo "[错误] 依赖验证失败！"
    echo "请确保所有必需的依赖都已正确安装"
    echo ""
    echo "修复方法:"
    echo "1. 删除虚拟环境: rm -rf venv"
    echo "2. 重新运行此脚本"
    echo ""
    exit 1
fi

# 清理旧的构建文件
echo ""
echo "正在清理旧的构建文件..."
rm -rf build dist

# 开始打包
echo ""
echo "==================================================="
echo "开始打包应用程序..."
echo "==================================================="
echo ""

# 使用 spec 文件打包
pyinstaller build_app.spec --clean --noconfirm

if [ $? -ne 0 ]; then
    echo ""
    echo "[错误] 打包失败！"
    echo "请检查错误信息并重试"
    exit 1
fi

echo ""
echo "==================================================="
echo "打包成功！"
echo "==================================================="
echo ""
echo "应用程序位置: dist/DocumentMasker.app"
echo ""
echo "注意事项:"
echo "1. 首次运行需要配置 config.json 文件"
echo "2. 如果使用本地模型，需要下载模型文件"
echo "3. 建议将 config.example.json 复制为 config.json 并修改配置"
echo ""

# 复制配置文件到 dist 目录
if [ -f "config.example.json" ]; then
    cp config.example.json dist/config.example.json
    echo "已复制配置文件示例到 dist 目录"
fi

# 创建运行说明
cat > dist/使用说明.txt << 'EOF'
文档脱敏工具 - 使用说明
========================

📦 首次运行步骤
===============

1. 首次运行配置
   - 双击 DocumentMasker.app
   - 如果提示"无法打开，因为无法验证开发者"，请按以下步骤操作：

2. 解决安全提示（任选其一）
   
   方法 A - 系统设置（推荐）：
   - 打开 系统设置 > 隐私与安全性
   - 找到 "DocumentMasker.app 无法打开" 的提示
   - 点击 "仍要打开" 按钮
   
   方法 B - 终端命令：
   打开终端，运行：
   xattr -cr DocumentMasker.app
   
   然后再次双击运行

3. 配置文件设置
   - 应用会在 ~/Documents/DocumentMasker/ 目录创建配置文件
   - 首次运行后，编辑 ~/Documents/DocumentMasker/config.json
   - 填入你的 API 密钥和配置信息

4. 权限请求
   - 网络权限：首次调用 API 时会请求，请点击"允许"
   - 文件访问权限：访问文档目录时会请求，请点击"允许"

📁 文件位置
===========

配置文件: ~/Documents/DocumentMasker/config.json
输出文件: ~/Documents/DocumentMasker/output/
映射文件: ~/Documents/DocumentMasker/maps/

🔧 系统要求
===========

- macOS 10.15 (Catalina) 或更高版本
- 网络连接（用于 API 调用）
- 如需处理 Word 文档，建议安装 LibreOffice:
  brew install --cask libreoffice

❓ 常见问题
===========

Q: 应用无法打开？
A: 按照上述"解决安全提示"步骤操作

Q: 提示找不到配置文件？
A: 首次运行后会自动创建，检查 ~/Documents/DocumentMasker/ 目录

Q: 处理 Word 文档报错？
A: 安装 LibreOffice: brew install --cask libreoffice

Q: 如何查看日志？
A: 从终端运行应用查看详细日志：
   /path/to/DocumentMasker.app/Contents/MacOS/DocumentMasker

如有其他问题，请联系开发者
EOF

# 创建 DMG 安装包（可选）
echo ""
read -p "是否创建 DMG 安装包? (y/n): " create_dmg

if [ "$create_dmg" = "y" ] || [ "$create_dmg" = "Y" ]; then
    echo "正在创建 DMG 安装包..."
    
    # 检查是否安装了 create-dmg
    if ! command -v create-dmg &> /dev/null; then
        echo "正在安装 create-dmg..."
        brew install create-dmg 2>/dev/null || {
            echo "[警告] 无法安装 create-dmg，跳过 DMG 创建"
            echo "您可以手动安装: brew install create-dmg"
            exit 0
        }
    fi
    
    # 创建 DMG
    create-dmg \
        --volname "文档脱敏工具" \
        --window-pos 200 120 \
        --window-size 600 400 \
        --icon-size 100 \
        --icon "DocumentMasker.app" 175 190 \
        --hide-extension "DocumentMasker.app" \
        --app-drop-link 425 190 \
        "dist/DocumentMasker-Installer.dmg" \
        "dist/DocumentMasker.app" 2>/dev/null || {
            echo "[警告] DMG 创建失败，但应用程序已成功打包"
        }
    
    if [ -f "dist/DocumentMasker-Installer.dmg" ]; then
        echo "DMG 安装包已创建: dist/DocumentMasker-Installer.dmg"
    fi
fi

echo ""
echo "打包完成！"

