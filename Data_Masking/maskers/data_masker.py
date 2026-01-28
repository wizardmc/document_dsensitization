# 数据脱敏器 - 负责文本脱敏和恢复
#
# 重构说明（无锁并发设计）：
# 1. 移除了所有线程锁（_mapping_lock, _save_lock）
# 2. 使用发号器模式生成唯一ID，避免ID冲突
# 3. 任务切分在主线程完成，工作线程只执行纯计算任务
# 4. 每个请求/批次可以使用独立的发号器实例

import os
import re
import uuid
import pickle
import concurrent.futures
import tqdm
from typing import Dict, List, Tuple, Union, Optional, Any

from ..strategies import MaskingStrategy, ContextAwareStrategy
from ..NER_model import recognize_entities
from ..utils.id_generator import MaskIdGenerator, create_mask_id_generator


class DataMasker:
    """
    数据脱敏器 - 负责文本脱敏和恢复
    
    无锁并发设计：
    - 任务切分在主线程完成
    - 每个工作线程使用预分配的ID，互不干扰
    - 映射表在主线程中更新，无需加锁
    """
    def __init__(self, mapping_file: str = "masking_map.pkl", 
                 id_generator: Optional[MaskIdGenerator] = None):
        """
        初始化数据脱敏器
        
        Args:
            mapping_file: 映射表文件路径
            id_generator: 可选的掩码ID发号器，如果不提供则创建新实例
        """
        # 脱敏映射表文件路径
        self.mapping_file = mapping_file
        # 脱敏映射表 {脱敏后的文本: (原始文本, 实体类型)}
        self.mapping: Dict[str, Tuple[str, str]] = {}
        # 实体到掩码的映射表 {(原始文本, 实体类型): 脱敏后的文本}
        # 用于确保同一实体始终使用相同的掩码
        self.entity_to_mask: Dict[Tuple[str, str], str] = {}
        # 发号器实例 - 用于生成唯一的掩码ID（无锁）
        self._id_generator = id_generator or create_mask_id_generator()
        # 加载已有的映射表
        self._load_mapping()
        # 默认策略
        self.default_strategy = ContextAwareStrategy()
        # 类型策略映射
        self.type_strategies: Dict[str, MaskingStrategy] = {}
        # 正则表达式模式
        self.regex_patterns = {
            "PHONE": r'(?<!\d)(?:(?:1[3-9]\d{9})|(?:0\d{2,3}-?\d{7,8}))(?!\d)',  # 手机号和座机号
            "ID": r'(?<!\d)\d{17}[0-9Xx](?!\d)',  # 身份证号
            "BANK": r'(?<!\d)(?:\d{16}|\d{19})(?!\d)',  # 银行卡号
            "EMAIL": r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+',  # 电子邮箱
            "IP": r'(?:\d{1,3}\.){3}\d{1,3}',  # IPv4地址
            "DATE": r'\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?',  # 日期
            "TIME": r'\d{1,2}:\d{1,2}(:\d{1,2})?',  # 时间
            "MONEY": r'\d+(\.\d+)?元|\d+(\.\d+)?万元|\d+(\.\d+)?亿元|\d+(\.\d+)?美元|\d+(\.\d+)?欧元'  # 金额
        }
    
    def _load_mapping(self):
        """加载脱敏映射表"""
        if os.path.exists(self.mapping_file):
            try:
                with open(self.mapping_file, 'rb') as f:
                    data = pickle.load(f)
                    print(f"[DEBUG] 加载映射表: {self.mapping_file}")
                    print(f"[DEBUG] 映射表数据类型: {type(data)}")
                    
                    if isinstance(data, dict):
                        # 兼容旧版本，旧版本只保存了mapping
                        self.mapping = data
                        # 根据mapping重建entity_to_mask
                        self.entity_to_mask = {(original, entity_type): mask_id 
                                              for mask_id, (original, entity_type) in self.mapping.items()}
                        print(f"[DEBUG] 加载旧版本映射表: {len(self.mapping)} 条记录")
                    elif isinstance(data, tuple) and len(data) == 2:
                        # 新版本，保存了mapping和entity_to_mask
                        self.mapping, self.entity_to_mask = data
                        print(f"[DEBUG] 加载新版本映射表: {len(self.mapping)} 条记录")
                    elif isinstance(data, tuple) and len(data) == 3:
                        # 最新版本，包含自定义词汇映射
                        self.mapping, self.entity_to_mask, _ = data
                        print(f"[DEBUG] 加载最新版本映射表(含自定义词汇): {len(self.mapping)} 条记录")
                    else:
                        print(f"[DEBUG] 未知的映射表格式: {type(data)}")
                        self.mapping = {}
                        self.entity_to_mask = {}
            except Exception as e:
                print(f"加载脱敏映射表失败: {e}")
                self.mapping = {}
                self.entity_to_mask = {}
    
    def _save_mapping(self):
        """
        保存脱敏映射表
        
        注意：此方法应该只在主线程中调用，或者在所有工作线程完成后调用。
        无锁设计下，调用者需要确保不会有并发写入冲突。
        """
        try:
            # 确保目录存在
            mapping_dir = os.path.dirname(os.path.abspath(self.mapping_file))
            if mapping_dir:
                os.makedirs(mapping_dir, exist_ok=True)
            
            # 获取自定义词汇映射（如果默认策略是HybridContextStrategy）
            custom_replacements = {}
            strategy = self.default_strategy
            if hasattr(strategy, 'get_custom_replacements') and callable(getattr(strategy, 'get_custom_replacements')):
                custom_replacements = strategy.get_custom_replacements()
            
            # 直接保存，无需加锁（在单线程环境或所有工作线程完成后调用）
            with open(self.mapping_file, 'wb') as f:
                # 同时保存mapping、entity_to_mask和custom_replacements三个映射表
                pickle.dump((self.mapping, self.entity_to_mask, custom_replacements), f)
        except Exception as e:
            print(f"保存脱敏映射表失败: {e}")
    
    def set_strategy(self, entity_type: str, strategy: MaskingStrategy):
        """为特定实体类型设置脱敏策略"""
        self.type_strategies[entity_type] = strategy
    
    def set_default_strategy(self, strategy: MaskingStrategy):
        """设置默认脱敏策略"""
        self.default_strategy = strategy
        
    def get_default_strategy(self) -> MaskingStrategy:
        """获取当前默认脱敏策略"""
        return self.default_strategy
    
    def add_regex_pattern(self, entity_type: str, pattern: str):
        """添加正则表达式模式"""
        self.regex_patterns[entity_type] = pattern
    
    def _get_strategy(self, entity_type: str) -> MaskingStrategy:
        """获取特定实体类型的脱敏策略"""
        return self.type_strategies.get(entity_type, self.default_strategy)
    
    def _mask_entity(self, text: str, entity_type: str) -> str:
        """
        对单个实体进行脱敏
        
        注意：此方法在主线程中调用，用于查找已有映射或创建新映射。
        无锁设计下，所有实体的ID预分配在主线程完成。
        """
        entity_key = (text, entity_type)
        
        # 检查实体是否已存在于映射表中，确保同一实体始终使用相同的掩码
        if entity_key in self.entity_to_mask:
            return self.entity_to_mask[entity_key]
        
        strategy = self._get_strategy(entity_type)
        masked_text = strategy.mask(text, entity_type) if isinstance(strategy, ContextAwareStrategy) else strategy.mask(text)
        
        # 使用发号器生成唯一标识符，格式: __MASKED_{entity_type.lower()}_{unique_id}__
        unique_id = self._id_generator.next_mask_id(entity_type)
        
        # 保存映射关系
        self.mapping[unique_id] = (text, entity_type)
        # 保存实体到掩码的映射，确保同一实体始终使用相同的掩码
        self.entity_to_mask[entity_key] = unique_id
        
        return unique_id
    
    def _prepare_entity_masks(self, entities: List[Dict[str, Any]]) -> Dict[Tuple[str, str], str]:
        """
        预先为所有实体分配掩码ID（在主线程中完成）
        
        这是无锁并发设计的核心：
        - 主线程负责所有ID的分配
        - 工作线程只使用预分配的ID进行替换
        
        Args:
            entities: 实体列表
            
        Returns:
            Dict: 实体到掩码的映射
        """
        entity_masks = {}
        for entity in entities:
            entity_text = entity["span"]
            entity_type = entity["type"]
            entity_key = (entity_text, entity_type)
            
            # 如果还没有分配掩码，分配一个新的
            if entity_key not in entity_masks:
                entity_masks[entity_key] = self._mask_entity(entity_text, entity_type)
        
        return entity_masks
    
    def _find_regex_entities(self, text: str) -> List[Dict[str, Any]]:
        """使用正则表达式查找额外的实体"""
        entities = []
        
        for entity_type, pattern in self.regex_patterns.items():
            for match in re.finditer(pattern, text):
                entities.append({
                    "type": entity_type,
                    "start": match.start(),
                    "end": match.end(),
                    "span": match.group(),
                    "prob": 1.0  # 正则匹配的确定性为1
                })
        
        return entities
    
    def mask_text(self, text: str, save_mapping: bool = True, num_workers: int = 4, enable_parallel: bool = False, progress_callback: Optional[callable] = None) -> str:
        """
        对文本进行脱敏处理
        
        无锁并发设计：
        1. NER识别阶段：可以并发调用远端模型
        2. ID分配阶段：在主线程中预先为所有实体分配掩码ID
        3. 替换阶段：使用预分配的ID进行替换（无锁，无竞争）
        
        参数:
            text (str): 待脱敏的文本
            save_mapping (bool): 是否保存映射表，默认为True
            num_workers (int): 并行处理的工作线程数，默认为4
            enable_parallel (bool): 是否启用并行处理，默认为False
            progress_callback (callable): 进度回调函数，接收参数(current, total, stage)
        
        返回:
            str: 脱敏后的文本
        """
        # 使用NER模型识别实体，启用并行处理以提高远端模型调用速度
        ner_result = recognize_entities(
            text, 
            save_to_file=False, 
            num_workers=num_workers, 
            enable_parallel=enable_parallel,
            progress_callback=progress_callback
        )
        entities = ner_result.get("output", [])
        
        # 使用正则表达式查找额外的实体
        regex_entities = self._find_regex_entities(text)
        
        # 合并实体列表
        all_entities = entities + regex_entities
        
        if not all_entities:
            return text
        
        # ===== 核心：在主线程中预先分配所有掩码ID =====
        # 这样工作线程就不需要竞争资源，也不需要锁
        entity_masks = self._prepare_entity_masks(all_entities)
        
        # 构建实体位置信息列表（纯数据处理，可以直接在主线程完成）
        entities_with_position = []
        for entity in all_entities:
            entity_text = entity["span"]
            entity_type = entity["type"]
            entity_key = (entity_text, entity_type)
            
            entities_with_position.append({
                "start": entity["start"],
                "end": entity["end"],
                "original": entity_text,
                "masked": entity_masks[entity_key]
            })
        
        # 按位置从后往前排序（从大到小），这样替换时不会影响前面的位置
        entities_with_position.sort(key=lambda x: x["start"], reverse=True)
        
        # 从后往前执行替换（这个过程很快，不需要并发）
        masked_text = text
        for entity_info in entities_with_position:
            start = entity_info["start"]
            end = entity_info["end"]
            masked_entity = entity_info["masked"]
            
            # 使用切片替换，确保只替换指定位置的文本
            masked_text = masked_text[:start] + masked_entity + masked_text[end:]
        
        # 保存映射表（在主线程中完成，无需加锁）
        if save_mapping:
            self._save_mapping()
        
        return masked_text
    
    def get_masked_entities(self, masked_text: str) -> Dict[str, Tuple[str, str]]:
        """
        获取脱敏实体信息
        
        参数:
            masked_text (str): 脱敏后的文本
        
        返回:
            Dict[str, Tuple[str, str]]: 脱敏标记到原始文本和实体类型的映射
        """
        # 查找所有脱敏标记 - 支持多种格式：
        # 1. 旧格式 __MASKED_[hash]__ 
        # 2. 英文类型名格式 __MASKED_[type]_[hash]__
        # 3. 中文类型名格式 __MASKED_[中文类型]_[hash]__ (如 __MASKED_机构名_d43ed339__)
        # 4. 新发号器格式 __MASKED_[type]_[instance_id][counter]__
        pattern = r'__MASKED_(?:[\u4e00-\u9fa5a-zA-Z]+_)?[0-9a-f]{8}__'
        masked_ids = re.findall(pattern, masked_text)
        
        # 创建结果字典（无锁读取，因为在单一请求上下文中操作）
        result = {}
        for masked_id in masked_ids:
            if masked_id in self.mapping:
                result[masked_id] = self.mapping[masked_id]
        
        # 调试信息
        print(f"[DEBUG] 找到脱敏标记数量: {len(masked_ids)}")
        print(f"[DEBUG] 在映射表中找到的标记数量: {len(result)}")
        if len(masked_ids) > 0 and len(result) == 0:
            print(f"[DEBUG] 映射表类型: {type(self.mapping)}")
            print(f"[DEBUG] 映射表大小: {len(self.mapping)}")
            print(f"[DEBUG] 映射表示例: {list(self.mapping.items())[:2] if len(self.mapping) > 0 else '空'}")
            print(f"[DEBUG] 脱敏标记示例: {masked_ids[:3] if len(masked_ids) > 0 else '空'}")
        
        return result
        
    def unmask_text(self, masked_text: str, num_workers: int = 4, enable_parallel: bool = False) -> str:
        """
        恢复脱敏后的文本
        
        无锁设计：映射表查询在主线程中预先完成，替换操作是纯字符串处理。
        
        参数:
            masked_text (str): 脱敏后的文本
            num_workers (int): 并行处理的工作线程数，默认为4
            enable_parallel (bool): 是否启用并行处理，默认为False
        
        返回:
            str: 恢复后的文本
        """
        # 首先尝试使用策略类的unmask方法恢复自定义脱敏词
        # 这样可以处理HybridContextStrategy中的自定义替换
        strategy = self.default_strategy
        if hasattr(strategy, 'unmask') and callable(getattr(strategy, 'unmask')):
            # 确保策略类加载了最新的映射表
            if hasattr(strategy, '_load_mapping') and callable(getattr(strategy, '_load_mapping')):
                strategy._load_mapping()
            # 使用策略类的unmask方法先处理一遍
            masked_text = strategy.unmask(masked_text)
        
        # 查找所有脱敏标记 - 支持多种格式：
        # 1. 旧格式 __MASKED_[hash]__ 
        # 2. 英文类型名格式 __MASKED_[type]_[hash]__
        # 3. 中文类型名格式 __MASKED_[中文类型]_[hash]__ (如 __MASKED_机构名_d43ed339__)
        # 4. 新发号器格式 __MASKED_[type]_[instance_id][counter]__
        pattern = r'__MASKED_(?:[\u4e00-\u9fa5a-zA-Z]+_)?[0-9a-f]{8}__'
        masked_ids = re.findall(pattern, masked_text)
        
        # 如果没有脱敏标记，直接返回原文本
        if not masked_ids:
            return masked_text
        
        # ===== 主线程中预先查询所有映射关系 =====
        # 这样就不需要在替换时加锁
        replacements = {}
        for masked_id in set(masked_ids):  # 使用 set 去重
            if masked_id in self.mapping:
                original_text, _ = self.mapping[masked_id]
                replacements[masked_id] = original_text
            else:
                replacements[masked_id] = masked_id  # 找不到则保持原样
        
        # 使用预查询的映射进行替换（纯字符串操作，无锁）
        def replace_masked(match):
            masked_id = match.group(0)
            return replacements.get(masked_id, masked_id)
        
        # 使用正则表达式替换所有脱敏标记
        unmasked_text = re.sub(pattern, replace_masked, masked_text)
        
        return unmasked_text