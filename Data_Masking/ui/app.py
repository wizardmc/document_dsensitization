import os
import json
import tempfile
import zipfile
import queue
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

# 全局进度管理
progress_queues = {}  # 存储每个批次的进度队列
progress_lock = threading.Lock()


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
    """处理文件上传和脱敏配置"""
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
    default_strategy_type = request.form.get('default_strategy', 'TypeBasedStrategy')
    print(f"[DEBUG] 使用脱敏策略: {default_strategy_type}")
    
    # 设置默认策略
    if default_strategy_type == 'CustomReplacementStrategy':
        # 创建自定义替换策略实例
        custom_strategy = CustomReplacementStrategy(mapping_file=os.path.join(MAP_FOLDER, 'custom_mapping.pkl'))
        masker.set_default_strategy(custom_strategy)
    else:  # ContextAwareStrategy
        # 创建上下文感知策略实例
        context_strategy = ContextAwareStrategy(mapping_file=os.path.join(MAP_FOLDER, 'context_mapping.pkl'))
        masker.set_default_strategy(context_strategy)
    
    # 处理文档
    try:
        print(f"[DEBUG] 开始处理文档: {file_path}")
        # 执行脱敏处理，使用配置中的并发参数
        masked_md_content, masked_content_list_path = doc_masker.process_document_file(
            file_path=file_path,
            mask=True,
            output_dir=OUTPUT_FOLDER,
            save_mapping=True,
            enable_parallel=ENABLE_PARALLEL,
            num_workers=NUM_WORKERS
        )
        print(f"[DEBUG] 文档处理完成")
        
        # 获取输出文件路径
        original_name = os.path.splitext(os.path.basename(file_path))[0]
        masked_md_file_path = os.path.join(OUTPUT_FOLDER, f'{original_name}_masked.md')
        
        flash('文档脱敏成功')
        
        # 重定向到结果页面
        return redirect(url_for('result', filename=os.path.basename(masked_md_file_path)))
    
    except Exception as e:
        print(f"[DEBUG] 处理文档时出错: {str(e)}")
        flash(f'处理文档时出错: {str(e)}')
        return redirect(url_for('index'))


def process_single_file(file_info, file_idx, total_files, batch_folder, default_strategy_type):
    """处理单个文件的函数（用于并行处理）"""
    import time
    import shutil
    
    file_start_time = time.time()
    
    result = {
        'original_filename': file_info['filename'],
        'success': False,
        'masked_filename': None,
        'error': None,
        'processing_time': 0,
        'file_idx': file_idx
    }
    
    print(f"\n{'='*60}")
    print(f"[批量处理] 文件 {file_idx}/{total_files}: {file_info['filename']}")
    print(f"{'='*60}")
    
    try:
        # 为每个线程创建独立的脱敏器实例
        thread_masker = DataMasker(mapping_file=os.path.join(MAP_FOLDER, 'masking_map.pkl'))
        thread_doc_masker = DocumentMasker(masker=thread_masker, mapping_file=os.path.join(MAP_FOLDER, 'doc_masking_map.pkl'))
        
        # 设置默认策略
        if default_strategy_type == 'CustomReplacementStrategy':
            custom_strategy = CustomReplacementStrategy(mapping_file=os.path.join(MAP_FOLDER, 'custom_mapping.pkl'))
            thread_masker.set_default_strategy(custom_strategy)
        else:  # ContextAwareStrategy
            context_strategy = ContextAwareStrategy(mapping_file=os.path.join(MAP_FOLDER, 'context_mapping.pkl'))
            thread_masker.set_default_strategy(context_strategy)
        
        file_path = file_info['path']
        
        # 执行脱敏处理
        # 在批量处理时，根据配置决定是否启用单文件内的NER并行
        # 如果禁用，可以避免线程安全问题，但会牺牲单文件处理性能
        masked_md_content, masked_content_list_path = thread_doc_masker.process_document_file(
            file_path=file_path,
            mask=True,
            output_dir=batch_folder,
            save_mapping=True,
            enable_parallel=BATCH_ENABLE_FILE_LEVEL_NER_PARALLEL,
            num_workers=NUM_WORKERS if BATCH_ENABLE_FILE_LEVEL_NER_PARALLEL else 1
        )
        
        # 获取输出文件路径
        original_name = os.path.splitext(os.path.basename(file_path))[0]
        masked_filename = f'{original_name}_masked.md'
        
        # 将文件从批次文件夹复制到输出文件夹
        batch_file_path = os.path.join(batch_folder, masked_filename)
        output_file_path = os.path.join(OUTPUT_FOLDER, masked_filename)
        if os.path.exists(batch_file_path):
            shutil.copy2(batch_file_path, output_file_path)
        
        file_elapsed = time.time() - file_start_time
        result['success'] = True
        result['masked_filename'] = masked_filename
        result['processing_time'] = round(file_elapsed, 2)
        
        print(f"[成功] 文件处理完成，总耗时: {file_elapsed:.2f}秒")
        
    except Exception as e:
        file_elapsed = time.time() - file_start_time
        print(f"[错误] 处理文档 {file_info['filename']} 时出错: {str(e)}")
        print(f"[失败] 耗时: {file_elapsed:.2f}秒")
        result['error'] = str(e)
        result['processing_time'] = round(file_elapsed, 2)
    
    return result


def process_batch_files_background(batch_id, files_info, default_strategy_type, batch_folder):
    """后台处理批量文件的函数（支持文件并行处理）"""
    import time
    
    batch_start_time = time.time()
    
    # 获取进度队列
    with progress_lock:
        progress_queue = progress_queues.get(batch_id)
    
    if not progress_queue:
        return
    
    # 批量处理结果
    results = []
    success_count = 0
    error_count = 0
    total_files = len(files_info)
    completed_count = 0
    
    # 发送初始进度
    progress_data = {
        'status': 'processing',
        'current': 0,
        'total': total_files,
        'current_file': '准备开始...',
        'success_count': 0,
        'error_count': 0,
        'percentage': 0
    }
    progress_queue.put(json.dumps(progress_data))
    
    if BATCH_ENABLE_PARALLEL and BATCH_NUM_WORKERS > 1:
        # 并行处理文件
        print(f"\n[INFO] 使用 {BATCH_NUM_WORKERS} 个线程并行处理 {total_files} 个文件")
        
        with ThreadPoolExecutor(max_workers=BATCH_NUM_WORKERS) as executor:
            # 提交所有任务
            future_to_file = {
                executor.submit(
                    process_single_file, 
                    file_info, 
                    idx, 
                    total_files, 
                    batch_folder, 
                    default_strategy_type
                ): (idx, file_info) 
                for idx, file_info in enumerate(files_info, 1)
            }
            
            # 处理完成的任务
            for future in as_completed(future_to_file):
                file_idx, file_info = future_to_file[future]
                
                try:
                    result = future.result()
                    results.append(result)
                    completed_count += 1
                    
                    if result['success']:
                        success_count += 1
                    else:
                        error_count += 1
                    
                    # 发送进度更新
                    progress_data = {
                        'status': 'processing',
                        'current': completed_count,
                        'total': total_files,
                        'current_file': file_info['filename'],
                        'file_status': 'success' if result['success'] else 'error',
                        'success_count': success_count,
                        'error_count': error_count,
                        'percentage': int(completed_count / total_files * 100),
                        'processing_time': result['processing_time']
                    }
                    progress_queue.put(json.dumps(progress_data))
                    
                except Exception as e:
                    print(f"[错误] 处理任务时出错: {str(e)}")
                    error_count += 1
                    completed_count += 1
                    
                    result = {
                        'original_filename': file_info['filename'],
                        'success': False,
                        'masked_filename': None,
                        'error': str(e),
                        'processing_time': 0,
                        'file_idx': file_idx
                    }
                    results.append(result)
                    
                    # 发送进度更新
                    progress_data = {
                        'status': 'processing',
                        'current': completed_count,
                        'total': total_files,
                        'current_file': file_info['filename'],
                        'file_status': 'error',
                        'success_count': success_count,
                        'error_count': error_count,
                        'percentage': int(completed_count / total_files * 100),
                        'processing_time': 0
                    }
                    progress_queue.put(json.dumps(progress_data))
    else:
        # 顺序处理文件
        print(f"\n[INFO] 顺序处理 {total_files} 个文件")
        
        for file_idx, file_info in enumerate(files_info, 1):
            # 发送进度更新 - 开始处理
            progress_data = {
                'status': 'processing',
                'current': file_idx,
                'total': total_files,
                'current_file': file_info['filename'],
                'success_count': success_count,
                'error_count': error_count,
                'percentage': int((file_idx - 1) / total_files * 100)
            }
            progress_queue.put(json.dumps(progress_data))
            
            result = process_single_file(file_info, file_idx, total_files, batch_folder, default_strategy_type)
            results.append(result)
            
            if result['success']:
                success_count += 1
            else:
                error_count += 1
            
            # 发送进度更新 - 文件完成
            progress_data = {
                'status': 'processing',
                'current': file_idx,
                'total': total_files,
                'current_file': file_info['filename'],
                'file_status': 'success' if result['success'] else 'error',
                'success_count': success_count,
                'error_count': error_count,
                'percentage': int(file_idx / total_files * 100),
                'processing_time': result['processing_time']
            }
            progress_queue.put(json.dumps(progress_data))
    
    # 按文件索引排序结果
    results.sort(key=lambda x: x.get('file_idx', 0))
    
    # 计算批量处理统计信息
    batch_elapsed = time.time() - batch_start_time
    total_time = sum(r.get('processing_time', 0) for r in results)
    avg_time = total_time / len(results) if results else 0
    
    print(f"\n{'='*60}")
    print(f"[批量处理完成]")
    print(f"  总文件数: {total_files}")
    print(f"  成功: {success_count} 个")
    print(f"  失败: {error_count} 个")
    print(f"  总耗时（墙钟时间）: {batch_elapsed:.2f}秒")
    print(f"  累计处理时间: {total_time:.2f}秒")
    print(f"  平均耗时: {avg_time:.2f}秒/文件")
    if BATCH_ENABLE_PARALLEL and BATCH_NUM_WORKERS > 1:
        print(f"  加速比: {total_time / batch_elapsed:.2f}x")
    print(f"{'='*60}\n")
    
    # 保存批次信息
    batch_info = {
        'batch_id': batch_id,
        'results': results,
        'success_count': success_count,
        'error_count': error_count,
        'total_time': round(total_time, 2),
        'wall_time': round(batch_elapsed, 2),
        'avg_time': round(avg_time, 2),
        'parallel_enabled': BATCH_ENABLE_PARALLEL,
        'num_workers': BATCH_NUM_WORKERS if BATCH_ENABLE_PARALLEL else 1
    }
    
    batch_info_file = os.path.join(batch_folder, 'batch_info.json')
    with open(batch_info_file, 'w', encoding='utf-8') as f:
        json.dump(batch_info, f, ensure_ascii=False, indent=2)
    
    # 发送完成消息
    progress_data = {
        'status': 'completed',
        'current': total_files,
        'total': total_files,
        'success_count': success_count,
        'error_count': error_count,
        'percentage': 100,
        'total_time': round(total_time, 2),
        'wall_time': round(batch_elapsed, 2),
        'avg_time': round(avg_time, 2),
        'batch_id': batch_id
    }
    progress_queue.put(json.dumps(progress_data))
    progress_queue.put('DONE')


@app.route('/batch_upload', methods=['POST'])
def batch_upload_files():
    """处理批量文件上传和脱敏配置"""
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
    
    # 创建批次文件夹
    batch_id = datetime.now().strftime('%Y%m%d_%H%M%S')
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
    
    # 创建进度队列
    with progress_lock:
        progress_queues[batch_id] = queue.Queue()
    
    # 启动后台处理线程
    thread = threading.Thread(
        target=process_batch_files_background,
        args=(batch_id, files_info, default_strategy_type, batch_folder)
    )
    thread.daemon = True
    thread.start()
    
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
    """SSE流式传输批量处理进度"""
    def generate():
        with progress_lock:
            progress_queue = progress_queues.get(batch_id)
        
        if not progress_queue:
            yield f"data: {json.dumps({'status': 'error', 'message': '未找到批次'})}\n\n"
            return
        
        while True:
            try:
                message = progress_queue.get(timeout=30)
                if message == 'DONE':
                    break
                yield f"data: {message}\n\n"
            except queue.Empty:
                # 发送心跳保持连接
                yield f"data: {json.dumps({'status': 'heartbeat'})}\n\n"
        
        # 清理队列
        with progress_lock:
            if batch_id in progress_queues:
                del progress_queues[batch_id]
    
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
    """显示批量脱敏结果"""
    batch_folder = os.path.join(OUTPUT_FOLDER, f'batch_{batch_id}')
    batch_info_file = os.path.join(batch_folder, 'batch_info.json')
    
    try:
        # 读取批次信息
        with open(batch_info_file, 'r', encoding='utf-8') as f:
            batch_info = json.load(f)
        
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


if __name__ == '__main__':
    # 启动Flask应用
    app.run(host='0.0.0.0', port=8080, debug=False)