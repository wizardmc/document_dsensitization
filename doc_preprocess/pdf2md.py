import os
import shutil
import subprocess
import json

from magic_pdf.data.data_reader_writer import FileBasedDataWriter, FileBasedDataReader
from magic_pdf.data.dataset import PymuDocDataset
from magic_pdf.model.doc_analyze_by_custom_model import doc_analyze
from magic_pdf.config.enums import SupportedPdfParseMethod
from magic_pdf.data.read_api import read_local_office
from magic_pdf.utils.office_to_pdf import ConvertToPdfError


def get_output_base_dir():
    """获取输出基础目录，确保在可写位置"""
    import sys
    import tempfile
    
    # 如果是打包后的应用，使用用户目录
    if getattr(sys, 'frozen', False):
        # 打包后的应用，使用用户文档目录
        home_dir = os.path.expanduser('~')
        output_base = os.path.join(home_dir, 'Documents', 'DocumentMasker', 'output')
    else:
        # 开发环境，使用当前目录
        output_base = os.path.abspath('output')
    
    os.makedirs(output_base, exist_ok=True)
    return output_base


def pdf_to_markdown(pdf_file_path, use_ocr=False):
    """
    将PDF文件转换为Markdown格式
    
    参数:
        pdf_file_path (str): PDF文件路径
        use_ocr (bool): 是否使用OCR识别（默认False，使用简单文本提取）
    
    返回:
        tuple: (markdown内容, 内容列表)
    """
    try:
        import fitz  # PyMuPDF
    except ImportError:
        raise ImportError(
            "处理 PDF 文件需要安装 PyMuPDF 库。\n"
            "请运行: pip install PyMuPDF"
        )
    
    # 打开PDF文件
    doc = fitz.open(pdf_file_path)
    
    # 检查是否需要OCR（扫描版PDF）
    if use_ocr:
        # 使用OCR处理扫描版PDF
        return pdf_to_markdown_with_ocr(pdf_file_path, doc)
    
    md_content = ""
    content_list = []
    
    # 遍历每一页
    for page_num in range(len(doc)):
        page = doc[page_num]
        
        # 提取文本
        text = page.get_text()
        
        if text.strip():
            # 添加到markdown内容
            md_content += text + "\n\n"
            
            # 添加到内容列表
            content_list.append({
                "type": "text",
                "text": text,
                "page": page_num + 1
            })
    
    doc.close()
    
    return md_content, content_list


def pdf_to_markdown_with_ocr(pdf_file_path, doc=None, enable_parallel=None, num_workers=None):
    """
    使用OCR识别将扫描版PDF转换为Markdown格式（调用远程模型，支持并发）
    
    参数:
        pdf_file_path (str): PDF文件路径
        doc: PyMuPDF文档对象（可选，如果已打开）
        enable_parallel (bool): 是否启用并发处理，None表示从配置文件读取
        num_workers (int): 并发工作线程数，None表示从配置文件读取
    
    返回:
        tuple: (markdown内容, 内容列表)
    """
    try:
        import fitz  # PyMuPDF
        from PIL import Image
        import io
        import base64
        import concurrent.futures
        from tqdm import tqdm
    except ImportError:
        raise ImportError(
            "处理 PDF 文件需要安装 PyMuPDF 和 Pillow 库。\n"
            "请运行: pip install PyMuPDF Pillow tqdm"
        )
    
    # 导入远程模型配置
    try:
        from Data_Masking.remote_ner_model import load_config
        from openai import OpenAI
    except ImportError:
        raise ImportError(
            "OCR识别需要远程模型支持。\n"
            "请确保已正确配置远程模型。"
        )
    
    import time
    
    # 如果没有传入doc对象，则打开PDF
    should_close = False
    if doc is None:
        doc = fitz.open(pdf_file_path)
        should_close = True
    
    total_pages = len(doc)
    ocr_total_start = time.time()
    print(f"\n[OCR] 开始使用远程模型进行OCR识别")
    print(f"[OCR] 总页数: {total_pages} 页")
    
    # 加载配置
    try:
        config = load_config()
        ocr_config = config.get('ocr_config', {})
        
        # 优先使用ocr_model_config，如果不存在则使用model_config
        ocr_model_config = config.get('ocr_model_config')
        if ocr_model_config:
            print(f"[OCR] 使用独立的OCR模型配置")
            api_base = ocr_model_config.get('api_base', 'http://localhost:8000/v1')
            api_key = ocr_model_config.get('api_key', 'dummy-key')
            model_name = ocr_model_config.get('model_name', 'qwen-vl-max')
            timeout = ocr_model_config.get('timeout', 120)
        else:
            print(f"[OCR] 使用通用模型配置")
            model_config = config.get('model_config', {})
            api_base = model_config.get('api_base', 'http://localhost:8000/v1')
            api_key = model_config.get('api_key', 'dummy-key')
            model_name = model_config.get('model_name', 'qwen-vl-max')
            timeout = model_config.get('timeout', 120)
            
            # 如果配置的是文本模型，尝试切换到视觉模型
            if 'qwen' in model_name.lower() and 'vl' not in model_name.lower():
                model_name = 'qwen-vl-max'
                print(f"[OCR] 检测到文本模型，自动切换到视觉模型: {model_name}")
        
        # 从配置文件读取并发设置（如果未指定）
        if enable_parallel is None:
            enable_parallel = ocr_config.get('enable_parallel', True)
        if num_workers is None:
            num_workers = ocr_config.get('num_workers', 4)
        
        print(f"[OCR] 远程模型初始化成功")
        print(f"[OCR] API地址: {api_base}")
        print(f"[OCR] 模型名称: {model_name}")
        print(f"[OCR] 并发处理: {'启用' if enable_parallel else '禁用'}")
        if enable_parallel:
            print(f"[OCR] 工作线程数: {num_workers}")
    except Exception as e:
        print(f"[OCR] 远程模型初始化失败: {e}")
        if should_close:
            doc.close()
        raise
    
    # 第一步：提取所有页面的文本和图像数据
    extract_start = time.time()
    print(f"[OCR] 步骤1/3: 提取页面数据...")
    pages_data = []
    for page_num in range(total_pages):
        page = doc[page_num]
        text = page.get_text()
        
        page_info = {
            'page_num': page_num,
            'text': text,
            'need_ocr': not (text.strip() and len(text.strip()) > 50)
        }
        
        # 如果需要OCR，提取图像数据
        if page_info['need_ocr']:
            try:
                pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
                img_data = pix.tobytes("png")
                img_base64 = base64.b64encode(img_data).decode('utf-8')
                page_info['img_base64'] = img_base64
            except Exception as e:
                print(f"[OCR] 第 {page_num + 1} 页图像提取失败: {e}")
                page_info['need_ocr'] = False
        
        pages_data.append(page_info)
    
    extract_elapsed = time.time() - extract_start
    
    # 统计需要OCR的页面数
    ocr_pages = [p for p in pages_data if p['need_ocr']]
    text_pages = [p for p in pages_data if not p['need_ocr']]
    
    print(f"[OCR] 步骤1完成 - 耗时: {extract_elapsed:.2f}秒")
    print(f"[OCR]   文本页面: {len(text_pages)} 页（直接提取）")
    print(f"[OCR]   扫描页面: {len(ocr_pages)} 页（需要OCR识别）")
    
    # 定义OCR处理函数
    def process_ocr_page(page_info):
        """处理单个需要OCR的页面"""
        page_num = page_info['page_num']
        img_base64 = page_info['img_base64']
        
        try:
            # 创建独立的客户端实例（线程安全）
            client = OpenAI(
                base_url=api_base,
                api_key=api_key,
                timeout=timeout
            )
            
            # 构建OCR提示词
            messages = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/png;base64,{img_base64}"
                            }
                        },
                        {
                            "type": "text",
                            "text": "请识别图片中的所有文字内容，按照原文的顺序和格式输出。只输出识别的文字，不要添加任何解释或说明。"
                        }
                    ]
                }
            ]
            
            # 调用远程模型进行OCR识别
            response = client.chat.completions.create(
                model=model_name,
                messages=messages,
                temperature=0.1,
                max_tokens=4096
            )
            
            page_text = response.choices[0].message.content
            
            return {
                'page_num': page_num,
                'text': page_text,
                'success': True,
                'ocr': True
            }
            
        except Exception as e:
            print(f"[OCR] 第 {page_num + 1} 页OCR识别失败: {e}")
            return {
                'page_num': page_num,
                'text': '',
                'success': False,
                'error': str(e),
                'ocr': True
            }
    
    # 第二步：处理需要OCR的页面
    ocr_results = {}
    
    if ocr_pages:
        ocr_process_start = time.time()
        print(f"[OCR] 步骤2/3: OCR识别（{'并发' if enable_parallel else '顺序'}处理）...")
        
        if enable_parallel and len(ocr_pages) > 1:
            # 并发处理
            with concurrent.futures.ThreadPoolExecutor(max_workers=num_workers) as executor:
                futures = {executor.submit(process_ocr_page, page_info): page_info for page_info in ocr_pages}
                
                # 使用tqdm显示进度
                with tqdm(total=len(ocr_pages), desc="  OCR识别进度") as pbar:
                    for future in concurrent.futures.as_completed(futures):
                        result = future.result()
                        ocr_results[result['page_num']] = result
                        pbar.update(1)
        else:
            # 顺序处理
            for page_info in tqdm(ocr_pages, desc="  OCR识别进度"):
                result = process_ocr_page(page_info)
                ocr_results[result['page_num']] = result
        
        ocr_process_elapsed = time.time() - ocr_process_start
        ocr_success = sum(1 for r in ocr_results.values() if r['success'])
        ocr_failed = len(ocr_results) - ocr_success
        avg_time_per_page = ocr_process_elapsed / len(ocr_pages) if ocr_pages else 0
        
        print(f"[OCR] 步骤2完成 - 耗时: {ocr_process_elapsed:.2f}秒")
        print(f"[OCR]   成功: {ocr_success} 页")
        print(f"[OCR]   失败: {ocr_failed} 页")
        print(f"[OCR]   平均: {avg_time_per_page:.2f}秒/页")
    
    # 第三步：合并所有页面的结果
    merge_start = time.time()
    print(f"[OCR] 步骤3/3: 合并结果...")
    content_list = []
    
    for page_info in pages_data:
        page_num = page_info['page_num']
        
        if page_info['need_ocr']:
            # 使用OCR结果
            if page_num in ocr_results and ocr_results[page_num]['success']:
                result = ocr_results[page_num]
                if result['text'].strip():
                    content_list.append({
                        "type": "text",
                        "text": result['text'],
                        "page": page_num + 1,
                        "ocr": True
                    })
        else:
            # 使用直接提取的文本
            if page_info['text'].strip():
                content_list.append({
                    "type": "text",
                    "text": page_info['text'],
                    "page": page_num + 1
                })
    
    # 按页码排序
    content_list.sort(key=lambda x: x['page'])
    
    # 生成markdown内容
    md_content = ""
    for item in content_list:
        md_content += item['text'] + "\n\n"
    
    if should_close:
        doc.close()
    
    merge_elapsed = time.time() - merge_start
    ocr_total_elapsed = time.time() - ocr_total_start
    
    # 统计结果
    ocr_success = sum(1 for r in ocr_results.values() if r['success'])
    ocr_failed = len(ocr_results) - ocr_success
    
    print(f"[OCR] 步骤3完成 - 耗时: {merge_elapsed:.2f}秒")
    print(f"\n[OCR] OCR识别总结:")
    print(f"[OCR]   总耗时: {ocr_total_elapsed:.2f}秒")
    print(f"[OCR]   文本页面: {len(text_pages)} 页")
    print(f"[OCR]   OCR成功: {ocr_success} 页")
    print(f"[OCR]   OCR失败: {ocr_failed} 页")
    print(f"[OCR]   内容项: {len(content_list)} 个")
    print(f"[OCR]   字符数: {len(md_content):,}\n")
    
    return md_content, content_list


def docx_to_markdown_simple(docx_file_path):
    """
    使用 python-docx 直接读取 .docx 文件（不需要 LibreOffice）
    
    参数:
        docx_file_path (str): docx文件路径
    
    返回:
        tuple: (markdown内容, 内容列表)
    """
    try:
        from docx import Document
    except ImportError:
        raise ImportError(
            "处理 .docx 文件需要安装 python-docx 库。\n"
            "请运行: pip install python-docx"
        )
    
    doc = Document(docx_file_path)
    
    md_lines = []
    content_list = []
    
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        
        # 检测标题样式
        if para.style.name.startswith('Heading'):
            try:
                level = int(para.style.name.replace('Heading ', ''))
                md_lines.append('#' * level + ' ' + text)
                content_list.append({"type": "title", "title": text, "level": level})
            except ValueError:
                md_lines.append(text)
                content_list.append({"type": "text", "text": text})
        else:
            md_lines.append(text)
            content_list.append({"type": "text", "text": text})
        
        md_lines.append('')  # 空行分隔
    
    md_content = '\n'.join(md_lines)
    return md_content, content_list


def office_to_markdown(office_file_path):
    """
    将Office文档转换为Markdown格式
    
    参数:
        office_file_path (str): Office文档路径
    
    返回:
        tuple: (markdown内容, 内容列表)
    """
    import sys
    
    # 获取文件扩展名
    _, ext = os.path.splitext(office_file_path)
    ext = ext.lower()
    
    # 对于 .docx 文件，优先尝试使用 python-docx（不需要 LibreOffice）
    if ext == '.docx':
        try:
            print("[DEBUG] 尝试使用 python-docx 处理 .docx 文件...")
            return docx_to_markdown_simple(office_file_path)
        except ImportError:
            print("[DEBUG] python-docx 未安装，尝试使用 LibreOffice...")
        except Exception as e:
            print(f"[DEBUG] python-docx 处理失败: {e}，尝试使用 LibreOffice...")
    
    # 检查soffice命令是否存在
    soffice_path = shutil.which('soffice')
    
    # macOS 上 LibreOffice 可能安装在 /Applications 目录
    if not soffice_path and sys.platform == 'darwin':
        # 检查常见的 macOS LibreOffice 安装路径
        macos_paths = [
            '/Applications/LibreOffice.app/Contents/MacOS/soffice',
            os.path.expanduser('~/Applications/LibreOffice.app/Contents/MacOS/soffice'),
        ]
        for path in macos_paths:
            if os.path.exists(path):
                soffice_path = path
                # 添加到 PATH
                os.environ['PATH'] = os.path.dirname(path) + ':' + os.environ.get('PATH', '')
                break
    
    if not soffice_path:
        # 如果是 .docx 文件，提供更友好的错误信息
        if ext == '.docx':
            raise FileNotFoundError(
                "处理 .docx 文件失败。\n\n"
                "解决方案（任选其一）：\n"
                "1. 安装 python-docx: pip install python-docx\n"
                "2. 安装 LibreOffice: brew install --cask libreoffice\n\n"
                "安装后请重启应用程序。"
            )
        else:
            raise FileNotFoundError(
                f"处理 {ext} 文件需要安装 LibreOffice。\n\n"
                "安装方法：\n"
                "• macOS: brew install --cask libreoffice\n"
                "• 或从官网下载: https://www.libreoffice.org/download/\n\n"
                "安装后请重启应用程序。"
            )
    
    name_without_suff = office_file_path.split(".")[0]
    
    # 准备环境 - 使用可写目录
    output_base = get_output_base_dir()
    local_image_dir = os.path.join(output_base, "images")
    local_md_dir = output_base
    image_dir = str(os.path.basename(local_image_dir))
    
    os.makedirs(local_image_dir, exist_ok=True)
    
    image_writer, md_writer = FileBasedDataWriter(local_image_dir), FileBasedDataWriter(
        local_md_dir
    )
    
    try:
        # 处理
        ## 创建数据集实例
        ds = read_local_office(office_file_path)[0]
        
        ## 推理和管道
        pipe_result = ds.apply(doc_analyze, ocr=True).pipe_txt_mode(image_writer)
        
        ### 获取markdown内容
        md_content = pipe_result.get_markdown(image_dir)
        
        ### 获取内容列表内容
        content_list_content = pipe_result.get_content_list(image_dir)
        
        return md_content, content_list_content
    except ConvertToPdfError as e:
        raise ConvertToPdfError(f"Office文档转换失败: {str(e)}")
    except Exception as e:
        raise Exception(f"处理Office文档时出错: {str(e)}")


def document_to_markdown(file_path):
    """
    自动判断文档类型并转换为Markdown格式
    
    参数:
        file_path (str): 文档路径
    
    返回:
        tuple: (markdown内容, 内容列表)
    """
    # 获取文件扩展名
    import os
    print(f"[DEBUG] 处理文件: {file_path}")
    # 使用os.path模块正确提取文件扩展名
    _, file_extension = os.path.splitext(file_path)
    # 去掉扩展名前的点号并转为小写
    file_extension = file_extension[1:].lower() if file_extension else ""
    print(f"[DEBUG] 提取的文件扩展名: '{file_extension}'")
    
    # 尝试从文件名中推断文件类型
    if not file_extension:
        # 如果无法从文件名中提取扩展名，尝试通过文件内容或其他方式判断
        print(f"[DEBUG] 无法从文件名中提取扩展名，尝试通过文件内容判断")
        # 这里可以添加更复杂的文件类型检测逻辑
        # 暂时使用一个简单的方法：检查文件名中是否包含已知扩展名的字符串
        filename = os.path.basename(file_path).lower()
        for ext in ["pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "txt", "md"]:
            if ext in filename:
                file_extension = ext
                print(f"[DEBUG] 从文件名中推断文件类型为: {file_extension}")
                break
    
    # 根据扩展名选择处理方法
    print(f"[DEBUG] 开始根据扩展名选择处理方法...")
    if file_extension == "pdf":
        print(f"[DEBUG] 识别为PDF文件，检测是否需要OCR")
        # 检测PDF是否需要OCR（扫描版）
        try:
            import fitz
            doc = fitz.open(file_path)
            
            # 简单检测：检查前几页是否有文本
            need_ocr = True
            check_pages = min(3, len(doc))  # 检查前3页
            
            for page_num in range(check_pages):
                page = doc[page_num]
                text = page.get_text()
                if text.strip() and len(text.strip()) > 50:  # 如果有足够的文本
                    need_ocr = False
                    break
            
            doc.close()
            
            if need_ocr:
                print(f"[DEBUG] PDF为扫描版，使用OCR识别")
                return pdf_to_markdown(file_path, use_ocr=True)
            else:
                print(f"[DEBUG] PDF有文本层，使用简单提取")
                return pdf_to_markdown(file_path, use_ocr=False)
        except Exception as e:
            print(f"[DEBUG] PDF检测失败: {e}，使用简单提取")
            return pdf_to_markdown(file_path, use_ocr=False)
    elif file_extension in ["doc", "docx", "ppt", "pptx", "xls", "xlsx"]:
        print(f"[DEBUG] 识别为Office文件，调用office_to_markdown")
        return office_to_markdown(file_path)
    elif file_extension in ["txt", "md"]:
        print(f"[DEBUG] 识别为文本文件，直接读取内容")
        # 尝试使用不同的编码读取文本文件内容
        encodings = ['utf-8', 'gbk', 'gb2312', 'latin-1']
        content = None
        
        for encoding in encodings:
            try:
                print(f"[DEBUG] 尝试使用 {encoding} 编码读取文件")
                with open(file_path, 'r', encoding=encoding) as f:
                    content = f.read()
                print(f"[DEBUG] 使用 {encoding} 编码成功读取文件")
                break
            except UnicodeDecodeError as e:
                print(f"[DEBUG] 使用 {encoding} 编码读取失败: {str(e)}")
                continue
        
        # 如果所有编码都失败，尝试二进制模式读取
        if content is None:
            print(f"[DEBUG] 所有文本编码都失败，尝试二进制模式读取")
            try:
                with open(file_path, 'rb') as f:
                    binary_content = f.read()
                # 尝试使用更宽松的编码处理二进制内容
                content = binary_content.decode('latin-1')
                print(f"[DEBUG] 二进制模式读取成功")
            except Exception as e:
                print(f"[DEBUG] 二进制模式读取失败: {str(e)}")
                raise ValueError(f"无法读取文件内容: {str(e)}")
        
        # 对于文本文件，直接返回内容和简单的内容列表
        content_list = [{
            "type": "text",
            "text": content,
            "page": 1
        }]
        return content, content_list
    else:
        # 如果仍然无法确定文件类型，尝试根据文件内容判断
        # 这里可以添加更复杂的文件内容检测逻辑
        print(f"[DEBUG] 无法确定文件类型，尝试作为Office文件处理")
        try:
            return office_to_markdown(file_path)
        except Exception as e:
            print(f"[DEBUG] 作为Office文件处理失败: {str(e)}")
            print(f"[DEBUG] 不支持的文件类型: {file_extension}")
            raise ValueError(f"不支持的文件类型: {file_extension}，请确保文件名包含正确的扩展名")


if __name__ == '__main__':
    # 示例文档路径
    doc_path = '/Users/huangweihao/all_in_one_lawchat/doc_preprocess/王鸿雁、广州繁星互娱信息科技有限公司等网络侵权责任纠纷民事一审民事判决书.docx'
    
    # 调用document_to_markdown函数
    md_content, content_list = document_to_markdown(doc_path)
    
    # 打印结果
    # 获取原始文件名（不含扩展名）
    original_name = os.path.splitext(os.path.basename(doc_path))[0]
    
    # 保存markdown内容到文件
    md_file_path = os.path.join('output', f'{original_name}.md')
    with open(md_file_path, 'w', encoding='utf-8') as f:
        f.write(md_content)
    print(f'Markdown内容已保存至: {md_file_path}')
    
    # 保存内容列表到文件
    content_list_path = os.path.join('output', f'{original_name}_content_list.json')
    with open(content_list_path, 'w', encoding='utf-8') as f:
        f.write(json.dumps(content_list, ensure_ascii=False, indent=4))
    print(f'内容列表已保存至: {content_list_path}')

