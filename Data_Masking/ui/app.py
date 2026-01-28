import os
import json
import tempfile
import zipfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, render_template, request, redirect, url_for, flash, send_file, jsonify, Response, stream_with_context
from werkzeug.utils import secure_filename
from typing import Dict, List, Any, Optional
from datetime import datetime

# 导入脱敏相关功能
import sys
# 将项目根目录添加到 Python 路径
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, project_root)
from Data_Masking.masking import (
    MaskingStrategy, TypeBasedStrategy, ContextAwareStrategy, CustomReplacementStrategy,
    DataMasker, DocumentMasker
)
from Data_Masking.NER_model import NERModelLoader, batch_recognize_entities
# 导入无锁并发工具
from Data_Masking.utils import (
    get_batch_id, create_mask_id_generator,
    BatchContext, BatchContextManager, FileResult
)
# 导入自定义词汇处理器
from Data_Masking.ui.custom_words_handler import CustomWordsHandler

# 创建Flask应用
app = Flask(__name__)
app.secret_key = os.urandom(24)  # 用于flash消息

# 配置上传文件夹
UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
OUTPUT_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'output')
MAP_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'maps')

# 确保目录存在
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(OUTPUT_FOLDER, exist_ok=True)
os.makedirs(MAP_FOLDER, exist_ok=True)

# 允许上传的文件类型
ALLOWED_EXTENSIONS = {'pdf', 'doc', 'docx', 'txt', 'md'}

# 加载配置
def load_app_config():
    """加载应用配置"""
    try:
        # 尝试从远程模型模块加载配置
        from Data_Masking.remote_ner_model import load_config
        config = load_config()
        return config
    except Exception as e:
        print(f"[WARNING] 加载配置失败: {e}，使用默认配置")
        return {
            'ner_config': {
                'enable_parallel': True,  # 默认启用并发
                'num_workers': 4,
                'max_chunk_size': 450
            }
        }

# 加载配置
app_config = load_app_config()
ner_config = app_config.get('ner_config', {})
ENABLE_PARALLEL = ner_config.get('enable_parallel', True)  # 默认启用并发
NUM_WORKERS = ner_config.get('num_workers', 4)
MAX_CHUNK_SIZE = ner_config.get('max_chunk_size', 450)

# 批量处理配置
batch_config = app_config.get('batch_config', {})
BATCH_ENABLE_PARALLEL = batch_config.get('enable_parallel', True)  # 默认启用文件并行处理
BATCH_NUM_WORKERS = batch_config.get('num_workers', 2)  # 默认2个文件并行处理
BATCH_ENABLE_FILE_LEVEL_NER_PARALLEL = batch_config.get('enable_file_level_ner_parallel', False)  # 默认禁用单文件NER并行

print(f"[INFO] NER配置 - 并发处理: {ENABLE_PARALLEL}, 工作线程数: {NUM_WORKERS}, 最大块大小: {MAX_CHUNK_SIZE}")
print(f"[INFO] 批量处理配置 - 文件并行: {BATCH_ENABLE_PARALLEL}, 并行文件数: {BATCH_NUM_WORKERS}, 单文件NER并行: {BATCH_ENABLE_FILE_LEVEL_NER_PARALLEL}")

# 全局脱敏器实例
masker = DataMasker(mapping_file=os.path.join(MAP_FOLDER, 'masking_map.pkl'))
doc_masker = DocumentMasker(masker=masker, mapping_file=os.path.join(MAP_FOLDER, 'doc_masking_map.pkl'))

# 设置默认策略
type_strategy = TypeBasedStrategy()  # 保留用于获取实体类型列表
context_strategy = ContextAwareStrategy(mapping_file=os.path.join(MAP_FOLDER, 'context_mapping.pkl'))
masker.set_default_strategy(context_strategy)

# 全局自定义词汇处理器
custom_words_handler = CustomWordsHandler(mapping_file=os.path.join(MAP_FOLDER, 'custom_words.pkl'))

# ===== 无锁并发设计：使用 BatchContextManager 管理批次 =====
# 每个批次有独立的上下文（队列、状态、发号器），互不干扰
batch_manager = BatchContextManager()

# 进度数据过期时间（秒）- 2小时后自动清理
PROGRESS_EXPIRY_SECONDS = 2 * 60 * 60


def cleanup_expired_progress():
    """清理过期的进度数据（后台定期任务）"""
    while True:
        try:
            import time
            time.sleep(300)  # 每5分钟检查一次
            
            # 使用 BatchContextManager 的清理方法（无锁）
            expired_ids = batch_manager.cleanup_expired(PROGRESS_EXPIRY_SECONDS)
            
            if expired_ids:
                print(f"[INFO] 已清理 {len(expired_ids)} 个过期批次: {expired_ids}")
                
        except Exception as e:
            print(f"[ERROR] 清理过期进度数据时出错: {str(e)}")


# 启动清理线程
cleanup_thread = threading.Thread(target=cleanup_expired_progress, daemon=True)
cleanup_thread.start()


def allowed_file(filename):
    """检查文件类型是否允许上传"""
    print(f"[DEBUG] 检查文件类型: {filename}")
    if '.' not in filename:
        print(f"[DEBUG] 文件名中没有扩展名: {filename}")
        return False
    
    # 处理特殊情况：文件名以点开头或只有扩展名没有文件名
    parts = filename.rsplit('.', 1)
    if len(parts) == 2:
        # 正常情况或文件名以点开头
        extension = parts[1].lower()
    else:
        # 异常情况，无法正确分割
        extension = ""
    
    print(f"[DEBUG] 提取的文件扩展名: '{extension}'")
    result = extension in ALLOWED_EXTENSIONS
    print(f"[DEBUG] 文件类型是否允许: {result}, 允许的类型: {ALLOWED_EXTENSIONS}")
    return result


@app.route('/')
def index():
    """首页 - 显示上传表单和配置选项"""
    # 获取可用的实体类型和脱敏策略
    entity_types = list(type_strategy.templates.keys())
    strategy_types = ['ContextAwareStrategy', 'CustomReplacementStrategy']
    
    return render_template(
        'index.html',
        entity_types=entity_types,
        strategy_types=strategy_types
    )


@app.route('/upload', methods=['POST'])
def upload_file():
    """
    处理单文件上传和脱敏配置
    
    无锁并发设计：
    - 使用与批量处理相同的后台处理模式
    - 复用 process_single_file 函数
    - 使用 BatchContext 管理进度
    """
    # 检查是否有文件上传
    if 'file' not in request.files:
        flash('没有选择文件')
        return redirect(request.url)
    
    file = request.files['file']
    print(f"[DEBUG] 接收到上传文件: {file.filename}")
    
    # 检查文件名是否为空
    if file.filename == '':
        flash('没有选择文件')
        return redirect(request.url)
    
    # 检查文件类型是否允许
    if not allowed_file(file.filename):
        print(f"[DEBUG] 文件类型不允许: {file.filename}")
        flash(f'不支持的文件类型，请上传 {", ".join(ALLOWED_EXTENSIONS)} 格式的文件')
        return redirect(request.url)
    
    # 保存上传的文件
    # 确保保留文件扩展名
    if '.' in file.filename:
        parts = file.filename.rsplit('.', 1)
        if len(parts) == 2:
            filename_base, extension = parts
            # 处理只有扩展名没有文件名的情况
            if filename_base == "":
                filename_base = "document"
            filename = secure_filename(filename_base) + '.' + extension.lower()
        else:
            # 异常情况，使用默认文件名
            filename = secure_filename("document")
    else:
        filename = secure_filename(file.filename)
    
    file_path = os.path.join(UPLOAD_FOLDER, filename)
    file.save(file_path)
    print(f"[DEBUG] 文件已保存到: {file_path}")
    
    # 获取脱敏配置
    default_strategy_type = request.form.get('default_strategy', 'ContextAwareStrategy')
    print(f"[DEBUG] 使用脱敏策略: {default_strategy_type}")
    
    # 使用发号器生成唯一的批次ID（单文件也使用批次机制，便于复用代码）
    batch_id = get_batch_id()
    batch_folder = os.path.join(OUTPUT_FOLDER, f'batch_{batch_id}')
    os.makedirs(batch_folder, exist_ok=True)
    
    # 创建文件信息（复用批量处理的格式）
    files_info = [{
        'filename': file.filename,
        'path': file_path
    }]
    
    # 创建该批次的独立上下文（无锁）
    batch_ctx = batch_manager.create(batch_id)
    print(f"[DEBUG] 创建单文件批次上下文 - batch_id: {batch_id}")
    
    # 启动后台处理线程（复用批量处理的函数）
    thread = threading.Thread(
        target=process_single_file_background,
        args=(batch_id, files_info[0], default_strategy_type, batch_folder)
    )
    thread.daemon = True
    thread.start()
    print(f"[DEBUG] 单文件后台线程已启动 - batch_id: {batch_id}")
    
    # 重定向到进度页面（复用批量处理的进度页面）
    return redirect(url_for('batch_progress', batch_id=batch_id))


def process_single_file_background(batch_id, file_info, default_strategy_type, batch_folder):
    """
    后台处理单文件的函数（复用批量处理的逻辑）
    
    无锁并发设计：
    - 使用 BatchContext 管理该批次的所有数据
    - 复用 process_single_file 函数
    - 进度更新直接写入该批次的独立队列
    """
    import time
    
    print(f"\n[DEBUG] 单文件后台线程启动 - batch_id: {batch_id}")
    
    batch_start_time = time.time()
    
    # 获取该批次的上下文（无锁）
    batch_ctx = batch_manager.get(batch_id)
    if not batch_ctx:
        print(f"[ERROR] 未找到批次上下文 - batch_id: {batch_id}")
        return
    
    print(f"[DEBUG] 获取批次上下文成功 - batch_id: {batch_id}")
    
    # 使用 BatchContext 的方法发送初始进度（单文件模式）
    batch_ctx.start(
        total_files=1,
        file_parallel_enabled=False,  # 单文件不启用文件并行
        file_parallel_workers=1
    )
    print(f"[DEBUG] 初始进度数据已发送（单文件模式）")
    
    # 复用 process_single_file 函数处理文件
    result = process_single_file(
        file_info=file_info,
        file_idx=1,
        total_files=1,
        batch_folder=batch_folder,
        default_strategy_type=default_strategy_type,
        batch_ctx=batch_ctx
    )
    
    # 添加结果
    batch_ctx.add_result(result)
    
    # 计算处理时间
    batch_elapsed = time.time() - batch_start_time
    
    print(f"\n{'='*60}")
    print(f"[单文件处理完成]")
    print(f"  文件名: {file_info['filename']}")
    print(f"  状态: {'成功' if result.success else '失败'}")
    print(f"  耗时: {batch_elapsed:.2f}秒")
    if result.error:
        print(f"  错误: {result.error}")
    print(f"{'='*60}\n")
    
    # 保存批次信息到文件（单文件也保存，便于统一处理）
    batch_info = batch_ctx.get_batch_info()
    batch_info['parallel_enabled'] = False
    batch_info['num_workers'] = 1
    batch_info['is_single_file'] = True  # 标记为单文件模式
    batch_info['result_filename'] = result.masked_filename if result.success else None
    
    batch_info_file = os.path.join(batch_folder, 'batch_info.json')
    with open(batch_info_file, 'w', encoding='utf-8') as f:
        json.dump(batch_info, f, ensure_ascii=False, indent=2)
    
    # 发送完成消息（通过 BatchContext），传递单文件信息
    result_filename = result.masked_filename if result.success else None
    batch_ctx.complete(batch_elapsed, batch_elapsed, batch_elapsed, 
                      is_single_file=True, result_filename=result_filename)
    
    if result.success and result.masked_filename:
        print(f"[DEBUG] 单文件处理成功，输出文件: {result.masked_filename}，将自动跳转到结果页面")


def process_single_file(file_info, file_idx, total_files, batch_folder, default_strategy_type, batch_ctx=None):
    """
    处理单个文件的函数（用于并行处理）
    
    无锁并发设计：
    - 每个文件使用独立的脱敏器实例和发号器
    - 工作线程之间完全隔离，互不干扰
    
    Args:
        file_info: 文件信息字典
        file_idx: 文件索引
        total_files: 总文件数
        batch_folder: 批次文件夹
        default_strategy_type: 默认策略类型
        batch_ctx: 批次上下文（用于更新详细进度）
    """
    import time
    import shutil
    
    file_start_time = time.time()
    
    # 使用 FileResult 数据类
    result = FileResult(
        original_filename=file_info['filename'],
        file_idx=file_idx
    )
    
    print(f"\n{'='*60}")
    print(f"[批量处理] 文件 {file_idx}/{total_files}: {file_info['filename']}")
    print(f"{'='*60}")
    
    # 创建进度回调函数
    def progress_callback(current, total, stage):
        """文件处理进度回调"""
        if batch_ctx:
            # 确定阶段的并发数
            # 单文件模式使用 ENABLE_PARALLEL 和 NUM_WORKERS
            # 批量模式使用 BATCH_ENABLE_FILE_LEVEL_NER_PARALLEL 和 NUM_WORKERS
            is_single_file = total_files == 1
            if is_single_file:
                # 单文件模式：使用全局并发配置
                enable_ner_parallel = ENABLE_PARALLEL
                ner_workers = NUM_WORKERS
            else:
                # 批量模式：使用批量文件级别的NER并发配置
                enable_ner_parallel = BATCH_ENABLE_FILE_LEVEL_NER_PARALLEL
                ner_workers = NUM_WORKERS if BATCH_ENABLE_FILE_LEVEL_NER_PARALLEL else 1
            
            stage_workers = 1
            if '并发' in stage or '并行' in stage:
                stage_workers = ner_workers if enable_ner_parallel else 1
            elif stage in ['识别敏感实体', '识别敏感实体（调用模型）', '识别敏感实体（并发调用模型）']:
                stage_workers = ner_workers if enable_ner_parallel else 1
            
            # 更新文件阶段进度，同时传递当前文件名和索引
            batch_ctx.update_file_stage(
                stage=stage,
                stage_current=current,
                stage_total=total,
                stage_workers=stage_workers,
                stage_description=f"文件 {file_idx}/{total_files}",
                current_file=file_info['filename'],
                file_idx=file_idx
            )
    
    try:
        # ===== 为每个文件创建独立的发号器和脱敏器 =====
        # 这是无锁并发的核心：每个线程有自己独立的实例
        file_id_generator = create_mask_id_generator()
        thread_masker = DataMasker(
            mapping_file=os.path.join(MAP_FOLDER, 'masking_map.pkl'),
            id_generator=file_id_generator  # 使用独立的发号器
        )
        thread_doc_masker = DocumentMasker(
            masker=thread_masker, 
            mapping_file=os.path.join(MAP_FOLDER, 'doc_masking_map.pkl')
        )
        
        # 设置默认策略
        if default_strategy_type == 'CustomReplacementStrategy':
            custom_strategy = CustomReplacementStrategy(mapping_file=os.path.join(MAP_FOLDER, 'custom_mapping.pkl'))
            thread_masker.set_default_strategy(custom_strategy)
        else:  # ContextAwareStrategy
            context_strategy = ContextAwareStrategy(mapping_file=os.path.join(MAP_FOLDER, 'context_mapping.pkl'))
            thread_masker.set_default_strategy(context_strategy)
        
        # 同步自定义关键词到当前策略
        custom_words_handler.sync_with_strategy(thread_masker.default_strategy)
        
        file_path = file_info['path']
        
        # 发送初始阶段进度
        if batch_ctx:
            batch_ctx.update_file_stage(
                stage='文件读取',
                stage_current=0,
                stage_total=1,
                stage_workers=1,
                stage_description=f"正在读取文件 {file_info['filename']}",
                current_file=file_info['filename'],
                file_idx=file_idx
            )
        
        # 执行脱敏处理
        # 根据是单文件还是批量文件选择不同的并发配置
        is_single_file = total_files == 1
        if is_single_file:
            # 单文件模式：使用全局并发配置
            enable_ner_parallel = ENABLE_PARALLEL
            ner_workers = NUM_WORKERS
        else:
            # 批量模式：使用批量文件级别的NER并发配置
            enable_ner_parallel = BATCH_ENABLE_FILE_LEVEL_NER_PARALLEL
            ner_workers = NUM_WORKERS if BATCH_ENABLE_FILE_LEVEL_NER_PARALLEL else 1
        
        masked_md_content, masked_content_list_path = thread_doc_masker.process_document_file(
            file_path=file_path,
            mask=True,
            output_dir=batch_folder,
            save_mapping=True,
            enable_parallel=enable_ner_parallel,
            num_workers=ner_workers,
            progress_callback=progress_callback
        )
        
        # 获取输出文件路径
        original_name = os.path.splitext(os.path.basename(file_path))[0]
        masked_filename = f'{original_name}_masked.md'
        
        # 发送保存阶段进度
        if batch_ctx:
            batch_ctx.update_file_stage(
                stage='保存文件',
                stage_current=0,
                stage_total=1,
                stage_workers=1,
                stage_description=f"正在保存文件 {masked_filename}",
                current_file=file_info['filename'],
                file_idx=file_idx
            )
        
        # 将文件从批次文件夹复制到输出文件夹
        batch_file_path = os.path.join(batch_folder, masked_filename)
        output_file_path = os.path.join(OUTPUT_FOLDER, masked_filename)
        if os.path.exists(batch_file_path):
            shutil.copy2(batch_file_path, output_file_path)
        
        file_elapsed = time.time() - file_start_time
        result.success = True
        result.masked_filename = masked_filename
        result.processing_time = round(file_elapsed, 2)
        
        print(f"[成功] 文件处理完成，总耗时: {file_elapsed:.2f}秒")
        
    except Exception as e:
        file_elapsed = time.time() - file_start_time
        print(f"[错误] 处理文档 {file_info['filename']} 时出错: {str(e)}")
        print(f"[失败] 耗时: {file_elapsed:.2f}秒")
        result.error = str(e)
        result.processing_time = round(file_elapsed, 2)
    
    return result


def process_batch_files_background(batch_id, files_info, default_strategy_type, batch_folder):
    """
    后台处理批量文件的函数（支持文件并行处理）
    
    无锁并发设计：
    - 使用 BatchContext 管理该批次的所有数据
    - 每个文件使用独立的脱敏器实例
    - 进度更新直接写入该批次的独立队列
    """
    import time
    
    print(f"\n[DEBUG] 后台线程启动 - batch_id: {batch_id}")
    
    batch_start_time = time.time()
    
    # 获取该批次的上下文（无锁）
    batch_ctx = batch_manager.get(batch_id)
    if not batch_ctx:
        print(f"[ERROR] 未找到批次上下文 - batch_id: {batch_id}")
        return
    
    print(f"[DEBUG] 获取批次上下文成功 - batch_id: {batch_id}")
    
    total_files = len(files_info)
    
    # 使用 BatchContext 的方法发送初始进度
    # 使用正确的并发配置启动批次
    file_parallel_workers = BATCH_NUM_WORKERS if BATCH_ENABLE_PARALLEL else 1
    batch_ctx.start(
        total_files=total_files,
        file_parallel_enabled=BATCH_ENABLE_PARALLEL,
        file_parallel_workers=file_parallel_workers
    )
    print(f"[DEBUG] 初始进度数据已发送，文件并发: {BATCH_ENABLE_PARALLEL}, 并发数: {file_parallel_workers}")
    
    if BATCH_ENABLE_PARALLEL and BATCH_NUM_WORKERS > 1:
        # 并行处理文件
        print(f"\n[INFO] 使用 {BATCH_NUM_WORKERS} 个线程并行处理 {total_files} 个文件")
        
        with ThreadPoolExecutor(max_workers=BATCH_NUM_WORKERS) as executor:
            # 提交所有任务（任务切分在主线程完成）
            future_to_file = {
                executor.submit(
                    process_single_file, 
                    file_info, 
                    idx, 
                    total_files, 
                    batch_folder, 
                    default_strategy_type,
                    batch_ctx  # 传递批次上下文
                ): (idx, file_info) 
                for idx, file_info in enumerate(files_info, 1)
            }
            
            # 处理完成的任务
            completed_count = 0
            for future in as_completed(future_to_file):
                file_idx, file_info = future_to_file[future]
                
                try:
                    result = future.result()
                    batch_ctx.add_result(result)
                    completed_count += 1
                    
                    # 从活跃文件列表中移除已完成的文件
                    batch_ctx.remove_active_file(file_info['filename'])
                    
                    # 更新进度（直接写入该批次的队列，无锁）
                    batch_ctx.update_progress(
                        status='processing',
                        current=completed_count,
                        total=total_files,
                        current_file=file_info['filename'],
                        file_status='success' if result.success else 'error',
                        success_count=batch_ctx.success_count,
                        error_count=batch_ctx.error_count,
                        percentage=int(completed_count / total_files * 100),
                        processing_time=result.processing_time
                    )
                    
                except Exception as e:
                    print(f"[错误] 处理任务时出错: {str(e)}")
                    completed_count += 1
                    
                    error_result = FileResult(
                        original_filename=file_info['filename'],
                        success=False,
                        error=str(e),
                        processing_time=0,
                        file_idx=file_idx
                    )
                    batch_ctx.add_result(error_result)
                    
                    # 从活跃文件列表中移除已完成的文件
                    batch_ctx.remove_active_file(file_info['filename'])
                    
                    # 更新进度
                    batch_ctx.update_progress(
                        status='processing',
                        current=completed_count,
                        total=total_files,
                        current_file=file_info['filename'],
                        file_status='error',
                        success_count=batch_ctx.success_count,
                        error_count=batch_ctx.error_count,
                        percentage=int(completed_count / total_files * 100),
                        processing_time=0
                    )
    else:
        # 顺序处理文件
        print(f"\n[INFO] 顺序处理 {total_files} 个文件")
        
        for file_idx, file_info in enumerate(files_info, 1):
            # 发送进度更新 - 开始处理
            batch_ctx.update_progress(
                status='processing',
                current=file_idx,
                total=total_files,
                current_file=file_info['filename'],
                success_count=batch_ctx.success_count,
                error_count=batch_ctx.error_count,
                percentage=int((file_idx - 1) / total_files * 100)
            )
            
            result = process_single_file(file_info, file_idx, total_files, batch_folder, default_strategy_type, batch_ctx)
            batch_ctx.add_result(result)
            
            # 发送进度更新 - 文件完成
            batch_ctx.update_progress(
                status='processing',
                current=file_idx,
                total=total_files,
                current_file=file_info['filename'],
                file_status='success' if result.success else 'error',
                success_count=batch_ctx.success_count,
                error_count=batch_ctx.error_count,
                percentage=int(file_idx / total_files * 100),
                processing_time=result.processing_time
            )
    
    # 计算批量处理统计信息
    batch_elapsed = time.time() - batch_start_time
    total_time = sum(r.processing_time for r in batch_ctx.results)
    avg_time = total_time / len(batch_ctx.results) if batch_ctx.results else 0
    
    print(f"\n{'='*60}")
    print(f"[批量处理完成]")
    print(f"  总文件数: {total_files}")
    print(f"  成功: {batch_ctx.success_count} 个")
    print(f"  失败: {batch_ctx.error_count} 个")
    print(f"  总耗时（墙钟时间）: {batch_elapsed:.2f}秒")
    print(f"  累计处理时间: {total_time:.2f}秒")
    print(f"  平均耗时: {avg_time:.2f}秒/文件")
    if BATCH_ENABLE_PARALLEL and BATCH_NUM_WORKERS > 1:
        print(f"  加速比: {total_time / batch_elapsed:.2f}x")
    print(f"{'='*60}\n")
    
    # 保存批次信息到文件
    batch_info = batch_ctx.get_batch_info()
    batch_info['parallel_enabled'] = BATCH_ENABLE_PARALLEL
    batch_info['num_workers'] = BATCH_NUM_WORKERS if BATCH_ENABLE_PARALLEL else 1
    
    batch_info_file = os.path.join(batch_folder, 'batch_info.json')
    with open(batch_info_file, 'w', encoding='utf-8') as f:
        json.dump(batch_info, f, ensure_ascii=False, indent=2)
    
    # 发送完成消息（通过 BatchContext）
    batch_ctx.complete(total_time, batch_elapsed, avg_time)


@app.route('/batch_upload', methods=['POST'])
def batch_upload_files():
    """
    处理批量文件上传和脱敏配置
    
    无锁并发设计：
    - 使用发号器生成唯一的批次ID
    - 为该批次创建独立的 BatchContext
    """
    # 检查是否有文件上传
    if 'files' not in request.files:
        flash('没有选择文件')
        return redirect(url_for('index'))
    
    files = request.files.getlist('files')
    print(f"[DEBUG] 接收到 {len(files)} 个上传文件")
    
    # 检查是否有文件
    if len(files) == 0 or (len(files) == 1 and files[0].filename == ''):
        flash('没有选择文件')
        return redirect(url_for('index'))
    
    # 获取脱敏配置
    default_strategy_type = request.form.get('default_strategy', 'ContextAwareStrategy')
    print(f"[DEBUG] 使用脱敏策略: {default_strategy_type}")
    
    # 使用发号器生成唯一的批次ID（无锁）
    batch_id = get_batch_id()
    batch_folder = os.path.join(OUTPUT_FOLDER, f'batch_{batch_id}')
    os.makedirs(batch_folder, exist_ok=True)
    
    # 保存所有上传的文件
    files_info = []
    for file in files:
        try:
            # 检查文件类型
            if not allowed_file(file.filename):
                print(f"[跳过] 不支持的文件类型: {file.filename}")
                continue
            
            # 保存上传的文件
            if '.' in file.filename:
                parts = file.filename.rsplit('.', 1)
                if len(parts) == 2:
                    filename_base, extension = parts
                    if filename_base == "":
                        filename_base = "document"
                    filename = secure_filename(filename_base) + '.' + extension.lower()
                else:
                    filename = secure_filename("document")
            else:
                filename = secure_filename(file.filename)
            
            file_path = os.path.join(UPLOAD_FOLDER, filename)
            file.save(file_path)
            
            files_info.append({
                'filename': file.filename,
                'path': file_path
            })
            
        except Exception as e:
            print(f"[错误] 保存文件 {file.filename} 时出错: {str(e)}")
    
    if not files_info:
        flash('没有有效的文件可以处理')
        return redirect(url_for('index'))
    
    # 创建该批次的独立上下文（无锁）
    batch_ctx = batch_manager.create(batch_id)
    print(f"[DEBUG] 创建批次上下文 - batch_id: {batch_id}")
    print(f"[DEBUG] 当前所有批次: {batch_manager.list_batches()}")
    
    # 启动后台处理线程
    thread = threading.Thread(
        target=process_batch_files_background,
        args=(batch_id, files_info, default_strategy_type, batch_folder)
    )
    thread.daemon = True
    thread.start()
    print(f"[DEBUG] 后台线程已启动 - batch_id: {batch_id}")
    
    # 重定向到进度页面
    return redirect(url_for('batch_progress', batch_id=batch_id))


@app.route('/result/<filename>')
def result(filename):
    """显示脱敏结果"""
    file_path = os.path.join(OUTPUT_FOLDER, filename)
    
    # 读取脱敏后的Markdown内容
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            masked_content = f.read()
        
        # 获取脱敏实体信息
        masked_entities = masker.get_masked_entities(masked_content)
        
        # 调试信息
        print(f"[DEBUG] 脱敏实体信息: {masked_entities}")
        print(f"[DEBUG] 脱敏内容长度: {len(masked_content)}")
        print(f"[DEBUG] 脱敏内容前100字符: {masked_content[:100]}")
        
        return render_template(
            'result.html',
            filename=filename,
            masked_content=masked_content,
            masked_entities=masked_entities
        )
    
    except Exception as e:
        flash(f'读取脱敏结果时出错: {str(e)}')
        return redirect(url_for('index'))


@app.route('/download/<filename>')
def download_file(filename):
    """下载脱敏后的文件"""
    return send_file(
        os.path.join(OUTPUT_FOLDER, filename),
        as_attachment=True,
        download_name=filename
    )


@app.route('/unmask/<filename>', methods=['POST'])
def unmask_file(filename):
    """恢复脱敏后的文件"""
    try:
        # 获取原始文件名（不含扩展名和_masked后缀）
        original_name = filename.replace('_masked.md', '')
        
        # 直接使用映射表恢复脱敏内容，不需要原始文件
        masked_file_path = os.path.join(OUTPUT_FOLDER, filename)
        
        if not os.path.exists(masked_file_path):
            raise FileNotFoundError(f"找不到脱敏文件: {filename}")
            
        # 读取脱敏后的内容
        with open(masked_file_path, 'r', encoding='utf-8') as f:
            masked_content = f.read()
            
        # 直接使用映射表恢复内容，使用配置中的并发参数
        unmasked_content = masker.unmask_text(
            masked_content, 
            num_workers=NUM_WORKERS, 
            enable_parallel=ENABLE_PARALLEL
        )
        
        # 获取恢复后的文件路径
        unmasked_md_file_path = os.path.join(OUTPUT_FOLDER, f'{original_name}_unmasked.md')
        
        # 保存恢复后的内容
        with open(unmasked_md_file_path, 'w', encoding='utf-8') as f:
            f.write(unmasked_content)
        
        flash('文档恢复成功')
        
        # 重定向到恢复结果页面
        return redirect(url_for('unmasked_result', filename=os.path.basename(unmasked_md_file_path)))
    
    except Exception as e:
        flash(f'恢复文档时出错: {str(e)}')
        return redirect(url_for('result', filename=filename))


@app.route('/unmasked_result/<filename>')
def unmasked_result(filename):
    """显示恢复结果"""
    file_path = os.path.join(OUTPUT_FOLDER, filename)
    
    # 读取恢复后的Markdown内容
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            unmasked_content = f.read()
        
        return render_template(
            'unmasked_result.html',
            filename=filename,
            unmasked_content=unmasked_content
        )
    
    except Exception as e:
        flash(f'读取恢复结果时出错: {str(e)}')
        return redirect(url_for('index'))


@app.route('/api/mask_text', methods=['POST'])
def api_mask_text():
    """API接口 - 对文本进行脱敏处理"""
    data = request.json
    
    if not data or 'text' not in data:
        return jsonify({'error': '缺少必要的参数'}), 400
    
    text = data['text']
    
    try:
        # 执行脱敏处理
        masked_text = masker.mask_text(text)
        
        return jsonify({
            'masked_text': masked_text,
            'masked_entities': {
                k: {'original_text': v[0], 'entity_type': v[1]}
                for k, v in masker.get_masked_entities(masked_text).items()
            }
        })
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/unmask_text', methods=['POST'])
def api_unmask_text():
    """API接口 - 恢复脱敏后的文本"""
    data = request.json
    
    if not data or 'masked_text' not in data:
        return jsonify({'error': '缺少必要的参数'}), 400
    
    masked_text = data['masked_text']
    
    try:
        # 执行恢复处理
        unmasked_text = masker.unmask_text(masked_text)
        
        return jsonify({'unmasked_text': unmasked_text})
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/mask_document', methods=['POST'])
def api_mask_document():
    """API接口 - 对文档进行脱敏处理"""
    # 检查是否有文件上传
    if 'file' not in request.files:
        return jsonify({'error': '没有选择文件'}), 400
    
    file = request.files['file']
    
    # 检查文件名是否为空
    if file.filename == '':
        return jsonify({'error': '没有选择文件'}), 400
    
    # 检查文件类型是否允许
    if not allowed_file(file.filename):
        return jsonify({'error': f'不支持的文件类型，请上传 {", ".join(ALLOWED_EXTENSIONS)} 格式的文件'}), 400
    
    # 保存上传的文件
    # 确保保留文件扩展名
    if '.' in file.filename:
        parts = file.filename.rsplit('.', 1)
        if len(parts) == 2:
            filename_base, extension = parts
            # 处理只有扩展名没有文件名的情况
            if filename_base == "":
                filename_base = "document"
            filename = secure_filename(filename_base) + '.' + extension.lower()
        else:
            # 异常情况，使用默认文件名
            filename = secure_filename("document")
    else:
        filename = secure_filename(file.filename)
    
    file_path = os.path.join(UPLOAD_FOLDER, filename)
    file.save(file_path)
    print(f"[DEBUG] 文件已保存到: {file_path}")
    print(f"[DEBUG] 文件已保存到: {file_path}")
    
    try:
        # 执行脱敏处理，使用配置中的并发参数
        masked_md_content, masked_content_list_path = doc_masker.process_document_file(
            file_path=file_path,
            mask=True,
            output_dir=OUTPUT_FOLDER,
            save_mapping=True,
            enable_parallel=ENABLE_PARALLEL,
            num_workers=NUM_WORKERS
        )
        
        # 获取输出文件路径
        original_name = os.path.splitext(os.path.basename(file_path))[0]
        masked_md_file_path = os.path.join(OUTPUT_FOLDER, f'{original_name}_masked.md')
        
        return jsonify({
            'masked_md_file': os.path.basename(masked_md_file_path),
            'masked_content_list_file': os.path.basename(masked_content_list_path),
            'download_url': url_for('download_file', filename=os.path.basename(masked_md_file_path))
        })
    

    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/get_mapping', methods=['GET'])
def api_get_mapping():
    """API接口 - 获取脱敏映射表"""
    try:
        # 获取脱敏映射表
        mapping = {}
        for key, (original, entity_type) in masker.mapping.items():
            mapping[key] = {
                'original_text': original,
                'entity_type': entity_type
            }
        
        return jsonify({
            'mapping': mapping
        })
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/unmask_document', methods=['POST'])
def api_unmask_document():
    """API接口 - 恢复脱敏后的文档"""
    data = request.json
    
    if not data or 'masked_file' not in data:
        return jsonify({'error': '缺少必要的参数'}), 400
    
    masked_file = data['masked_file']
    
    try:
        # 获取原始文件名（不含扩展名和_masked后缀）
        original_name = masked_file.replace('_masked.md', '')
        
        # 直接使用映射表恢复脱敏内容，不需要原始文件
        masked_file_path = os.path.join(OUTPUT_FOLDER, masked_file)
        
        if not os.path.exists(masked_file_path):
            raise FileNotFoundError(f"找不到脱敏文件: {masked_file}")
            
        # 读取脱敏后的内容
        with open(masked_file_path, 'r', encoding='utf-8') as f:
            masked_content = f.read()
            
        # 直接使用映射表恢复内容
        unmasked_content = masker.unmask_text(masked_content)
        for ext in ALLOWED_EXTENSIONS:
            potential_file = os.path.join(UPLOAD_FOLDER, f'{original_name}.{ext}')
            if os.path.exists(potential_file):
                original_file = potential_file
                break
        
        if not original_file:
            return jsonify({'error': f'找不到原始文件: {original_name}.*'}), 404
        
        # 执行恢复处理，使用配置中的并发参数
        unmasked_md_content, unmasked_content_list_path = doc_masker.process_document_file(
            file_path=original_file,
            mask=False,
            output_dir=OUTPUT_FOLDER,
            save_mapping=True,
            enable_parallel=ENABLE_PARALLEL,
            num_workers=NUM_WORKERS
        )
        
        # 获取恢复后的文件路径
        unmasked_md_file_path = os.path.join(OUTPUT_FOLDER, f'{original_name}_unmasked.md')
        
        return jsonify({
            'unmasked_md_file': os.path.basename(unmasked_md_file_path),
            'unmasked_content_list_file': os.path.basename(unmasked_content_list_path),
            'download_url': url_for('download_file', filename=os.path.basename(unmasked_md_file_path))
        })
    
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/batch_progress/<batch_id>')
def batch_progress(batch_id):
    """显示批量处理进度页面"""
    return render_template('batch_progress.html', batch_id=batch_id)


@app.route('/batch_progress_stream/<batch_id>')
def batch_progress_stream(batch_id):
    """
    SSE流式传输批量处理进度
    
    无锁设计：直接从该批次的独立队列读取消息
    """
    import queue as queue_module  # 避免与变量名冲突
    
    def generate():
        print(f"[DEBUG] SSE连接建立 - batch_id: {batch_id}")
        
        # 获取该批次的上下文（无锁）
        batch_ctx = batch_manager.get(batch_id)
        
        if not batch_ctx:
            print(f"[ERROR] SSE未找到批次上下文 - batch_id: {batch_id}")
            yield f"data: {json.dumps({'status': 'error', 'message': '未找到批次'})}\n\n"
            return
        
        print(f"[DEBUG] SSE获取批次上下文成功 - batch_id: {batch_id}")
        print(f"[DEBUG] 当前所有批次: {batch_manager.list_batches()}")
        
        # 如果有缓存的状态，先发送当前状态
        if batch_ctx.progress_state:
            print(f"[DEBUG] SSE发送缓存状态")
            yield f"data: {json.dumps(batch_ctx.progress_state.to_dict())}\n\n"
        
        print(f"[DEBUG] SSE开始监听队列消息 - batch_id: {batch_id}")
        while True:
            try:
                message = batch_ctx.progress_queue.get(timeout=30)
                print(f"[DEBUG] SSE收到消息: {message[:100] if len(message) > 100 else message}")
                if message == 'DONE':
                    print(f"[DEBUG] SSE收到完成信号")
                    break
                yield f"data: {message}\n\n"
            except queue_module.Empty:
                # 发送心跳保持连接
                print(f"[DEBUG] SSE发送心跳")
                yield f"data: {json.dumps({'status': 'heartbeat'})}\n\n"
        
        # 清理批次上下文（无锁）
        batch_manager.remove(batch_id)
        print(f"[DEBUG] 已清理批次上下文 - batch_id: {batch_id}")
    
    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no'
        }
    )


@app.route('/batch_result/<batch_id>')
def batch_result(batch_id):
    """显示批量脱敏结果（支持单文件和批量文件）"""
    batch_folder = os.path.join(OUTPUT_FOLDER, f'batch_{batch_id}')
    batch_info_file = os.path.join(batch_folder, 'batch_info.json')
    
    try:
        # 读取批次信息
        with open(batch_info_file, 'r', encoding='utf-8') as f:
            batch_info = json.load(f)
        
        # 如果是单文件模式且处理成功,自动跳转到结果页面
        if batch_info.get('is_single_file', False):
            results = batch_info.get('results', [])
            if results and len(results) == 1 and results[0].get('success', False):
                masked_filename = results[0].get('masked_filename') or batch_info.get('result_filename')
                if masked_filename:
                    print(f"[DEBUG] 单文件处理成功,自动跳转到结果页面: {masked_filename}")
                    return redirect(url_for('result', filename=masked_filename))
        
        return render_template(
            'batch_result.html',
            batch_id=batch_id,
            results=batch_info['results'],
            success_count=batch_info['success_count'],
            error_count=batch_info['error_count'],
            total_time=batch_info.get('total_time', 0),
            wall_time=batch_info.get('wall_time', 0),
            avg_time=batch_info.get('avg_time', 0)
        )
    
    except Exception as e:
        flash(f'读取批量处理结果时出错: {str(e)}')
        return redirect(url_for('index'))


@app.route('/batch_download_all')
def batch_download_all():
    """下载所有批量处理成功的文件（ZIP格式）"""
    try:
        # 从请求参数获取batch_id，如果没有则查找最新的批次
        batch_id = request.args.get('batch_id')
        
        if not batch_id:
            # 查找最新的批次文件夹
            batch_folders = [f for f in os.listdir(OUTPUT_FOLDER) if f.startswith('batch_')]
            if not batch_folders:
                flash('没有找到批量处理结果')
                return redirect(url_for('index'))
            batch_folders.sort(reverse=True)
            batch_id = batch_folders[0].replace('batch_', '')
        
        batch_folder = os.path.join(OUTPUT_FOLDER, f'batch_{batch_id}')
        batch_info_file = os.path.join(batch_folder, 'batch_info.json')
        
        # 读取批次信息
        with open(batch_info_file, 'r', encoding='utf-8') as f:
            batch_info = json.load(f)
        
        # 创建临时ZIP文件
        zip_filename = f'batch_{batch_id}_masked_files.zip'
        zip_path = os.path.join(tempfile.gettempdir(), zip_filename)
        
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for result in batch_info['results']:
                if result['success']:
                    file_path = os.path.join(OUTPUT_FOLDER, result['masked_filename'])
                    if os.path.exists(file_path):
                        zipf.write(file_path, result['masked_filename'])
        
        return send_file(
            zip_path,
            as_attachment=True,
            download_name=zip_filename,
            mimetype='application/zip'
        )
    
    except Exception as e:
        flash(f'下载文件时出错: {str(e)}')
        return redirect(url_for('index'))


@app.route('/api/custom_words', methods=['GET'])
def api_get_custom_words():
    """API接口 - 获取所有自定义关键词"""
    try:
        custom_words = custom_words_handler.get_custom_words()
        return jsonify({
            'success': True,
            'custom_words': custom_words
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/custom_words', methods=['POST'])
def api_add_custom_word():
    """API接口 - 添加自定义关键词"""
    try:
        data = request.json
        
        if not data or 'original' not in data or 'replacement' not in data:
            return jsonify({
                'success': False,
                'error': '缺少必要的参数'
            }), 400
        
        original = data['original'].strip()
        replacement = data['replacement'].strip()
        
        if not original or not replacement:
            return jsonify({
                'success': False,
                'error': '原始关键词和替换文本不能为空'
            }), 400
        
        # 添加到自定义词汇处理器
        success = custom_words_handler.add_custom_word(original, replacement)
        
        if success:
            # 同步到当前使用的策略
            if isinstance(masker.default_strategy, CustomReplacementStrategy):
                masker.default_strategy.set_custom_replacement(original, replacement)
            elif isinstance(masker.default_strategy, ContextAwareStrategy):
                # 如果使用上下文感知策略，也可以添加自定义替换
                if hasattr(masker.default_strategy, 'set_custom_replacement'):
                    masker.default_strategy.set_custom_replacement(original, replacement)
            
            return jsonify({
                'success': True,
                'message': '添加成功'
            })
        else:
            return jsonify({
                'success': False,
                'error': '添加失败'
            }), 500
    
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@app.route('/api/custom_words', methods=['DELETE'])
def api_delete_custom_word():
    """API接口 - 删除自定义关键词"""
    try:
        data = request.json
        
        if not data or 'original' not in data:
            return jsonify({
                'success': False,
                'error': '缺少必要的参数'
            }), 400
        
        original = data['original'].strip()
        
        if not original:
            return jsonify({
                'success': False,
                'error': '原始关键词不能为空'
            }), 400
        
        # 从自定义词汇处理器中删除
        success = custom_words_handler.remove_custom_word(original)
        
        if success:
            # 从当前使用的策略中删除
            if isinstance(masker.default_strategy, CustomReplacementStrategy):
                masker.default_strategy.remove_custom_replacement(original)
            elif isinstance(masker.default_strategy, ContextAwareStrategy):
                if hasattr(masker.default_strategy, 'remove_custom_replacement'):
                    masker.default_strategy.remove_custom_replacement(original)
            
            return jsonify({
                'success': True,
                'message': '删除成功'
            })
        else:
            return jsonify({
                'success': False,
                'error': '关键词不存在'
            }), 404
    
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


if __name__ == '__main__':
    # 启动Flask应用
    app.run(host='0.0.0.0', port=8081, debug=False)