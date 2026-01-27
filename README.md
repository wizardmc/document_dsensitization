# 文档 AI 脱敏工具

一个本地文档脱敏工具，让你安全地使用在线 AI 处理敏感文档。通过在本地完成文档脱敏，你可以放心地将处理后的文档提交给各类在线 AI 服务。

最新免安装版本网盘下载（推荐）： [0.5.0](https://pan.quark.cn/s/f630b3d7229e)

最新资讯、获取微信群最新二维码，请关注公众号：偷偷成精的咸鱼

[详细教程介绍与教程](介绍与教程.md)

## ✨ 主要功能

- 📄 支持多种文档格式：PDF（含扫描版）、Word（docx、doc）
- 🤖 智能文档转换：自动将文档转换为 LLM 友好的 markdown 格式
- 🔒 智能脱敏处理：
  - 默认识别：人名、地名、机构名、手机号、身份证号、银行卡号、电子邮箱、IPv4地址、时间
  - 脱敏格式：`__MASKED_{entity_type}_{uuid}__`
- ⚙️ 自定义功能：
  - 支持自定义敏感词识别
  - 支持自定义脱敏词及对应的脱敏值
- 💾 持久化存储：同一敏感信息在不同文档中保持一致的脱敏值
- 🔄 一键解敏：支持将 AI 处理后的文档快速还原
- 🌐 **远程模型支持**：支持使用远程AI模型(OpenAI/vLLM)进行实体识别，无需本地部署NER模型
- ⚡ **并发处理**：支持多线程并发调用远程模型，处理速度提升 2-3 倍

## 🚀 快速开始

### 系统要求

- Python 3.10 或更高版本
- 4GB 或以上内存
- 约 5GB 磁盘空间（用于PDF处理模型，可选）
- **远程AI模型API访问权限**（OpenAI API 或 vLLM 等，必需）

### Windows 安装步骤

1. 下载本仓库：
   ```bash
   git clone https://github.com/NextDoorLaoHuang-HF/Local_Document_AI_Desensitization_Tool.git
   cd Local_Document_AI_Desensitization_Tool
   ```
2. 安装 Python 3.10+（如未安装）
3. 安装依赖：
   ```bash
   pip install -r requirements.txt
   ```
4. 配置远程模型（**重要**）：
   - 启动应用后，点击菜单 `设置` -> `远程模型配置`
   - 填写API地址、密钥、模型名称等信息
   - 详见 [远程模型配置说明](REMOTE_MODEL_CONFIG.md)
5. （可选）如需处理 Office 文档，请安装 [LibreOffice](https://www.libreoffice.org/download/download/)
6. 双击运行 `run.bat` 或执行：
   ```bash
   python Data_Masking/ui/gui_app.py
   ```

### macOS 安装步骤

1. 下载本仓库
2. 安装 Python 3.10+（如未安装）：
   ```bash
   brew install python@3.10
   ```
3. 安装依赖：
   ```bash
   pip install -r requirements.txt
   ```
4. 配置远程模型（**重要**）：
   - 启动应用后，点击菜单 `设置` -> `远程模型配置`
   - 详见 [远程模型配置说明](REMOTE_MODEL_CONFIG.md)
5. （可选）安装 LibreOffice（如需处理office文档）：
   ```bash
   brew install --cask libreoffice
   ```
6. 运行应用：
   ```bash
   python Data_Masking/ui/gui_app.py
   ```

## 🌐 远程模型配置（必需）

本工具使用远程AI模型进行实体识别和OCR识别，无需下载大型本地模型：

### 支持的模型类型
- **OpenAI API**（官方或兼容接口）
- **vLLM**（本地部署的开源模型）
- **其他自定义API**

### 配置步骤
1. 启动应用，点击 `设置` -> `远程模型配置`
2. 填写模型配置信息：
   - API地址（如：`http://localhost:8000/v1`）
   - API密钥
   - 模型名称（如：`qwen2.5-7b`）
3. 自定义提示词模板（可选）
4. 测试连接并保存

详细配置教程请查看：[远程模型配置说明](REMOTE_MODEL_CONFIG.md)

### OCR模型配置

本工具支持为OCR识别单独配置远程模型（如视觉模型），编辑 `config.json` 添加 `ocr_model_config` 部分：

```json
{
  "ocr_model_config": {
    "model_type": "remote",
    "api_type": "openai",
    "api_base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "api_key": "your-api-key-here",
    "model_name": "qwen-vl-max",  // 视觉模型
    "temperature": 0.1,
    "max_tokens": 4096,
    "timeout": 120
  }
}
```

**说明**：
- 如果配置了 `ocr_model_config`，OCR识别将使用该配置
- 如果未配置 `ocr_model_config`，OCR识别将使用通用的 `model_config`
- OCR识别推荐使用视觉模型（如 `qwen-vl-max`、`gpt-4-vision` 等）

### vLLM 快速部署示例
```bash
# 安装vLLM
pip install vllm

# 启动模型服务
python -m vllm.entrypoints.openai.api_server \
    --model Qwen/Qwen2.5-7B-Instruct \
    --served-model-name qwen2.5-7b \
    --port 8000
```

## ⚡ 并发处理配置

本工具支持多线程并发处理，包括**实体识别并发**、**脱敏替换并发**和**OCR识别并发**，显著提升处理速度。

### 并发优化

1. **实体识别并发**: 多个文本块同时调用远程NER模型
2. **脱敏替换并发**: 多个实体同时进行脱敏计算（实体数>20时自动启用）
3. **文档级别并发**: 多个内容项同时处理
4. **OCR识别并发**: 多个PDF页面同时进行OCR识别

### 性能提升

- **顺序处理**：约 20-30 秒（处理 1800 字符文本）
- **并发处理**：约 6-10 秒（使用 4 个工作线程）
- **加速比**：2-3 倍（实体识别） + 15-30%（脱敏替换）

### 配置方法

编辑 `config.json` 文件中的 `ner_config` 和 `ocr_config` 部分：

```json
{
  "ner_config": {
    "enable_parallel": true,    // 启用实体识别并发处理
    "num_workers": 4,           // 工作线程数（推荐 4-8）
    "max_chunk_size": 450       // 文本分块大小
  },
  "ocr_config": {
    "enable_parallel": true,    // 启用OCR并发处理
    "num_workers": 4,           // OCR工作线程数（推荐 4-8）
    "auto_detect_pdf_type": true // 自动检测PDF类型
  }
}
```

### 线程数建议

- **小文档（<1000字符）**：2-4 个线程
- **中等文档（1000-5000字符）**：4-6 个线程
- **大文档（>5000字符）**：6-8 个线程

### 注意事项

1. **API限流**：注意API服务商的并发请求限制
2. **内存使用**：并发处理会增加内存使用（每线程约 10-50 MB）
3. **网络延迟**：实际加速比受网络延迟影响
4. **实体数量**：脱敏替换并发在实体数>20时自动启用

详细说明请查看：[脱敏替换并发优化说明](脱敏替换并发优化说明.md)

## 🎯 架构说明

本工具采用**远程大模型架构**：
- ✅ **实体识别**：使用远程大模型API（OpenAI/vLLM等），无需下载本地NER模型
- ✅ **PDF处理**：可选下载本地模型（约5GB），用于复杂PDF文档的布局分析
- ✅ **轻量部署**：核心功能仅需配置API即可使用，无需大量本地存储空间

## 📄 许可证

本项目采用 [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0) 许可证。

## 反馈、交流


![微信群二维码](pic/微信群.png)



