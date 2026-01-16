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


def pdf_to_markdown(pdf_file_path):
    """
    将PDF文件转换为Markdown格式
    
    参数:
        pdf_file_path (str): PDF文件路径
    
    返回:
        tuple: (markdown内容, 内容列表)
    """
    name_without_suff = pdf_file_path.split(".")[0]

    # 准备环境 - 使用可写目录
    output_base = get_output_base_dir()
    local_image_dir = os.path.join(output_base, "images")
    local_md_dir = output_base
    image_dir = str(os.path.basename(local_image_dir))

    os.makedirs(local_image_dir, exist_ok=True)

    image_writer, md_writer = FileBasedDataWriter(local_image_dir), FileBasedDataWriter(
        local_md_dir
    )

    # 读取字节
    reader1 = FileBasedDataReader("")
    pdf_bytes = reader1.read(pdf_file_path)  # 读取PDF内容

    # 处理
    ## 创建数据集实例
    ds = PymuDocDataset(pdf_bytes)

    ## 推理
    if ds.classify() == SupportedPdfParseMethod.OCR:
        infer_result = ds.apply(doc_analyze, ocr=True)

        ## 管道
        pipe_result = infer_result.pipe_ocr_mode(image_writer)

    else:
        infer_result = ds.apply(doc_analyze, ocr=False)

        ## 管道
        pipe_result = infer_result.pipe_txt_mode(image_writer)


    ### 获取markdown内容
    md_content = pipe_result.get_markdown(image_dir)

    ### 获取内容列表内容
    content_list_content = pipe_result.get_content_list(image_dir)

    return md_content, content_list_content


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
        print(f"[DEBUG] 识别为PDF文件，调用pdf_to_markdown")
        return pdf_to_markdown(file_path)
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

