# 文档脱敏器 - 负责处理整个文档的脱敏和恢复

import os
import re
import json
import concurrent.futures
import tqdm
from typing import Dict, List, Tuple, Union, Optional, Any

from .data_masker import DataMasker


class DocumentMasker:
    """文档脱敏器 - 负责处理整个文档的脱敏和恢复"""
    def __init__(self, masker: Optional[DataMasker] = None, mapping_file: str = "doc_masking_map.pkl"):
        # 数据脱敏器
        self.masker = masker if masker else DataMasker(mapping_file)
    
    def mask_document(self, content_list: List[Dict[str, Any]], save_mapping: bool = True, num_workers: int = 4, enable_parallel: bool = False, progress_callback: Optional[callable] = None) -> List[Dict[str, Any]]:
        """对文档内容列表进行脱敏处理
        
        参数:
            content_list (List[Dict[str, Any]]): 文档内容列表
            save_mapping (bool): 是否保存映射表，默认为True
            num_workers (int): 并行处理的工作线程数，默认为4
            enable_parallel (bool): 是否启用并行处理，默认为False
            progress_callback (callable): 进度回调函数，接收参数(current, total, stage)
        
        返回:
            List[Dict[str, Any]]: 脱敏后的文档内容列表
        """
        import time
        
        # ===== 子阶段2.1: 文本合并 =====
        merge_start_time = time.time()
        print("  [2.1] 合并文档内容...")
        total_items = len(content_list)
        
        if progress_callback:
            progress_callback(0, total_items, "文本合并")
        
        # 先将所有文本合并进行一次完整扫描，确保同一实体在整个文档中使用相同的映射
        all_text = ""
        for i, item in enumerate(content_list):
            if "text" in item and item["text"]:
                all_text += item["text"] + "\n\n"
            if "title" in item and item["title"]:
                all_text += item["title"] + "\n\n"
            if progress_callback:
                progress_callback(i + 1, total_items, "文本合并")
        
        merge_elapsed = time.time() - merge_start_time
        print(f"  [2.1完成] 文本合并耗时: {merge_elapsed:.2f}秒 | 总字符数: {len(all_text):,}")
        
        # ===== 子阶段2.2: 实体识别（NER模型） =====
        ner_start_time = time.time()
        print(f"  [2.2] 实体识别（NER模型）...")
        
        # 对合并后的文本进行一次扫描，建立映射关系
        if all_text:
            if progress_callback:
                progress_callback(0, 0, "识别敏感实体")
            # 传递进度回调给mask_text，以便在NER模型处理时更新进度
            self.masker.mask_text(all_text, save_mapping=False, progress_callback=progress_callback)
        
        ner_elapsed = time.time() - ner_start_time
        entity_count = len(self.masker.mapping)
        print(f"  [2.2完成] 实体识别耗时: {ner_elapsed:.2f}秒 | 识别实体数: {entity_count}")
        
        # ===== 子阶段3: 脱敏替换 =====
        replace_start_time = time.time()
        print(f"  [3] 执行脱敏替换...")
        if progress_callback:
            progress_callback(0, total_items, "脱敏替换")
        
        # 决定并发策略：
        # 1. 如果内容项数量较多（>5），在内容项级别并发
        # 2. 如果内容项数量较少（<=5），顺序处理内容项
        # 注意：此阶段只是替换已识别的实体，不再调用NER模型，所以可以充分利用并发
        if len(content_list) > 5 and enable_parallel and num_workers > 1:
            # 策略1：内容项级别并发
            # 定义处理单个内容项的函数
            def process_item(item):
                masked_item = item.copy()
                
                # 对文本内容进行脱敏替换（只是字符串替换，启用并发处理实体）
                if "text" in item and item["text"]:
                    # 传递并发参数，让 mask_text 内部可以并发处理实体脱敏
                    masked_item["text"] = self.masker.mask_text(
                        item["text"], 
                        save_mapping=False, 
                        num_workers=max(2, num_workers // 2),  # 使用一半的线程数
                        enable_parallel=enable_parallel
                    )
                
                # 处理其他可能包含文本的字段
                if "title" in item and item["title"]:
                    masked_item["title"] = self.masker.mask_text(
                        item["title"], 
                        save_mapping=False, 
                        num_workers=max(2, num_workers // 2),
                        enable_parallel=enable_parallel
                    )
                
                return masked_item
            
            # 并行处理所有内容项
            masked_content_list = []
            print(f"    策略: 内容项级别并发（{num_workers}个工作线程）")
            
            completed_count = 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=num_workers) as executor:
                # 使用tqdm显示进度
                futures = [executor.submit(process_item, item) for item in content_list]
                for future in tqdm.tqdm(concurrent.futures.as_completed(futures), total=len(futures), desc="    脱敏替换进度"):
                    masked_content_list.append(future.result())
                    completed_count += 1
                    if progress_callback:
                        progress_callback(completed_count, total_items, "脱敏替换")
        else:
            # 策略2：顺序处理内容项，内部并发处理实体脱敏
            masked_content_list = []
            print(f"    策略: 顺序处理内容项，内部并发处理实体脱敏")
            for i, item in enumerate(content_list):
                masked_item = item.copy()
                
                # 更新进度
                if progress_callback:
                    progress_callback(i, total_items, "脱敏替换")
                
                # 对文本内容进行脱敏（内部可以并发处理实体脱敏）
                if "text" in item and item["text"]:
                    masked_item["text"] = self.masker.mask_text(
                        item["text"], 
                        save_mapping=False, 
                        num_workers=num_workers,
                        enable_parallel=enable_parallel
                    )
                
                # 处理其他可能包含文本的字段
                if "title" in item and item["title"]:
                    masked_item["title"] = self.masker.mask_text(
                        item["title"], 
                        save_mapping=False,
                        num_workers=num_workers,
                        enable_parallel=enable_parallel
                    )
                
                masked_content_list.append(masked_item)
                
                # 完成后更新进度
                if progress_callback:
                    progress_callback(i + 1, total_items, "脱敏替换")
        
        replace_elapsed = time.time() - replace_start_time
        print(f"  [3完成] 脱敏替换耗时: {replace_elapsed:.2f}秒")
        
        # 保存映射表
        if save_mapping:
            save_start_time = time.time()
            self.masker._save_mapping()
            save_elapsed = time.time() - save_start_time
            print(f"  [映射表保存] 耗时: {save_elapsed:.2f}秒")
        
        return masked_content_list
    
    def unmask_document(self, masked_content_list: List[Dict[str, Any]], num_workers: int = 4, enable_parallel: bool = False) -> List[Dict[str, Any]]:
        """恢复脱敏后的文档内容列表
        
        参数:
            masked_content_list (List[Dict[str, Any]]): 脱敏后的文档内容列表
            num_workers (int): 并行处理的工作线程数，默认为4
            enable_parallel (bool): 是否启用并行处理，默认为False
        
        返回:
            List[Dict[str, Any]]: 恢复后的文档内容列表
        """
        # 如果内容列表项数量足够多且启用了并行处理，使用并行处理
        if len(masked_content_list) > 5 and num_workers > 1 and enable_parallel:
            # 定义处理单个内容项的函数
            def process_item(item):
                unmasked_item = item.copy()
                
                # 恢复文本内容
                if "text" in item and item["text"]:
                    unmasked_item["text"] = self.masker.unmask_text(item["text"], num_workers=1, enable_parallel=False)
                
                # 恢复其他可能包含文本的字段
                if "title" in item and item["title"]:
                    unmasked_item["title"] = self.masker.unmask_text(item["title"], num_workers=1, enable_parallel=False)
                
                return unmasked_item
            
            # 并行处理所有内容项
            unmasked_content_list = []
            print(f"恢复文档内容: 共{len(masked_content_list)}个内容项，使用{num_workers}个工作线程并行处理...")
            
            with concurrent.futures.ThreadPoolExecutor(max_workers=num_workers) as executor:
                # 使用tqdm显示进度
                futures = [executor.submit(process_item, item) for item in masked_content_list]
                for future in tqdm.tqdm(concurrent.futures.as_completed(futures), total=len(futures), desc="内容项恢复进度"):
                    unmasked_content_list.append(future.result())
        else:
            # 内容项数量较少，直接顺序处理
            unmasked_content_list = []
            for item in masked_content_list:
                unmasked_item = item.copy()
                
                # 恢复文本内容
                if "text" in item and item["text"]:
                    unmasked_item["text"] = self.masker.unmask_text(item["text"])
                
                # 恢复其他可能包含文本的字段
                if "title" in item and item["title"]:
                    unmasked_item["title"] = self.masker.unmask_text(item["title"])
                
                unmasked_content_list.append(unmasked_item)
        
        return unmasked_content_list
    
    def mask_markdown(self, markdown_content: str, save_mapping: bool = True, num_workers: int = 4, enable_parallel: bool = False) -> str:
        """对Markdown文本进行脱敏处理
        
        参数:
            markdown_content (str): 待脱敏的Markdown文本
            save_mapping (bool): 是否保存映射表，默认为True
            num_workers (int): 并行处理的工作线程数，默认为4
            enable_parallel (bool): 是否启用并行处理，默认为False
        
        返回:
            str: 脱敏后的Markdown文本
        """
        # 使用正则表达式匹配Markdown文本中的段落
        paragraphs = re.split(r'(\n\n|\r\n\r\n)', markdown_content)
        
        # 筛选出需要处理的段落（非空行和分隔符）
        paragraphs_to_process = []
        paragraph_indices = []
        
        for i, paragraph in enumerate(paragraphs):
            if not paragraph.strip() or re.match(r'(\n\n|\r\n\r\n)', paragraph):
                # 空行或分隔符，不需要处理
                continue
            else:
                # 需要处理的段落
                paragraphs_to_process.append(paragraph)
                paragraph_indices.append(i)
        
        # 第一遍扫描：收集所有实体并建立映射关系
        print("第一遍扫描：收集所有实体并建立映射关系...")
        
        # 先对整个Markdown内容进行一次完整扫描，确保同一实体在整个文档中使用相同的映射
        # 使用并发处理以加快扫描速度
        self.masker.mask_text(
            markdown_content, 
            save_mapping=False,
            num_workers=num_workers,
            enable_parallel=enable_parallel
        )
        
        # 第二遍：使用已建立的映射关系进行实际替换
        print("第二遍：使用已建立的映射关系进行实际替换...")
        
        # 决定并发策略：
        # 1. 如果段落数量较多（>5），在段落级别并发
        # 2. 如果段落数量较少（<=5），顺序处理段落，但每个段落内部可以并发处理文本块
        if len(paragraphs_to_process) > 5 and enable_parallel and num_workers > 1:
            # 策略1：段落级别并发
            # 定义处理单个段落的函数
            def process_paragraph(paragraph):
                return self.masker.mask_text(paragraph, save_mapping=False, num_workers=1, enable_parallel=False)
            
            # 并行处理所有段落
            masked_paragraphs_processed = []
            print(f"处理Markdown文档: 共{len(paragraphs_to_process)}个段落，使用{num_workers}个工作线程在段落级别并行处理...")
            
            with concurrent.futures.ThreadPoolExecutor(max_workers=num_workers) as executor:
                # 使用tqdm显示进度
                futures = [executor.submit(process_paragraph, p) for p in paragraphs_to_process]
                for future in tqdm.tqdm(concurrent.futures.as_completed(futures), total=len(futures), desc="段落脱敏进度"):
                    masked_paragraphs_processed.append(future.result())
            
            # 将处理结果放回原来的位置
            result_paragraphs = paragraphs.copy()
            for idx, masked_paragraph in zip(paragraph_indices, masked_paragraphs_processed):
                result_paragraphs[idx] = masked_paragraph
            
            # 合并脱敏后的段落
            masked_markdown = ''.join(result_paragraphs)
        else:
            # 策略2：顺序处理段落，但每个段落内部可以并发处理文本块
            masked_paragraphs = []
            print(f"处理Markdown文档: 共{len(paragraphs_to_process)}个段落，顺序处理段落，内部并发处理文本块...")
            for paragraph in paragraphs:
                # 如果是空行或分隔符，直接添加
                if not paragraph.strip() or re.match(r'(\n\n|\r\n\r\n)', paragraph):
                    masked_paragraphs.append(paragraph)
                    continue
                
                # 对段落文本进行脱敏（内部可以并发处理文本块）
                masked_paragraph = self.masker.mask_text(
                    paragraph, 
                    save_mapping=False,
                    num_workers=num_workers,
                    enable_parallel=enable_parallel
                )
                masked_paragraphs.append(masked_paragraph)
            
            # 合并脱敏后的段落
            masked_markdown = ''.join(masked_paragraphs)
        
        # 保存映射表
        if save_mapping:
            self.masker._save_mapping()
        
        return masked_markdown
    
    def unmask_markdown(self, masked_markdown: str, num_workers: int = 4, enable_parallel: bool = False) -> str:
        """恢复脱敏后的Markdown文本
        
        参数:
            masked_markdown (str): 脱敏后的Markdown文本
            num_workers (int): 并行处理的工作线程数，默认为4
            enable_parallel (bool): 是否启用并行处理，默认为False
        
        返回:
            str: 恢复后的Markdown文本
        """
        # 使用正则表达式匹配Markdown文本中的段落
        paragraphs = re.split(r'(\n\n|\r\n\r\n)', masked_markdown)
        
        # 筛选出需要处理的段落（非空行和分隔符）
        paragraphs_to_process = []
        paragraph_indices = []
        
        for i, paragraph in enumerate(paragraphs):
            if not paragraph.strip() or re.match(r'(\n\n|\r\n\r\n)', paragraph):
                # 空行或分隔符，不需要处理
                continue
            else:
                # 需要处理的段落
                paragraphs_to_process.append(paragraph)
                paragraph_indices.append(i)
        
        # 如果段落数量足够多且启用了并行处理，使用并行处理
        if len(paragraphs_to_process) > 5 and enable_parallel:
            # 定义处理单个段落的函数
            def process_paragraph(paragraph):
                return self.masker.unmask_text(paragraph, num_workers=1, enable_parallel=False)
            
            # 并行处理所有段落
            unmasked_paragraphs_processed = []
            print(f"恢复Markdown文档: 共{len(paragraphs_to_process)}个段落，使用{num_workers}个工作线程并行处理...")
            
            with concurrent.futures.ThreadPoolExecutor(max_workers=num_workers) as executor:
                # 使用tqdm显示进度
                futures = [executor.submit(process_paragraph, p) for p in paragraphs_to_process]
                for future in tqdm.tqdm(concurrent.futures.as_completed(futures), total=len(futures), desc="段落恢复进度"):
                    unmasked_paragraphs_processed.append(future.result())
            
            # 将处理结果放回原来的位置
            result_paragraphs = paragraphs.copy()
            for idx, unmasked_paragraph in zip(paragraph_indices, unmasked_paragraphs_processed):
                result_paragraphs[idx] = unmasked_paragraph
            
            # 合并恢复后的段落
            unmasked_markdown = ''.join(result_paragraphs)
        else:
            # 段落数量较少，直接顺序处理
            unmasked_paragraphs = []
            for paragraph in paragraphs:
                # 如果是空行或分隔符，直接添加
                if not paragraph.strip() or re.match(r'(\n\n|\r\n\r\n)', paragraph):
                    unmasked_paragraphs.append(paragraph)
                    continue
                
                # 恢复段落文本
                unmasked_paragraph = self.masker.unmask_text(paragraph)
                unmasked_paragraphs.append(unmasked_paragraph)
            
            # 合并恢复后的段落
            unmasked_markdown = ''.join(unmasked_paragraphs)
        
        return unmasked_markdown
    
    def process_document_file(self, file_path: str, mask: bool, output_dir: str = "./output", save_mapping: bool = True, enable_parallel: bool = False, num_workers: int = 4, progress_callback: Optional[callable] = None) -> Tuple[str, str]:
        """处理文档文件，支持脱敏和恢复
        
        参数:
            file_path (str): 文档文件路径
            mask (bool): True表示脱敏，False表示恢复
            output_dir (str): 输出目录，默认为"./output"
            save_mapping (bool): 是否保存映射表，默认为True
            enable_parallel (bool): 是否启用并行处理，默认为False
            num_workers (int): 并行处理的工作线程数，默认为4
            progress_callback (callable): 进度回调函数，接收参数(current, total, stage)
        
        返回:
            Tuple[str, str]: (处理后的Markdown内容, 内容列表文件路径)
        """
        import time
        
        # 记录总体开始时间
        total_start_time = time.time()
        
        # 确保输出目录存在
        os.makedirs(output_dir, exist_ok=True)
        
        # 获取文件名（不含扩展名）
        file_name = os.path.splitext(os.path.basename(file_path))[0]
        
        # 根据操作类型确定输出文件名
        operation = "masked" if mask else "unmasked"
        md_output_path = os.path.join(output_dir, f"{file_name}_{operation}.md")
        content_list_output_path = os.path.join(output_dir, f"{file_name}_{operation}_content_list.json")
        
        # 读取文件内容
        # 获取文件扩展名
        _, file_extension = os.path.splitext(file_path)
        # 去掉扩展名前的点号并转为小写
        file_extension = file_extension[1:].lower() if file_extension else ""
        
        # 根据文件类型选择不同的处理方式
        print(f"\n{'='*60}")
        print(f"[INFO] 开始处理文件: {os.path.basename(file_path)}")
        print(f"[INFO] 文件类型: {file_extension.upper()}")
        print(f"[INFO] 操作模式: {'脱敏' if mask else '恢复'}")
        print(f"[INFO] 并发处理: {'启用' if enable_parallel else '禁用'} (工作线程: {num_workers})")
        print(f"{'='*60}\n")
        
        # ========== 阶段1: 文件读取与转换 ==========
        read_start_time = time.time()
        print(f"[阶段1/4] 文件读取与转换...")
        
        if progress_callback:
            progress_callback(0, 1, "文件读取与转换")
        
        # 对于简单的文本文件，直接读取内容，避免导入magic_pdf
        if file_extension in ['txt', 'md']:
            try:
                # 尝试多种编码读取文本文件
                text_content = None
                encodings = ['utf-8', 'gbk', 'gb2312', 'gb18030', 'latin-1', 'cp1252']
                
                for encoding in encodings:
                    try:
                        with open(file_path, 'r', encoding=encoding) as f:
                            text_content = f.read()
                        break
                    except UnicodeDecodeError:
                        continue
                
                # 如果所有编码都失败，使用二进制模式读取
                if text_content is None:
                    with open(file_path, 'rb') as f:
                        binary_content = f.read()
                    # 使用 errors='replace' 替换无法解码的字符
                    text_content = binary_content.decode('utf-8', errors='replace')
                
                # 构造简单的content_list格式
                content_list = [{"type": "text", "text": text_content}]
                md_content = text_content
            except Exception as read_error:
                print(f"[ERROR] 读取文本文件失败: {str(read_error)}")
                import traceback
                traceback.print_exc()
                raise
        else:
            # 对于PDF、Word等复杂文档，使用document_to_markdown
            try:
                from doc_preprocess.pdf2md import document_to_markdown
            except Exception as import_error:
                import sys
                current_version = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
                print(f"[ERROR] 导入 document_to_markdown 失败!")
                print(f"[ERROR] 当前 Python 版本: {current_version}")
                print(f"[ERROR] 错误信息: {str(import_error)}")
                import traceback
                traceback.print_exc()
                
                # 检查实际的 Python 版本
                if sys.version_info < (3, 10):
                    raise TypeError(
                        f"处理 {file_extension} 文件需要 Python 3.10 或更高版本。\n"
                        f"当前使用的是 Python {current_version}。\n"
                        f"建议：\n"
                        f"1. 升级到 Python 3.10+\n"
                        f"2. 或者使用文本文件（.txt, .md）进行测试"
                    )
                else:
                    # 如果版本满足要求但导入失败，说明是依赖问题
                    raise ImportError(
                        f"导入 PDF 处理模块失败（当前 Python {current_version}）。\n"
                        f"错误原因: {str(import_error)}\n"
                        f"建议：\n"
                        f"1. 检查是否安装了所有依赖: pip install -r requirements.txt\n"
                        f"2. 特别检查 magic-pdf 相关依赖是否正确安装\n"
                        f"3. 查看上方的详细错误信息"
                    )
            
            # 使用document_to_markdown处理文档
            try:
                md_content, content_list = document_to_markdown(file_path)
            except Exception as convert_error:
                print(f"[ERROR] document_to_markdown 调用失败: {str(convert_error)}")
                import traceback
                traceback.print_exc()
                raise
        
        read_elapsed = time.time() - read_start_time
        content_size = len(md_content) if md_content else 0
        print(f"[阶段1完成] 耗时: {read_elapsed:.2f}秒 | 内容大小: {content_size:,}字符 | 内容项: {len(content_list)}")
        print()
        
        if progress_callback:
            progress_callback(1, 1, "文件读取与转换")
        
        # 根据操作类型进行脱敏或恢复处理
        if mask:
            # ========== 阶段2-3: 脱敏处理（包含实体识别和脱敏替换）==========
            mask_start_time = time.time()
            print(f"[阶段2-3/4] 脱敏处理（实体识别 + 脱敏替换）...")
            
            processed_content_list = self.mask_document(content_list, save_mapping, num_workers, enable_parallel, progress_callback)
            
            mask_elapsed = time.time() - mask_start_time
            print(f"[阶段2-3完成] 脱敏处理总耗时: {mask_elapsed:.2f}秒")
            print()
            
            # 将脱敏后的内容转换为Markdown格式
            convert_start_time = time.time()
            print(f"[阶段4/4] 生成输出文件...")
            
            if progress_callback:
                progress_callback(0, len(processed_content_list), "生成输出文件")
            
            md_content = ""
            total_items = len(processed_content_list)
            for i, item in enumerate(processed_content_list):
                if progress_callback:
                    progress_callback(i + 1, total_items, "生成输出文件")
                if item.get("type") == "title":
                    md_content += f"# {item.get('title', '')}\n\n"
                else:
                    md_content += f"{item.get('text', '')}\n\n"
        else:
            # ========== 恢复处理 ==========
            unmask_start_time = time.time()
            print(f"[阶段2-3/4] 恢复处理...")
            
            # 先读取脱敏后的内容列表文件
            masked_content_list_path = os.path.join(output_dir, f"{file_name}_masked_content_list.json")
            if os.path.exists(masked_content_list_path):
                with open(masked_content_list_path, 'r', encoding='utf-8') as f:
                    masked_content_list = json.load(f)
                # 恢复处理
                processed_content_list = self.unmask_document(masked_content_list, num_workers, enable_parallel)
            else:
                # 如果找不到脱敏后的内容列表文件，直接处理原始内容
                processed_content_list = self.unmask_document(content_list, num_workers, enable_parallel)
            
            unmask_elapsed = time.time() - unmask_start_time
            print(f"[阶段2-3完成] 恢复处理耗时: {unmask_elapsed:.2f}秒")
            print()
            
            # 将恢复后的内容转换为Markdown格式
            convert_start_time = time.time()
            print(f"[阶段4/4] 生成输出文件...")
            
            md_content = ""
            for item in processed_content_list:
                if item.get("type") == "title":
                    md_content += f"# {item.get('title', '')}\n\n"
                else:
                    md_content += f"{item.get('text', '')}\n\n"
        
        # 保存处理后的Markdown内容
        with open(md_output_path, 'w', encoding='utf-8') as f:
            f.write(md_content)
        
        # 保存处理后的内容列表
        with open(content_list_output_path, 'w', encoding='utf-8') as f:
            json.dump(processed_content_list, f, ensure_ascii=False, indent=2)
        
        convert_elapsed = time.time() - convert_start_time
        print(f"[阶段4完成] 文件保存耗时: {convert_elapsed:.2f}秒")
        print()
        
        # 总结
        total_elapsed = time.time() - total_start_time
        print(f"{'='*60}")
        print(f"[完成] 文件处理完成: {os.path.basename(file_path)}")
        print(f"[总耗时] {total_elapsed:.2f}秒")
        print(f"[输出文件] {os.path.basename(md_output_path)}")
        print(f"{'='*60}\n")
        
        return md_content, content_list_output_path