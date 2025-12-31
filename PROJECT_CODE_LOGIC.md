# 文档 AI 脱敏工具 - 代码逻辑梳理

## 一、项目概述

这是一个本地文档脱敏工具，用于对敏感文档进行脱敏处理，使用户可以安全地将处理后的文档提交给各类在线 AI 服务。

### 核心功能

1. **智能实体识别**：使用远程 AI 模型（OpenAI/vLLM）进行命名实体识别（NER）
2. **多格式文档支持**：PDF、Word（doc/docx）、TXT、Markdown
3. **多种脱敏策略**：支持多种脱敏替换策略
4. **自定义脱敏词**：支持用户添加自定义敏感词及替换值
5. **一键解敏**：支持将脱敏后的文档快速还原
6. **持久化存储**：同一敏感信息在不同文档中保持一致的脱敏值

---

## 二、项目目录结构

```
document_dsensitization/
├── config.json                    # 配置文件（模型API配置、提示词模板）
├── requirements.txt               # Python依赖
├── run.bat / run.sh              # 启动脚本
│
├── Data_Masking/                  # 核心脱敏模块
│   ├── __init__.py               # 模块初始化和导出
│   ├── masking.py                # 脱敏主入口文件
│   ├── NER_model.py              # NER模型加载器（本地/远程）
│   ├── remote_ner_model.py       # 远程NER模型实现
│   │
│   ├── maskers/                   # 脱敏器
│   │   ├── data_masker.py        # 数据脱敏器（文本级别）
│   │   └── document_masker.py    # 文档脱敏器（文档级别）
│   │
│   ├── strategies/                # 脱敏策略
│   │   ├── base_strategy.py      # 策略基类
│   │   ├── type_based_strategy.py        # 类型替换策略
│   │   ├── context_aware_strategy.py     # 上下文感知策略
│   │   ├── hybrid_context_strategy.py    # 混合上下文感知策略
│   │   ├── custom_replacement_strategy.py # 自定义替换策略
│   │   ├── replacement_strategy.py       # 基本替换策略
│   │   └── hash_strategy.py              # 哈希策略
│   │
│   └── ui/                        # 用户界面
│       ├── gui_app.py            # PyQt5图形界面主程序
│       ├── app.py                # Flask Web应用（备选）
│       ├── custom_words_handler.py       # 自定义词汇处理器
│       ├── model_manager.py              # 模型管理器
│       ├── remote_model_config_dialog.py # 远程模型配置对话框
│       ├── progress_steps.py             # 进度步骤定义
│       │
│       ├── maps/                  # 映射表存储
│       │   ├── masking_map.pkl   # 脱敏映射表
│       │   ├── hybrid_mapping.pkl # 混合策略映射表
│       │   └── custom_words.pkl  # 自定义词汇映射表
│       │
│       ├── output/                # 输出文件目录
│       ├── uploads/               # 上传文件目录
│       └── templates/             # Web模板
│
└── doc_preprocess/                # 文档预处理模块
    └── pdf2md.py                  # PDF/Office转Markdown
```

---

## 三、核心模块详解

### 3.1 配置系统 (`config.json`)

配置文件包含三个主要部分：

```json
{
  "model_config": {
    "api_base": "远程模型API地址",
    "api_key": "API密钥",
    "model_name": "模型名称",
    "temperature": 0.1,
    "max_tokens": 4096,
    "timeout": 60
  },
  "ner_config": {
    "enable_parallel": false,
    "num_workers": 4,
    "max_chunk_size": 450,
    "supported_entity_types": ["人名", "地名", "机构名", ...]
  },
  "prompt_template": {
    "system_prompt": "系统提示词",
    "user_prompt": "用户提示词模板"
  }
}
```

### 3.2 NER 模型模块

#### `remote_ner_model.py` - 远程NER模型

```
RemoteNERModel（单例类）
├── _load_config()         # 加载配置文件
├── _init_client()         # 初始化OpenAI客户端
├── _build_prompt()        # 构建提示词
├── _parse_response()      # 解析模型响应，提取实体
└── process_text()         # 处理单个文本
```

**核心流程**：
1. 加载 `config.json` 配置
2. 使用 OpenAI 兼容 API 调用远程模型
3. 发送文本 + 系统提示词 + 用户提示词
4. 解析返回的 JSON 数组，提取实体信息

**实体识别函数**：
- `recognize_entities(text)` - 识别单个文本中的实体
  - 支持长文本分块处理（按句子边界分割）
  - 支持并行处理
  - 实体去重
  
- `batch_recognize_entities(texts)` - 批量处理多个文本

#### `NER_model.py` - NER模型加载器

```
NERModelLoader（单例类）
└── 包装 RemoteNERModel，提供统一接口
```

### 3.3 脱敏策略模块 (`strategies/`)

#### 策略继承关系

```
MaskingStrategy（基类）
├── ReplacementStrategy         # 简单替换策略
├── HashStrategy                # 哈希策略
├── TypeBasedStrategy           # 类型替换策略
│   ├── ContextAwareStrategy    # 上下文感知策略
│   │   └── HybridContextStrategy # 混合上下文感知策略（推荐）
│   └── CustomReplacementStrategy # 自定义替换策略
```

#### 策略详解

| 策略 | 描述 | 替换示例 |
|------|------|----------|
| TypeBasedStrategy | 根据实体类型使用预定义模板 | 张三 → 某人 |
| ContextAwareStrategy | 为同类型实体添加编号 | 张三 → 某人 1, 李四 → 某人 2 |
| HybridContextStrategy | 结合上下文感知和自定义替换 | 支持自定义替换词 |

#### `HybridContextStrategy` 核心功能

```python
class HybridContextStrategy(TypeBasedStrategy):
    # 实体计数器（区分同类型实体）
    entity_counters = {}
    # 实体映射（保持一致性）
    entity_mapping = {}
    # 自定义替换词
    custom_replacements = {}
    
    def mask(text, entity_type)      # 脱敏处理
    def unmask(masked_text)          # 恢复原文
    def set_custom_replacement()     # 设置自定义替换
    def get_custom_replacements()    # 获取自定义替换
```

### 3.4 脱敏器模块 (`maskers/`)

#### `DataMasker` - 数据脱敏器

负责文本级别的脱敏和恢复。

```python
class DataMasker:
    mapping_file         # 映射表文件路径
    mapping              # {脱敏ID: (原始文本, 实体类型)}
    entity_to_mask       # {(原始文本, 类型): 脱敏ID}
    default_strategy     # 默认脱敏策略
    regex_patterns       # 正则表达式模式（手机号、身份证等）
    
    def mask_text(text)          # 脱敏处理
    def unmask_text(masked_text) # 恢复原文
    def get_masked_entities()    # 获取脱敏实体信息
```

**脱敏流程**：
```
mask_text(text)
    │
    ├── 1. 调用 NER 模型识别实体
    │       recognize_entities(text)
    │
    ├── 2. 使用正则表达式补充识别
    │       _find_regex_entities(text)
    │
    ├── 3. 合并实体列表
    │
    ├── 4. 两阶段替换（避免位置偏移）
    │       a. 原文 → 临时占位符
    │       b. 临时占位符 → 脱敏标记
    │
    └── 5. 保存映射表
```

**脱敏标记格式**：
```
__MASKED_{entity_type}_{uuid8}__

示例：
__MASKED_per_a1b2c3d4__    # 人名
__MASKED_phone_e5f6g7h8__  # 手机号
```

#### `DocumentMasker` - 文档脱敏器

负责文档级别的脱敏和恢复。

```python
class DocumentMasker:
    masker              # DataMasker 实例
    
    def mask_document(content_list)      # 脱敏文档内容列表
    def unmask_document(content_list)    # 恢复文档内容列表
    def mask_markdown(markdown_content)  # 脱敏 Markdown 文本
    def unmask_markdown(markdown_content)
    def process_document_file(file_path) # 处理文档文件
```

**两遍扫描策略**：
1. **第一遍**：收集所有实体，建立映射关系
2. **第二遍**：使用已建立的映射进行替换

这确保了同一实体在整个文档中使用相同的脱敏标记。

### 3.5 文档预处理模块 (`doc_preprocess/`)

#### `pdf2md.py` - 文档转换

使用 `magic_pdf` 库进行文档转换。

```python
def pdf_to_markdown(pdf_file_path)      # PDF → Markdown
def office_to_markdown(office_file_path) # Office → Markdown
def document_to_markdown(file_path)      # 自动判断类型并转换
```

**支持的文件类型**：
| 类型 | 处理方式 |
|------|----------|
| PDF | magic_pdf 处理（支持OCR） |
| doc/docx | 先转PDF再处理 |
| ppt/pptx/xls/xlsx | 先转PDF再处理 |
| txt/md | 直接读取 |

### 3.6 用户界面模块 (`ui/`)

#### `gui_app.py` - PyQt5 图形界面

```
MainWindow
├── 上传页面（upload_page）
│   ├── 文件上传选项卡
│   │   └── DropArea（拖放区域）
│   └── 文本输入选项卡
│       └── TextInputWidget
│
├── 处理页面（process_page）
│   ├── 进度显示
│   ├── 文档内容展示
│   ├── 脱敏实体表格
│   └── 自定义脱敏词管理
│
└── 菜单栏
    ├── 设置 → 远程模型配置
    └── 帮助 → 下载PDF处理模型
```

**处理线程**：
```python
class ProcessingThread(QThread):
    # 信号
    progress_signal   # 进度更新
    step_signal       # 步骤更新
    finished_signal   # 完成通知
    error_signal      # 错误通知
    
    def run():
        1. 设置混合上下文感知策略
        2. 添加自定义脱敏词
        3. 文档转换（PDF/Word → Markdown）
        4. 执行脱敏/解敏处理
        5. 保存结果
```

#### `custom_words_handler.py` - 自定义词汇处理器

```python
class CustomWordsHandler:
    custom_words = {}        # {原始词: 替换词}
    
    def add_custom_word()    # 添加自定义词汇
    def remove_custom_word() # 移除自定义词汇
    def apply_custom_words() # 应用自定义词汇进行替换
    def sync_with_strategy() # 与策略同步
```

---

## 四、核心处理流程

### 4.1 完整脱敏流程

```
┌─────────────────────────────────────────────────────────────┐
│                        用户上传文件                          │
│                     (PDF/Word/TXT/MD)                        │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│               文档预处理 (doc_preprocess)                    │
│                                                              │
│  PDF/Word → magic_pdf → Markdown + content_list             │
│  TXT/MD → 直接读取内容                                       │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                   第一遍扫描（建立映射）                      │
│                                                              │
│  合并所有文本 → 调用远程NER模型 → 识别实体                   │
│  → 建立 entity_mapping: {原始文本: 脱敏标记}                 │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                   第二遍扫描（执行替换）                      │
│                                                              │
│  1. 使用NER模型识别实体                                      │
│  2. 使用正则表达式补充识别（手机号、身份证等）               │
│  3. 两阶段替换：                                             │
│     原文 → 临时占位符 → 脱敏标记                             │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                       保存结果                               │
│                                                              │
│  1. 脱敏后的 Markdown 文件 (*_masked.md)                    │
│  2. 脱敏内容列表 (*_masked_content_list.json)               │
│  3. 映射表 (masking_map.pkl, hybrid_mapping.pkl)            │
└─────────────────────────────────────────────────────────────┘
```

### 4.2 解敏流程

```
读取脱敏后的文件
        │
        ▼
加载映射表 (mapping)
        │
        ▼
查找所有脱敏标记 (__MASKED_*__)
        │
        ▼
根据映射表恢复原文
        │
        ▼
保存恢复后的文件 (*_unmasked.md)
```

### 4.3 远程NER调用流程

```
文本内容
    │
    ├── 文本长度 > 450?
    │       │
    │       ├── 是 → 按句子边界分块
    │       │         └── 并行/顺序处理各块
    │       │
    │       └── 否 → 直接处理
    │
    ▼
构建提示词
    │
    ├── system_prompt: "你是专业的NER助手..."
    └── user_prompt: "请识别以下文本中的实体..."
    │
    ▼
调用远程模型 API
    │
    ▼
解析JSON响应
    │
    ├── 提取实体列表
    │   [{"span": "张三", "type": "人名", "start": 0, "end": 2, "prob": 0.95}, ...]
    │
    └── 修正位置信息（如果缺失）
    │
    ▼
实体去重
    │
    ▼
返回识别结果
```

---

## 五、数据结构

### 5.1 实体对象

```python
{
    "span": "张三",           # 实体文本
    "type": "人名",           # 实体类型
    "start": 0,              # 起始位置
    "end": 2,                # 结束位置
    "prob": 0.95             # 置信度
}
```

### 5.2 映射表结构

#### `masking_map.pkl`
```python
(
    mapping,           # {脱敏ID: (原始文本, 实体类型)}
    entity_to_mask,    # {(原始文本, 类型): 脱敏ID}
    custom_replacements # {原始文本: 替换文本}
)
```

#### `hybrid_mapping.pkl`
```python
(
    entity_mapping,    # {原始文本: 替换文本}
    entity_counters,   # {实体类型: 计数器}
    custom_replacements # {原始文本: 替换文本}
)
```

### 5.3 内容列表结构

```python
[
    {
        "type": "title",
        "title": "第一章 概述"
    },
    {
        "type": "text",
        "text": "这是正文内容..."
    },
    ...
]
```

---

## 六、支持的实体类型

| 类型代码 | 中文名称 | 识别方式 |
|---------|---------|---------|
| PER | 人名 | NER模型 |
| ORG | 机构名 | NER模型 |
| LOC | 地名 | NER模型 |
| GPE | 地缘政治实体 | NER模型 |
| PHONE | 手机号 | 正则表达式 |
| ID | 身份证号 | 正则表达式 |
| BANK | 银行卡号 | 正则表达式 |
| EMAIL | 电子邮箱 | 正则表达式 |
| IP | IPv4地址 | 正则表达式 |
| DATE | 日期 | 正则表达式 |
| TIME | 时间 | 正则表达式/NER模型 |
| MONEY | 金额 | 正则表达式 |

---

## 七、正则表达式模式

```python
regex_patterns = {
    "PHONE": r'(?<!\d)(?:(?:1[3-9]\d{9})|(?:0\d{2,3}-?\d{7,8}))(?!\d)',
    "ID": r'(?<!\d)\d{17}[0-9Xx](?!\d)',
    "BANK": r'(?<!\d)(?:\d{16}|\d{19})(?!\d)',
    "EMAIL": r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+',
    "IP": r'(?:\d{1,3}\.){3}\d{1,3}',
    "DATE": r'\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?',
    "TIME": r'\d{1,2}:\d{1,2}(:\d{1,2})?',
    "MONEY": r'\d+(\.\d+)?元|\d+(\.\d+)?万元|\d+(\.\d+)?亿元|...'
}
```

---

## 八、关键设计模式

### 8.1 单例模式

- `NERModelLoader` - 确保NER模型只加载一次
- `RemoteNERModel` - 确保远程模型客户端只初始化一次

### 8.2 策略模式

- `MaskingStrategy` 基类定义接口
- 多个具体策略实现不同的脱敏逻辑
- 运行时可动态切换策略

### 8.3 两阶段替换

避免位置偏移问题：
```
原始文本: "张三和李四"
步骤1: "张三" → "__TEMP_1__"  → "__TEMP_1__和李四"
步骤2: "李四" → "__TEMP_2__"  → "__TEMP_1__和__TEMP_2__"
步骤3: "__TEMP_1__" → "__MASKED_per_xxx__"
步骤4: "__TEMP_2__" → "__MASKED_per_yyy__"
```

### 8.4 映射表持久化

使用 `pickle` 序列化映射表，确保：
- 同一敏感信息在不同文档中保持一致的脱敏值
- 支持解敏操作
- 支持自定义替换词持久化

---

## 九、扩展点

### 9.1 添加新的实体类型

1. 在 `config.json` 的 `supported_entity_types` 中添加
2. 在 `TypeBasedStrategy.templates` 中添加替换模板
3. （可选）在 `DataMasker.regex_patterns` 中添加正则表达式

### 9.2 添加新的脱敏策略

1. 继承 `MaskingStrategy` 基类
2. 实现 `mask(text)` 方法
3. （可选）实现 `unmask(text)` 方法
4. 在 `strategies/__init__.py` 中导出

### 9.3 支持新的文档格式

1. 在 `doc_preprocess/pdf2md.py` 中添加处理函数
2. 在 `document_to_markdown()` 中添加格式判断逻辑

---

## 十、运行入口

```bash
# 启动图形界面
python Data_Masking/ui/gui_app.py

# 或使用启动脚本
./run.sh  # macOS/Linux
run.bat   # Windows
```

---

## 十一、依赖关系图

```
gui_app.py
    │
    ├── DataMasker
    │       │
    │       ├── NER_model (recognize_entities)
    │       │       └── RemoteNERModel
    │       │               └── config.json
    │       │
    │       └── MaskingStrategy
    │               └── HybridContextStrategy
    │
    ├── DocumentMasker
    │       └── DataMasker
    │
    ├── CustomWordsHandler
    │
    └── doc_preprocess
            └── pdf2md (magic_pdf)
```

---

## 十二、输出文件说明

| 文件名 | 描述 |
|--------|------|
| `*_masked.md` | 脱敏后的 Markdown 文件 |
| `*_masked_content_list.json` | 脱敏后的内容列表 |
| `*_unmasked.md` | 解敏后的 Markdown 文件 |
| `masking_map.pkl` | DataMasker 的映射表 |
| `hybrid_mapping.pkl` | HybridContextStrategy 的映射表 |
| `custom_words.pkl` | 自定义词汇映射表 |

