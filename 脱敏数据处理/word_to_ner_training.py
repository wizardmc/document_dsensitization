#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Word文档转NER训练数据集
将Word文档分块，调用大模型进行实体识别，生成NER训练数据
"""

import os
import re
import json
import time
import argparse
from pathlib import Path
from typing import List, Dict, Optional, Tuple
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from tqdm import tqdm

# 尝试导入docx库
try:
    from docx import Document
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False
    print("警告: python-docx 未安装，无法处理.docx文件")
    print("请运行: pip install python-docx")


# ============================================================
# 大模型API配置 - 请在此处填写您的配置信息
# ============================================================
LLM_CONFIG = {
    "api_base": "https://dashscope.aliyuncs.com/compatible-mode/v1",  # API地址
    "api_key": "sk-cf39b950c0f440b2a0888732b39610ab",  # API密钥
    "model_name": "qwen3-max",  # 模型名称
    "temperature": 0.1,  # 低温度以获得更确定的输出
    "max_tokens": 2000,  # NER任务需要较多token
    "timeout": 60,  # 请求超时时间（秒）
}
# ============================================================


# NER系统提示词
NER_SYSTEM_PROMPT = (
    "你是一个专业的命名实体识别助手。请识别文本中的敏感信息，包括："
    "公司/机构名称、人名、手机号、电话号、金额数字、成立日期、省份名称、"
    "城市名称、区县名称、地址、统一社会信用代码、纳税人识别号、组织机构代码、"
    "网址、邮箱。注意：甲方、乙方这种不是简称，但企业的真实简称（如华为、腾讯、"
    "阿里等）应该被识别为公司/机构名称。"
)

NER_USER_PROMPT_TEMPLATE = (
    "请识别以下文本中的实体信息，返回JSON格式，包含字段："
    "span(实体文本), type(实体类型), start(起始位置), end(结束位置)。\n"
    "文本：{text}"
)


class LLMClient:
    """
    大模型API客户端，用于NER实体识别
    """

    def __init__(self, config: Dict = None):
        """
        初始化LLM客户端
        
        Args:
            config: 配置字典，如果为None则使用默认配置
        """
        self.config = config or LLM_CONFIG
        self._validate_config()

    def _validate_config(self):
        """验证配置是否有效"""
        required_fields = ["api_base", "api_key", "model_name"]
        for field in required_fields:
            if not self.config.get(field):
                raise ValueError(f"配置缺少必需字段: {field}")

    def call_api(self, system_prompt: str, user_prompt: str) -> Optional[str]:
        """
        调用大模型API
        
        Args:
            system_prompt: 系统提示词
            user_prompt: 用户提示词
            
        Returns:
            模型响应内容，失败返回None
        """
        try:
            headers = {
                "Authorization": f"Bearer {self.config['api_key']}",
                "Content-Type": "application/json"
            }

            data = {
                "model": self.config["model_name"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                "temperature": self.config.get("temperature", 0.1),
                "max_tokens": self.config.get("max_tokens", 2000)
            }

            response = requests.post(
                f"{self.config['api_base']}/chat/completions",
                headers=headers,
                json=data,
                timeout=self.config.get("timeout", 60)
            )

            if response.status_code == 200:
                result = response.json()
                if "choices" in result and len(result["choices"]) > 0:
                    return result["choices"][0]["message"]["content"].strip()
            else:
                print(f"API错误: {response.status_code} - {response.text}")
                
            return None

        except requests.exceptions.Timeout:
            print("API请求超时")
            return None
        except Exception as e:
            print(f"API调用失败: {e}")
            return None

    def recognize_entities(self, text: str, max_retries: int = 3) -> Optional[List[Dict]]:
        """
        调用大模型识别文本中的实体
        
        Args:
            text: 待识别的文本
            max_retries: 最大重试次数
            
        Returns:
            实体列表，失败返回None
        """
        user_prompt = NER_USER_PROMPT_TEMPLATE.format(text=text)
        
        for attempt in range(max_retries):
            try:
                response = self.call_api(NER_SYSTEM_PROMPT, user_prompt)
                
                if response:
                    # 解析JSON响应
                    entities = self._parse_entities_response(response, text)
                    if entities is not None:
                        return entities
                
                if attempt < max_retries - 1:
                    time.sleep(1)  # 重试前等待
                    
            except Exception as e:
                print(f"识别实体失败 (尝试 {attempt + 1}/{max_retries}): {e}")
                if attempt < max_retries - 1:
                    time.sleep(1)
        
        return None

    def _parse_entities_response(self, response: str, original_text: str) -> Optional[List[Dict]]:
        """
        解析大模型的实体识别响应
        
        Args:
            response: 模型响应
            original_text: 原始文本（用于验证位置）
            
        Returns:
            实体列表
        """
        try:
            # 尝试直接解析
            if response.startswith('['):
                entities = json.loads(response)
            else:
                # 尝试从响应中提取JSON数组
                json_match = re.search(r'\[.*\]', response, re.DOTALL)
                if json_match:
                    entities = json.loads(json_match.group())
                else:
                    # 可能返回了空结果
                    if "无" in response or "没有" in response or "empty" in response.lower():
                        return []
                    print(f"无法解析响应: {response[:200]}")
                    return None
            
            # 验证和修正实体位置
            validated_entities = []
            for entity in entities:
                if not isinstance(entity, dict):
                    continue
                    
                span = entity.get("span", "")
                entity_type = entity.get("type", "")
                
                if not span or not entity_type:
                    continue
                
                # 验证实体在文本中的位置
                start = entity.get("start")
                end = entity.get("end")
                
                # 如果位置不正确，尝试重新查找
                if start is None or end is None or original_text[start:end] != span:
                    # 重新查找位置
                    new_start = original_text.find(span)
                    if new_start != -1:
                        start = new_start
                        end = new_start + len(span)
                    else:
                        # 跳过找不到的实体
                        continue
                
                validated_entities.append({
                    "span": span,
                    "type": entity_type,
                    "start": start,
                    "end": end
                })
            
            return validated_entities
            
        except json.JSONDecodeError as e:
            print(f"JSON解析错误: {e}")
            return None
        except Exception as e:
            print(f"解析实体响应失败: {e}")
            return None


class WordDocumentReader:
    """
    Word文档读取器
    """
    
    def __init__(self, file_path: str):
        """
        初始化文档读取器
        
        Args:
            file_path: Word文档路径
        """
        if not DOCX_AVAILABLE:
            raise ImportError("python-docx 未安装，请运行: pip install python-docx")
        
        self.file_path = file_path
        self.document = Document(file_path)
    
    def read_full_text(self) -> str:
        """
        读取完整文档文本
        
        Returns:
            文档全文
        """
        paragraphs = []
        for para in self.document.paragraphs:
            text = para.text.strip()
            if text:
                paragraphs.append(text)
        
        # 也读取表格中的文本
        for table in self.document.tables:
            for row in table.rows:
                row_text = []
                for cell in row.cells:
                    cell_text = cell.text.strip()
                    if cell_text:
                        row_text.append(cell_text)
                if row_text:
                    paragraphs.append(" ".join(row_text))
        
        return "\n".join(paragraphs)
    
    def read_paragraphs(self) -> List[str]:
        """
        读取文档段落
        
        Returns:
            段落列表
        """
        paragraphs = []
        
        for para in self.document.paragraphs:
            text = para.text.strip()
            if text:
                paragraphs.append(text)
        
        # 也读取表格中的文本
        for table in self.document.tables:
            for row in table.rows:
                row_text = []
                for cell in row.cells:
                    cell_text = cell.text.strip()
                    if cell_text:
                        row_text.append(cell_text)
                if row_text:
                    paragraphs.append(" ".join(row_text))
        
        return paragraphs


def split_text_into_chunks(text: str, chunk_size: int = 500, overlap: int = 50) -> List[Tuple[str, int]]:
    """
    将文本分块
    
    Args:
        text: 原始文本
        chunk_size: 每块的最大字符数
        overlap: 块之间的重叠字符数
        
    Returns:
        块列表，每个元素为 (块文本, 块在原文中的起始位置)
    """
    if len(text) <= chunk_size:
        return [(text, 0)]
    
    chunks = []
    start = 0
    
    while start < len(text):
        end = start + chunk_size
        
        # 如果不是最后一块，尝试在标点符号处断开
        if end < len(text):
            # 在块末尾附近找合适的断点
            break_chars = ['。', '！', '？', '\n', '；', '，', '.', '!', '?', ';', ',']
            best_break = end
            
            for i in range(min(100, end - start), 0, -1):
                check_pos = end - i
                if check_pos >= start and text[check_pos] in break_chars:
                    best_break = check_pos + 1
                    break
            
            end = best_break
        
        chunk_text = text[start:end].strip()
        if chunk_text:
            chunks.append((chunk_text, start))
        
        start = end - overlap if end < len(text) else len(text)
    
    return chunks


def split_by_paragraphs(paragraphs: List[str], max_chunk_size: int = 500) -> List[str]:
    """
    按段落分块，合并小段落，拆分大段落
    
    Args:
        paragraphs: 段落列表
        max_chunk_size: 每块的最大字符数
        
    Returns:
        块列表
    """
    chunks = []
    current_chunk = ""
    
    for para in paragraphs:
        # 如果段落本身就很长，需要拆分
        if len(para) > max_chunk_size:
            # 先保存当前累积的块
            if current_chunk:
                chunks.append(current_chunk.strip())
                current_chunk = ""
            
            # 拆分大段落
            sub_chunks = split_text_into_chunks(para, max_chunk_size, 30)
            for sub_chunk, _ in sub_chunks:
                if sub_chunk.strip():
                    chunks.append(sub_chunk.strip())
        
        # 如果加上新段落会超过限制
        elif len(current_chunk) + len(para) + 1 > max_chunk_size:
            if current_chunk:
                chunks.append(current_chunk.strip())
            current_chunk = para
        
        else:
            if current_chunk:
                current_chunk += "\n" + para
            else:
                current_chunk = para
    
    # 保存最后一块
    if current_chunk.strip():
        chunks.append(current_chunk.strip())
    
    return chunks


def create_training_sample(text: str, entities: List[Dict]) -> Dict:
    """
    创建训练样本
    
    Args:
        text: 输入文本
        entities: 实体列表
        
    Returns:
        训练样本字典
    """
    assistant_response = json.dumps(entities, ensure_ascii=False)
    
    return {
        "messages": [
            {"role": "system", "content": NER_SYSTEM_PROMPT},
            {"role": "user", "content": NER_USER_PROMPT_TEMPLATE.format(text=text)},
            {"role": "assistant", "content": assistant_response}
        ]
    }


def process_chunk(llm_client: LLMClient, chunk: str, chunk_idx: int) -> Tuple[int, str, Optional[List[Dict]]]:
    """
    处理单个文本块
    
    Args:
        llm_client: LLM客户端
        chunk: 文本块
        chunk_idx: 块索引
        
    Returns:
        (块索引, 块文本, 实体列表)
    """
    entities = llm_client.recognize_entities(chunk)
    return (chunk_idx, chunk, entities)


def process_word_document(
    word_path: str,
    output_path: str,
    chunk_size: int = 500,
    max_workers: int = 1,
    delay: float = 0.5,
    llm_config: Dict = None
):
    """
    处理Word文档，生成NER训练数据
    
    Args:
        word_path: Word文档路径
        output_path: 输出JSONL文件路径
        chunk_size: 每块的最大字符数
        max_workers: 并发工作线程数
        delay: 请求之间的延迟（秒）
        llm_config: LLM配置，None使用默认配置
    """
    print(f"读取Word文档: {word_path}")
    
    # 读取文档
    reader = WordDocumentReader(word_path)
    paragraphs = reader.read_paragraphs()
    
    print(f"共读取 {len(paragraphs)} 个段落")
    
    # 分块
    chunks = split_by_paragraphs(paragraphs, chunk_size)
    print(f"分成 {len(chunks)} 个文本块")
    
    if not chunks:
        print("文档内容为空")
        return 0
    
    # 初始化LLM客户端
    llm_client = LLMClient(llm_config)
    print("LLM客户端初始化成功")
    
    # 清空输出文件
    with open(output_path, 'w', encoding='utf-8') as f:
        pass
    
    success_count = 0
    total_entities = 0
    
    print(f"\n开始处理，结果将写入 {output_path}")
    print("-" * 50)
    
    if max_workers > 1:
        # 并发处理
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures = []
            for idx, chunk in enumerate(chunks):
                future = executor.submit(process_chunk, llm_client, chunk, idx)
                futures.append(future)
            
            results = []
            for future in tqdm(as_completed(futures), total=len(futures), desc="处理进度"):
                try:
                    result = future.result()
                    results.append(result)
                except Exception as e:
                    print(f"处理失败: {e}")
            
            # 按索引排序
            results.sort(key=lambda x: x[0])
            
            # 写入结果
            with open(output_path, 'a', encoding='utf-8') as f:
                for idx, chunk, entities in results:
                    if entities is not None:
                        sample = create_training_sample(chunk, entities)
                        f.write(json.dumps(sample, ensure_ascii=False) + '\n')
                        success_count += 1
                        total_entities += len(entities)
    else:
        # 顺序处理
        with open(output_path, 'a', encoding='utf-8') as f:
            for idx, chunk in enumerate(tqdm(chunks, desc="处理进度")):
                entities = llm_client.recognize_entities(chunk)
                
                if entities is not None:
                    sample = create_training_sample(chunk, entities)
                    f.write(json.dumps(sample, ensure_ascii=False) + '\n')
                    success_count += 1
                    total_entities += len(entities)
                    
                    if len(entities) > 0:
                        print(f"[{idx + 1}/{len(chunks)}] 识别到 {len(entities)} 个实体")
                else:
                    print(f"[{idx + 1}/{len(chunks)}] 识别失败")
                
                # 延迟避免API限流
                if delay > 0 and idx < len(chunks) - 1:
                    time.sleep(delay)
    
    print("-" * 50)
    print(f"\n处理完成！")
    print(f"成功处理: {success_count}/{len(chunks)} 个文本块")
    print(f"共识别: {total_entities} 个实体")
    print(f"训练数据已保存到: {output_path}")
    
    return success_count


def process_text_file(
    text_path: str,
    output_path: str,
    chunk_size: int = 500,
    delay: float = 0.5,
    llm_config: Dict = None
):
    """
    处理纯文本文件，生成NER训练数据
    
    Args:
        text_path: 文本文件路径
        output_path: 输出JSONL文件路径
        chunk_size: 每块的最大字符数
        delay: 请求之间的延迟（秒）
        llm_config: LLM配置
    """
    print(f"读取文本文件: {text_path}")
    
    with open(text_path, 'r', encoding='utf-8') as f:
        text = f.read()
    
    print(f"共读取 {len(text)} 个字符")
    
    # 分块
    chunks = split_text_into_chunks(text, chunk_size, 50)
    chunks = [c[0] for c in chunks]  # 只取文本，不需要位置
    print(f"分成 {len(chunks)} 个文本块")
    
    if not chunks:
        print("文件内容为空")
        return 0
    
    # 初始化LLM客户端
    llm_client = LLMClient(llm_config)
    print("LLM客户端初始化成功")
    
    # 清空输出文件
    with open(output_path, 'w', encoding='utf-8') as f:
        pass
    
    success_count = 0
    total_entities = 0
    
    print(f"\n开始处理，结果将写入 {output_path}")
    print("-" * 50)
    
    with open(output_path, 'a', encoding='utf-8') as f:
        for idx, chunk in enumerate(tqdm(chunks, desc="处理进度")):
            entities = llm_client.recognize_entities(chunk)
            
            if entities is not None:
                sample = create_training_sample(chunk, entities)
                f.write(json.dumps(sample, ensure_ascii=False) + '\n')
                success_count += 1
                total_entities += len(entities)
                
                if len(entities) > 0:
                    print(f"[{idx + 1}/{len(chunks)}] 识别到 {len(entities)} 个实体")
            else:
                print(f"[{idx + 1}/{len(chunks)}] 识别失败")
            
            # 延迟避免API限流
            if delay > 0 and idx < len(chunks) - 1:
                time.sleep(delay)
    
    print("-" * 50)
    print(f"\n处理完成！")
    print(f"成功处理: {success_count}/{len(chunks)} 个文本块")
    print(f"共识别: {total_entities} 个实体")
    print(f"训练数据已保存到: {output_path}")
    
    return success_count


def process_directory(
    dir_path: str,
    output_path: str,
    chunk_size: int = 500,
    delay: float = 0.5,
    llm_config: Dict = None,
    extensions: List[str] = None
):
    """
    批量处理目录下的所有文档，生成NER训练数据
    
    Args:
        dir_path: 目录路径
        output_path: 输出JSONL文件路径
        chunk_size: 每块的最大字符数
        delay: 请求之间的延迟（秒）
        llm_config: LLM配置
        extensions: 要处理的文件扩展名列表，默认为 ['.md', '.txt', '.docx']
    """
    if extensions is None:
        extensions = ['.md', '.txt', '.text', '.docx', '.doc']
    
    dir_path = Path(dir_path)
    if not dir_path.is_dir():
        print(f"错误：目录不存在: {dir_path}")
        return 0
    
    # 收集所有符合条件的文件
    files = []
    for ext in extensions:
        files.extend(dir_path.glob(f"*{ext}"))
        files.extend(dir_path.glob(f"**/*{ext}"))  # 递归子目录
    
    # 去重并排序
    files = sorted(set(files))
    
    if not files:
        print(f"目录中没有找到支持的文件（扩展名: {extensions}）")
        return 0
    
    print(f"找到 {len(files)} 个文件待处理:")
    for f in files:
        print(f"  - {f}")
    print()
    
    # 初始化LLM客户端
    llm_client = LLMClient(llm_config)
    print("LLM客户端初始化成功")
    
    # 清空输出文件
    with open(output_path, 'w', encoding='utf-8') as f:
        pass
    
    total_success = 0
    total_entities = 0
    
    for file_idx, file_path in enumerate(files):
        print(f"\n{'='*60}")
        print(f"[{file_idx + 1}/{len(files)}] 处理文件: {file_path.name}")
        print('='*60)
        
        suffix = file_path.suffix.lower()
        
        try:
            # 读取文件内容
            if suffix in ['.docx', '.doc']:
                if not DOCX_AVAILABLE:
                    print(f"跳过 {file_path.name}: python-docx 未安装")
                    continue
                reader = WordDocumentReader(str(file_path))
                paragraphs = reader.read_paragraphs()
                chunks = split_by_paragraphs(paragraphs, chunk_size)
            else:
                with open(file_path, 'r', encoding='utf-8') as f:
                    text = f.read()
                chunk_tuples = split_text_into_chunks(text, chunk_size, 50)
                chunks = [c[0] for c in chunk_tuples]
            
            if not chunks:
                print(f"文件内容为空，跳过")
                continue
            
            print(f"分成 {len(chunks)} 个文本块")
            
            # 处理每个块
            file_success = 0
            file_entities = 0
            
            with open(output_path, 'a', encoding='utf-8') as out_f:
                for idx, chunk in enumerate(tqdm(chunks, desc="处理进度", leave=False)):
                    entities = llm_client.recognize_entities(chunk)
                    
                    if entities is not None:
                        sample = create_training_sample(chunk, entities)
                        out_f.write(json.dumps(sample, ensure_ascii=False) + '\n')
                        file_success += 1
                        file_entities += len(entities)
                    
                    # 延迟避免API限流
                    if delay > 0 and idx < len(chunks) - 1:
                        time.sleep(delay)
            
            print(f"完成: {file_success}/{len(chunks)} 块, 识别 {file_entities} 个实体")
            total_success += file_success
            total_entities += file_entities
            
        except Exception as e:
            print(f"处理文件失败: {e}")
            continue
    
    print(f"\n{'='*60}")
    print("全部处理完成！")
    print(f"共处理 {len(files)} 个文件")
    print(f"成功处理 {total_success} 个文本块")
    print(f"共识别 {total_entities} 个实体")
    print(f"训练数据已保存到: {output_path}")
    print('='*60)
    
    return total_success


def main():
    parser = argparse.ArgumentParser(
        description='将Word文档分块，调用大模型进行NER实体识别，生成训练数据集',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例用法:
  # 处理单个Word文档
  python word_to_ner_training.py -i document.docx -o training_data.jsonl

  # 处理单个MD文件
  python word_to_ner_training.py -i document.md -o training_data.jsonl

  # 批量处理目录下所有文档
  python word_to_ner_training.py -i ./测试合同/md合同/ -o training_data.jsonl

  # 指定块大小和延迟
  python word_to_ner_training.py -i doc.docx -o out.jsonl --chunk-size 300 --delay 1.0
        """
    )
    parser.add_argument('--input', '-i', type=str, required=True, 
                        help='输入文件路径（支持 .docx, .doc, .txt）')
    parser.add_argument('--output', '-o', type=str, default='ner_training_data.jsonl', 
                        help='输出JSONL文件路径')
    parser.add_argument('--chunk-size', '-c', type=int, default=500, 
                        help='每个文本块的最大字符数（默认500）')
    parser.add_argument('--delay', '-d', type=float, default=0.5, 
                        help='API请求之间的延迟秒数（默认0.5）')
    parser.add_argument('--workers', '-w', type=int, default=1, 
                        help='并发工作线程数（默认1，顺序处理）')
    
    # API配置参数
    parser.add_argument('--api-base', type=str, default=None, 
                        help='API基础地址（覆盖默认配置）')
    parser.add_argument('--api-key', type=str, default=None, 
                        help='API密钥（覆盖默认配置）')
    parser.add_argument('--model', type=str, default=None, 
                        help='模型名称（覆盖默认配置）')

    args = parser.parse_args()

    # 检查输入文件
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"错误：输入文件不存在: {args.input}")
        return
    
    # 准备LLM配置
    llm_config = LLM_CONFIG.copy()
    if args.api_base:
        llm_config["api_base"] = args.api_base
    if args.api_key:
        llm_config["api_key"] = args.api_key
    if args.model:
        llm_config["model_name"] = args.model
    
    # 判断是文件还是目录
    if input_path.is_dir():
        # 批量处理目录
        process_directory(
            dir_path=args.input,
            output_path=args.output,
            chunk_size=args.chunk_size,
            delay=args.delay,
            llm_config=llm_config
        )
    else:
        # 处理单个文件
        suffix = input_path.suffix.lower()
        
        if suffix in ['.docx', '.doc']:
            process_word_document(
                word_path=args.input,
                output_path=args.output,
                chunk_size=args.chunk_size,
                max_workers=args.workers,
                delay=args.delay,
                llm_config=llm_config
            )
        elif suffix in ['.txt', '.text', '.md']:
            process_text_file(
                text_path=args.input,
                output_path=args.output,
                chunk_size=args.chunk_size,
                delay=args.delay,
                llm_config=llm_config
            )
        else:
            print(f"不支持的文件格式: {suffix}")
            print("支持的格式: .docx, .doc, .txt, .md")


if __name__ == '__main__':
    main()

