"""
批次上下文模块 - 每个请求/批次的独立数据容器

每个请求创建独立的 BatchContext 实例，包含：
- 进度队列
- 状态数据
- 结果数据
- 发号器实例

不同请求之间完全隔离，互不干扰。
"""

import queue
from datetime import datetime
from typing import Dict, Any, Optional, List
from dataclasses import dataclass, field

from .id_generator import MaskIdGenerator, create_mask_id_generator


@dataclass
class FileStageProgress:
    """单个文件的阶段进度"""
    stage: str = ''  # 当前阶段名称
    stage_current: int = 0  # 当前阶段已完成数
    stage_total: int = 0  # 当前阶段总数
    stage_percentage: int = 0  # 当前阶段进度百分比
    stage_workers: int = 1  # 当前阶段并发数
    stage_description: str = ''  # 阶段描述
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            'stage': self.stage,
            'stage_current': self.stage_current,
            'stage_total': self.stage_total,
            'stage_percentage': self.stage_percentage,
            'stage_workers': self.stage_workers,
            'stage_description': self.stage_description,
        }


@dataclass
class ActiveFileProgress:
    """单个正在处理的文件的进度"""
    filename: str = ''
    file_idx: int = 0
    stage: str = ''
    stage_current: int = 0
    stage_total: int = 0
    stage_percentage: int = 0
    stage_workers: int = 1
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            'filename': self.filename,
            'file_idx': self.file_idx,
            'stage': self.stage,
            'stage_current': self.stage_current,
            'stage_total': self.stage_total,
            'stage_percentage': self.stage_percentage,
            'stage_workers': self.stage_workers,
        }


@dataclass
class ProgressData:
    """进度数据"""
    status: str = 'pending'
    current: int = 0
    total: int = 0
    current_file: str = ''
    file_status: str = ''
    success_count: int = 0
    error_count: int = 0
    percentage: int = 0
    processing_time: float = 0.0
    total_time: float = 0.0
    wall_time: float = 0.0
    avg_time: float = 0.0
    batch_id: str = ''
    message: str = ''
    # 文件级别的详细进度（单文件模式）
    file_stage: Optional[FileStageProgress] = None
    # 文件并发信息
    file_parallel_workers: int = 1  # 文件并行处理数
    file_parallel_enabled: bool = False  # 是否启用文件并行
    # 多文件并行进度（并行模式）
    active_files: Optional[Dict[str, 'ActiveFileProgress']] = None
    # 单文件模式信息
    is_single_file: bool = False  # 是否为单文件模式
    result_filename: Optional[str] = None  # 单文件结果文件名（用于直接跳转）
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        result = {
            'status': self.status,
            'current': self.current,
            'total': self.total,
            'current_file': self.current_file,
            'file_status': self.file_status,
            'success_count': self.success_count,
            'error_count': self.error_count,
            'percentage': self.percentage,
            'processing_time': self.processing_time,
            'total_time': self.total_time,
            'wall_time': self.wall_time,
            'avg_time': self.avg_time,
            'batch_id': self.batch_id,
            'message': self.message,
            'file_parallel_workers': self.file_parallel_workers,
            'file_parallel_enabled': self.file_parallel_enabled,
            'is_single_file': self.is_single_file,
        }
        if self.file_stage:
            result['file_stage'] = self.file_stage.to_dict()
        # 如果 active_files 为 None，不包含在结果中（前端会收到 undefined）
        # 如果 active_files 为空字典，也不包含（避免前端显示"等待开始..."）
        if self.active_files and len(self.active_files) > 0:
            result['active_files'] = {k: v.to_dict() for k, v in self.active_files.items()}
        # 单文件结果文件名
        if self.result_filename:
            result['result_filename'] = self.result_filename
        return result


@dataclass
class FileResult:
    """单个文件处理结果"""
    original_filename: str
    success: bool = False
    masked_filename: Optional[str] = None
    error: Optional[str] = None
    processing_time: float = 0.0
    file_idx: int = 0
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典"""
        return {
            'original_filename': self.original_filename,
            'success': self.success,
            'masked_filename': self.masked_filename,
            'error': self.error,
            'processing_time': self.processing_time,
            'file_idx': self.file_idx,
        }


class BatchContext:
    """
    批次上下文 - 每个请求/批次的独立数据容器
    
    特点：
    1. 每个批次有自己独立的队列和数据结构
    2. 无需使用锁，因为每个批次的数据只被该批次的线程访问
    3. 发号器实例独立，生成的ID不会冲突
    """
    
    def __init__(self, batch_id: str):
        """
        初始化批次上下文
        
        Args:
            batch_id: 批次ID
        """
        self.batch_id = batch_id
        self.created_at = datetime.now()
        
        # 进度队列 - 用于SSE推送
        self.progress_queue: queue.Queue = queue.Queue()
        
        # 当前进度状态
        self.progress_state: Optional[ProgressData] = None
        
        # 文件处理结果列表
        self.results: List[FileResult] = []
        
        # 掩码ID发号器 - 该批次独立的发号器实例
        self.mask_id_generator: MaskIdGenerator = create_mask_id_generator()
        
        # 批次统计信息
        self.success_count: int = 0
        self.error_count: int = 0
        self.total_files: int = 0
        self.start_time: Optional[datetime] = None
        self.end_time: Optional[datetime] = None
    
    def start(self, total_files: int, file_parallel_enabled: bool = False, file_parallel_workers: int = 1):
        """开始批次处理
        
        Args:
            total_files: 总文件数
            file_parallel_enabled: 是否启用文件并行
            file_parallel_workers: 文件并行处理数
        """
        self.total_files = total_files
        self.start_time = datetime.now()
        self.update_progress(
            status='processing',
            current=0,
            total=total_files,
            percentage=0,
            file_parallel_enabled=file_parallel_enabled,
            file_parallel_workers=file_parallel_workers
        )
    
    def update_progress(self, **kwargs):
        """
        更新进度状态并推送到队列
        
        Args:
            **kwargs: 进度数据字段
        """
        if self.progress_state is None:
            self.progress_state = ProgressData(batch_id=self.batch_id)
        
        # 更新字段
        for key, value in kwargs.items():
            if hasattr(self.progress_state, key):
                setattr(self.progress_state, key, value)
        
        # 确保batch_id正确
        self.progress_state.batch_id = self.batch_id
        
        # 推送到队列
        import json
        self.progress_queue.put(json.dumps(self.progress_state.to_dict()))
    
    def update_file_stage(self, stage: str, stage_current: int, stage_total: int, 
                          stage_workers: int = 1, stage_description: str = '',
                          current_file: str = None, file_idx: int = 0):
        """
        更新当前文件的阶段进度（支持多文件并行）
        
        Args:
            stage: 阶段名称
            stage_current: 当前阶段已完成数
            stage_total: 当前阶段总数
            stage_workers: 当前阶段并发数
            stage_description: 阶段描述
            current_file: 当前处理的文件名
            file_idx: 文件索引（用于并行处理时区分文件）
        """
        if self.progress_state is None:
            self.progress_state = ProgressData(batch_id=self.batch_id)
        
        # 计算阶段进度百分比
        stage_percentage = int(stage_current / stage_total * 100) if stage_total > 0 else 0
        
        # 如果启用了文件并行处理，使用 active_files 跟踪多个文件
        if self.progress_state.file_parallel_enabled and self.progress_state.file_parallel_workers > 1:
            if self.progress_state.active_files is None:
                self.progress_state.active_files = {}
            
            if current_file:
                # 更新或添加活跃文件的进度
                self.progress_state.active_files[current_file] = ActiveFileProgress(
                    filename=current_file,
                    file_idx=file_idx,
                    stage=stage,
                    stage_current=stage_current,
                    stage_total=stage_total,
                    stage_percentage=stage_percentage,
                    stage_workers=stage_workers
                )
        
        # 同时更新单文件进度（兼容单文件模式）
        self.progress_state.file_stage = FileStageProgress(
            stage=stage,
            stage_current=stage_current,
            stage_total=stage_total,
            stage_percentage=stage_percentage,
            stage_workers=stage_workers,
            stage_description=stage_description
        )
        
        # 更新当前文件名（如果提供）
        if current_file:
            self.progress_state.current_file = current_file
        
        # 确保batch_id正确
        self.progress_state.batch_id = self.batch_id
        
        # 推送到队列
        import json
        self.progress_queue.put(json.dumps(self.progress_state.to_dict()))
    
    def remove_active_file(self, filename: str):
        """
        从活跃文件列表中移除已完成的文件
        
        Args:
            filename: 文件名
        """
        if self.progress_state and self.progress_state.active_files:
            if filename in self.progress_state.active_files:
                del self.progress_state.active_files[filename]
                # 如果活跃文件列表为空，将其设置为 None，避免前端显示"等待开始..."
                if len(self.progress_state.active_files) == 0:
                    self.progress_state.active_files = None
    
    def add_result(self, result: FileResult):
        """
        添加文件处理结果
        
        Args:
            result: 文件处理结果
        """
        self.results.append(result)
        if result.success:
            self.success_count += 1
        else:
            self.error_count += 1
    
    def complete(self, total_time: float, wall_time: float, avg_time: float,
                 is_single_file: bool = False, result_filename: Optional[str] = None):
        """
        完成批次处理
        
        Args:
            total_time: 累计处理时间
            wall_time: 墙钟时间
            avg_time: 平均时间
            is_single_file: 是否为单文件模式
            result_filename: 单文件结果文件名（用于直接跳转）
        """
        self.end_time = datetime.now()
        self.update_progress(
            status='completed',
            current=self.total_files,
            total=self.total_files,
            success_count=self.success_count,
            error_count=self.error_count,
            percentage=100,
            total_time=round(total_time, 2),
            wall_time=round(wall_time, 2),
            avg_time=round(avg_time, 2),
            is_single_file=is_single_file,
            result_filename=result_filename
        )
        # 发送完成信号
        self.progress_queue.put('DONE')
    
    def get_sorted_results(self) -> List[Dict[str, Any]]:
        """
        获取按文件索引排序的结果列表
        
        Returns:
            List[Dict]: 排序后的结果列表
        """
        sorted_results = sorted(self.results, key=lambda x: x.file_idx)
        return [r.to_dict() for r in sorted_results]
    
    def get_batch_info(self) -> Dict[str, Any]:
        """
        获取批次信息
        
        Returns:
            Dict: 批次信息字典
        """
        total_time = sum(r.processing_time for r in self.results)
        wall_time = (self.end_time - self.start_time).total_seconds() if self.end_time and self.start_time else 0
        avg_time = total_time / len(self.results) if self.results else 0
        
        return {
            'batch_id': self.batch_id,
            'results': self.get_sorted_results(),
            'success_count': self.success_count,
            'error_count': self.error_count,
            'total_time': round(total_time, 2),
            'wall_time': round(wall_time, 2),
            'avg_time': round(avg_time, 2),
        }
    
    def is_expired(self, expiry_seconds: int = 7200) -> bool:
        """
        检查批次是否过期
        
        Args:
            expiry_seconds: 过期时间（秒），默认2小时
            
        Returns:
            bool: 是否过期
        """
        elapsed = (datetime.now() - self.created_at).total_seconds()
        return elapsed > expiry_seconds


class BatchContextManager:
    """
    批次上下文管理器 - 管理所有批次的上下文
    
    使用字典存储，但每个批次的数据是完全独立的。
    这个管理器只负责存储和检索，不涉及数据共享。
    """
    
    def __init__(self):
        # 使用普通字典存储，因为添加/删除操作只在主线程进行
        self._contexts: Dict[str, BatchContext] = {}
    
    def create(self, batch_id: str) -> BatchContext:
        """
        创建新的批次上下文
        
        Args:
            batch_id: 批次ID
            
        Returns:
            BatchContext: 新创建的批次上下文
        """
        context = BatchContext(batch_id)
        self._contexts[batch_id] = context
        return context
    
    def get(self, batch_id: str) -> Optional[BatchContext]:
        """
        获取批次上下文
        
        Args:
            batch_id: 批次ID
            
        Returns:
            BatchContext: 批次上下文，如果不存在返回 None
        """
        return self._contexts.get(batch_id)
    
    def remove(self, batch_id: str) -> bool:
        """
        移除批次上下文
        
        Args:
            batch_id: 批次ID
            
        Returns:
            bool: 是否成功移除
        """
        if batch_id in self._contexts:
            del self._contexts[batch_id]
            return True
        return False
    
    def cleanup_expired(self, expiry_seconds: int = 7200) -> List[str]:
        """
        清理过期的批次上下文
        
        Args:
            expiry_seconds: 过期时间（秒）
            
        Returns:
            List[str]: 被清理的批次ID列表
        """
        expired_ids = []
        for batch_id, context in list(self._contexts.items()):
            if context.is_expired(expiry_seconds):
                del self._contexts[batch_id]
                expired_ids.append(batch_id)
        return expired_ids
    
    def list_batches(self) -> List[str]:
        """
        列出所有批次ID
        
        Returns:
            List[str]: 批次ID列表
        """
        return list(self._contexts.keys())
