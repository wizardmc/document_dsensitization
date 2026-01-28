"""
发号器模块 - 无锁的唯一ID生成器

使用 itertools.count 提供线程安全的原子计数器，
每个线程可以独立获取不冲突的ID，无需使用锁。
"""

import itertools
import uuid
from typing import Dict, Any
from datetime import datetime


class IdGenerator:
    """
    无锁发号器 - 使用原子计数器生成唯一ID
    
    每个发号器实例维护自己的计数器，不同的发号器实例之间互不干扰。
    线程可以直接调用 next_id() 获取下一个ID，无需加锁。
    """
    
    def __init__(self, prefix: str = "", start: int = 0):
        """
        初始化发号器
        
        Args:
            prefix: ID前缀，用于区分不同类型的ID
            start: 起始计数值
        """
        self._counter = itertools.count(start)
        self._prefix = prefix
        # 为这个发号器实例生成唯一标识
        self._instance_id = uuid.uuid4().hex[:8]
    
    def next_id(self) -> str:
        """
        获取下一个唯一ID（线程安全，无锁）
        
        Returns:
            str: 唯一ID，格式为 {prefix}_{instance_id}_{counter}
        """
        count = next(self._counter)
        if self._prefix:
            return f"{self._prefix}_{self._instance_id}_{count:08d}"
        return f"{self._instance_id}_{count:08d}"
    
    def next_int(self) -> int:
        """
        获取下一个唯一整数ID（线程安全，无锁）
        
        Returns:
            int: 唯一整数ID
        """
        return next(self._counter)


class MaskIdGenerator(IdGenerator):
    """
    掩码ID发号器 - 专门用于生成脱敏掩码ID
    
    生成格式：__MASKED_{entity_type}_{unique_id}__
    """
    
    def __init__(self):
        super().__init__(prefix="", start=0)
    
    def next_mask_id(self, entity_type: str) -> str:
        """
        生成脱敏掩码ID
        
        Args:
            entity_type: 实体类型
            
        Returns:
            str: 掩码ID，格式为 __MASKED_{entity_type}_{unique_id}__
        """
        count = next(self._counter)
        # 使用实例ID的前4位 + 计数器的4位hex，确保8位且唯一
        unique_part = f"{self._instance_id[:4]}{count:04x}"
        return f"__MASKED_{entity_type.lower()}_{unique_part}__"


class BatchIdGenerator:
    """
    批次ID发号器 - 用于生成批次相关的唯一ID
    """
    
    def __init__(self):
        self._counter = itertools.count(0)
    
    def next_batch_id(self) -> str:
        """
        生成批次ID
        
        Returns:
            str: 批次ID，格式为 {timestamp}_{uuid}_{counter}
        """
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        unique_id = uuid.uuid4().hex[:8]
        count = next(self._counter)
        return f"{timestamp}_{unique_id}_{count:04d}"


# 全局批次发号器（用于生成批次ID）
_batch_id_generator = BatchIdGenerator()


def get_batch_id() -> str:
    """
    获取下一个批次ID（全局发号器）
    
    Returns:
        str: 唯一的批次ID
    """
    return _batch_id_generator.next_batch_id()


def create_mask_id_generator() -> MaskIdGenerator:
    """
    创建一个新的掩码ID发号器实例
    
    每个请求/批次应该创建自己的发号器实例，
    这样不同请求之间完全独立，互不干扰。
    
    Returns:
        MaskIdGenerator: 新的发号器实例
    """
    return MaskIdGenerator()
