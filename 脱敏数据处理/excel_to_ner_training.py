#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Excel数据转NER训练数据集
将Excel中的企业信息转换为命名实体识别的训练数据格式
"""

import pandas as pd
import json
import random
import re
from typing import List, Dict, Tuple, Optional
import argparse
from pathlib import Path
import requests
import time


# 定义实体类型映射
COLUMN_TO_ENTITY_TYPE = {
    "公司名称": "公司/机构名称",
    "公司简称": "公司/机构名称",  # 新增简称类型
    "法定代表人": "人名",
    "有效手机号": "手机号",
    "更多电话": "电话号",
    "注册资本": "金额数字",
    "成立日期": "成立日期",
    "所属省份": "省份名称",
    "所属城市": "城市名称",
    "所属区县": "区县名称",
    "注册地址": "地址",
    "通信地址": "地址",
    "统一社会信用代码": "统一社会信用代码",
    "纳税人识别号": "纳税人识别号",
    "组织机构代码": "组织机构代码",
    "网址": "网址",
    "邮箱": "邮箱",
    "其他邮箱": "邮箱",
    "实缴资本": "金额数字",
}

# 文本模板库
TEXT_TEMPLATES = [
    # 合同开头类
    '{公司名称}（以下简称"甲方"或"{公司简称}"），法定代表人{法定代表人}，注册地址{注册地址}。联系电话：{有效手机号}，邮箱：{邮箱}。',
    '{公司简称}，成立于{成立日期}，注册资本{注册资本}，位于{所属省份}{所属城市}{所属区县}，详细地址：{注册地址}。',
    '甲方：{公司名称}，统一社会信用代码：{统一社会信用代码}，法定代表人：{法定代表人}，联系方式：{有效手机号}。',
    '{公司简称}是一家位于{所属城市}的企业，成立日期为{成立日期}，注册资本为{注册资本}，法定代表人为{法定代表人}。',
    '{公司简称}（简称"甲方"或"{公司简称}"）签署，地址：{注册地址}，电话：{有效手机号}，邮箱：{邮箱}。',

    # 企业信息介绍类
    '{公司简称}（以下简称"甲方"或"{公司简称}"），注册于{所属省份}{所属城市}，统一社会信用代码为{统一社会信用代码}，组织机构代码为{组织机构代码}。',
    '企业名称：{公司名称}，纳税人识别号：{纳税人识别号}，注册地址：{注册地址}，联系邮箱：{邮箱}。',
    '{法定代表人}担任{公司名称}的法定代表人，公司注册资本{注册资本}，实缴资本{实缴资本}。',
    '{公司简称}位于{所属省份}{所属城市}{所属区县}，通信地址：{通信地址}，官网：{网址}。',
    '根据工商登记信息，{公司简称}成立于{成立日期}，法定代表人{法定代表人}，联系电话{更多电话}。',

    # 商务往来类
    '收款单位：{公司名称}（以下简称"甲方"或"{公司简称}"），开户行账号请联系{有效手机号}或发送邮件至{邮箱}获取。',
    '{公司简称}（统一社会信用代码：{统一社会信用代码}）于{成立日期}在{所属城市}成立，注册资本{注册资本}。',
    '供应商信息：{公司名称}，地址{注册地址}，联系人{法定代表人}，电话{有效手机号}。',
    '{公司简称}，法人{法定代表人}，位于{所属省份}{所属城市}，电话{有效手机号}，邮箱{邮箱}。',
    '客户单位{公司简称}，注册地{注册地址}，社会信用代码{统一社会信用代码}，联系方式{有效手机号}。',

    # 发票信息类
    '开票信息：名称{公司名称}（以下简称"甲方"或"{公司简称}"），纳税人识别号{纳税人识别号}，地址{注册地址}，电话{有效手机号}。',
    '发票抬头：{公司简称}，税号：{纳税人识别号}，地址：{注册地址}。',
    '{公司简称}的增值税专用发票信息如下：纳税人识别号{纳税人识别号}，注册地址{注册地址}，联系电话{有效手机号}。',

    # 简短信息类
    '{公司名称}（以下简称"{公司简称}"），{法定代表人}，{有效手机号}。',
    '{公司简称}位于{注册地址}，联系邮箱{邮箱}。',
    '{法定代表人}是{公司名称}的法定代表人。',
    '{公司简称}的官网是{网址}，邮箱是{邮箱}。',
    '{公司简称}成立于{成立日期}，位于{所属城市}。',

    # 复杂信息类
    '{公司名称}（以下简称"甲方"），统一社会信用代码：{统一社会信用代码}，组织机构代码：{组织机构代码}，纳税人识别号：{纳税人识别号}。法定代表人：{法定代表人}，注册地址：{注册地址}，通信地址：{通信地址}。联系电话：{有效手机号}，传真：{更多电话}，邮箱：{邮箱}，网址：{网址}。公司成立于{成立日期}，注册资本{注册资本}，实缴资本{实缴资本}，位于{所属省份}{所属城市}{所属区县}。',

    # 包含简称的新模板
    '{公司名称}（以下简称"{公司简称}"），法定代表人{法定代表人}，注册地址{注册地址}。联系电话：{有效手机号}。',
    '{公司简称}成立于{成立日期}，注册资本{注册资本}，位于{所属城市}。',
    '供应商{公司简称}，地址{注册地址}，联系人{法定代表人}，电话{有效手机号}。',
    '{公司简称}是一家位于{所属城市}的企业，成立日期为{成立日期}，法定代表人为{法定代表人}。',
    '合作方{公司简称}，统一社会信用代码：{统一社会信用代码}，联系方式：{有效手机号}。',
    '{公司简称}的官网是{网址}，邮箱是{邮箱}。',
    '开票信息：名称{公司名称}（{公司简称}），纳税人识别号{纳税人识别号}，地址{注册地址}。',
    '{公司简称}位于{所属省份}{所属城市}，通信地址：{通信地址}。',
    '客户{公司简称}，注册地{注册地址}，社会信用代码{统一社会信用代码}。',
    '{法定代表人}是{公司简称}的法定代表人，联系电话{有效手机号}。',
]

# =============================================================================
# 负样本模板库 - 用于训练模型识别"不是实体"的文本
# =============================================================================
NEGATIVE_SAMPLES = [
    # ===== 合同通用条款类 =====
    "本合同一式两份，双方各执一份，具有同等法律效力。",
    "双方协商一致，同意按照以下条款执行。",
    "如有争议，双方应友好协商解决。",
    "本协议自签订之日起生效。",
    "以上内容经双方确认无误。",
    "本合同未尽事宜，双方可另行协商补充。",
    "合同附件与正文具有同等法律效力。",
    "任何一方不得擅自变更或解除本合同。",
    "本合同的修改须经双方书面同意。",
    "甲方和乙方应严格履行各自的义务。",
    "双方应本着诚实信用的原则履行合同。",
    "合同期满后，双方可协商续签。",
    "本合同自双方签字盖章后生效。",
    "甲乙双方经友好协商，达成如下协议。",
    "本协议一式三份，甲方持两份，乙方持一份。",
    
    # ===== 格式说明类（高风险误识别）=====
    "中文按字标注，英文和数字按词或子词均可。",
    "文档格式支持Word、PDF、OCR等。",
    "甲方、乙方这种不是简称。",
    "以下简称仅供参考。",
    "法定代表人授权委托书。",
    "请按照标准格式填写表格。",
    "文件格式要求为PDF或Word格式。",
    "表格中的信息仅供参考。",
    "请使用中文填写以下内容。",
    "英文名称可选填。",
    "数据格式必须符合规范要求。",
    "文档需要OCR识别后才能处理。",
    "Word文档请转换为PDF格式提交。",
    "格式不符合要求的将被退回。",
    "中英文对照版本以中文为准。",
    
    # ===== 操作说明类 =====
    "请在规定时间内提交材料。",
    "详细信息请参阅附件。",
    "如需修改请联系管理员。",
    "请按照要求填写完整信息。",
    "资料不完整的将不予受理。",
    "请确保信息的真实性和准确性。",
    "审核通过后将以短信形式通知。",
    "具体操作步骤请参考操作手册。",
    "如有疑问请咨询客服人员。",
    "请仔细阅读以下注意事项。",
    "材料提交后不可修改。",
    "请保留好相关凭证以备查验。",
    "逾期未提交视为自动放弃。",
    "请按照模板要求填写申请表。",
    "在线填写完成后请打印签字。",
    
    # ===== 法律条款类 =====
    "违约责任按照相关法律法规执行。",
    "保密条款适用于合同有效期内。",
    "不可抗力因素导致的损失双方均不承担责任。",
    "争议解决方式为仲裁或诉讼。",
    "本合同受中华人民共和国法律管辖。",
    "任何违约行为将承担相应法律责任。",
    "知识产权归属按照法律规定执行。",
    "保密期限为合同终止后三年内。",
    "违约金按照合同总金额的百分之十计算。",
    "因不可抗力导致合同无法履行的，双方互不追责。",
    "本合同项下的权利义务不得转让。",
    "合同纠纷由签订地人民法院管辖。",
    "对于争议事项，双方应首先协商解决。",
    "本合同的解释权归甲方所有。",
    "法律法规另有规定的，从其规定。",
    
    # ===== 通用描述类 =====
    "以上为本次会议的主要内容。",
    "详见附件所列清单。",
    "具体事宜另行通知。",
    "特此说明。",
    "此致敬礼。",
    "谨此声明。",
    "以下为详细说明。",
    "请悉知。",
    "请查收。",
    "请知悉。",
    "请予以配合。",
    "请按时完成。",
    "以上内容仅供参考。",
    "请务必遵守相关规定。",
    "如有变动另行通知。",
    
    # ===== 时间相关但非日期实体 =====
    "工作日内完成审批。",
    "节假日顺延。",
    "营业时间为上午九点至下午五点。",
    "周一至周五正常办公。",
    "每月最后一个工作日汇总。",
    "年度报告应于次年一月提交。",
    "季度考核按季度末进行。",
    "合同有效期为一年。",
    "试用期三个月。",
    "保修期为两年。",
    
    # ===== 金额相关但非实体的描述 =====
    "费用由甲方承担。",
    "税费另计。",
    "价格包含运费。",
    "金额以实际结算为准。",
    "超出部分费用自理。",
    "免费提供技术支持。",
    "成本由双方分摊。",
    "预算有限，请节约使用。",
    "报销需提供正规发票。",
    "费用标准按照公司规定执行。",
    
    # ===== 触发词相关但非实体 =====
    "甲方承担主要责任。",
    "乙方负责具体执行。",
    "以下简称为便于表述。",
    "法定代表人需亲自签字。",
    "住所地以营业执照为准。",
    "别名规则暂不适用。",
    "触发词需要重新定义。",
    "机构名应使用全称。",
    "操作流程按规定执行。",
    "语言要求为中文。",
    
    # ===== 文档处理相关 =====
    "文档扫描后上传系统。",
    "原件需要存档备查。",
    "复印件需加盖公章。",
    "电子版和纸质版同时提交。",
    "档案保管期限为十年。",
    "文件命名请使用统一格式。",
    "附件大小不超过十兆。",
    "支持批量导入功能。",
    "数据导出为Excel格式。",
    "系统自动备份数据。",
    
    # ===== 混淆性强的短句 =====
    "信息安全需要重视。",
    "数据保护是首要任务。",
    "隐私权受法律保护。",
    "实名认证后方可使用。",
    "账户需要绑定手机。",
    "验证码有效期五分钟。",
    "密码需要定期修改。",
    "权限管理由管理员负责。",
    "登录失败请重试。",
    "网络异常请稍后再试。",
]

# 混淆样本 - 包含类似实体格式但不应该被识别的文本
CONFUSING_SAMPLES_TEMPLATES = [
    # 含有"甲方""乙方"等触发词但不是实体
    ("甲方应按照乙方要求提供相关材料。", []),
    ("乙方有权对甲方的工作进行监督检查。", []),
    ("甲乙双方应共同遵守本协议约定。", []),
    ("法定代表人变更应及时通知对方。", []),
    ("以下简称条款仅适用于本合同。", []),
    
    # 含有类似地址格式但不是实体
    ("住所地变更需提前三十日书面通知。", []),
    ("注册地与经营地不一致的情况。", []),
    ("送达地址以本合同记载为准。", []),
    ("办公地点可根据需要调整。", []),
    
    # 含有类似公司名称格式但不是实体
    ("有限公司和股份公司的区别。", []),
    ("集团公司的组织架构说明。", []),
    ("子公司与分公司的法律地位不同。", []),
    ("科技公司的发展前景广阔。", []),
    ("建设工程公司资质要求。", []),
    
    # 含有数字但不是金额/电话
    ("第一条至第十条为总则部分。", []),
    ("共计五十页，请逐页查阅。", []),
    ("产品型号为ABC-123。", []),
    ("版本号更新至2.0版本。", []),
    ("楼层为一至五层。", []),
    
    # 文档格式和工具名称
    ("Word文档格式要求说明。", []),
    ("PDF文件不可编辑。", []),
    ("Excel表格模板下载。", []),
    ("OCR识别准确率说明。", []),
    ("PPT演示文稿制作要点。", []),
    
    # 语言和标注相关
    ("中文标注规范说明。", []),
    ("英文翻译需经审核。", []),
    ("语言表述应简洁明了。", []),
    ("操作说明请参阅手册。", []),
    ("触发词列表见附录。", []),
]


# ============================================================
# 大模型API配置 - 请在此处填写您的配置信息
# ============================================================
LLM_CONFIG = {
    "api_base": "https://dashscope.aliyuncs.com/compatible-mode/v1",          # API地址，例如: "https://api.openai.com/v1"
    "api_key": "sk-cf39b950c0f440b2a0888732b39610ab",           # API密钥
    "model_name": "qwen-flash-2025-07-28",        # 模型名称，例如: "gpt-3.5-turbo"
    "temperature": 0.3,      # 温度参数，控制生成的随机性
    "max_tokens": 50,        # 最大生成token数
    "timeout": 30,           # 请求超时时间（秒）
}
# ============================================================


class LLMClient:
    """
    大模型API客户端，用于生成公司简称
    """

    def __init__(self):
        """
        初始化LLM客户端，使用文件内的配置
        """
        self.config = self._validate_config()
        if self.config:
            self.api_base = LLM_CONFIG["api_base"]
            self.api_key = LLM_CONFIG["api_key"]
            self.model_name = LLM_CONFIG["model_name"]
            self.temperature = LLM_CONFIG["temperature"]
            self.max_tokens = LLM_CONFIG["max_tokens"]
            self.timeout = LLM_CONFIG["timeout"]

    def _validate_config(self) -> bool:
        """验证配置是否有效"""
        if not LLM_CONFIG["api_base"]:
            print("警告：未配置 api_base，将不生成公司简称")
            return False
        if not LLM_CONFIG["api_key"]:
            print("警告：未配置 api_key，将不生成公司简称")
            return False
        if not LLM_CONFIG["model_name"]:
            print("警告：未配置 model_name，将不生成公司简称")
            return False
        return True

    def generate_company_abbreviation(self, company_name: str) -> Optional[str]:
        """
        使用大模型生成公司简称

        Args:
            company_name: 完整公司名称

        Returns:
            生成的公司简称，失败时返回None
        """
        if not self.config:
            return None

        system_prompt = (
            "你是一个专业的企业信息处理助手。请根据完整的公司名称生成合适的简称。"
            "简称规则：1. 保留核心业务词汇；2. 去除地名、法律形式等；3. 长度控制在2-3个字符；"
            "4. 保持可识别性。注意：不要生成通用词如'甲方'、'乙方'等。"
            "例如：青海星联供应链管理有限公司 -> 星联。"
        )

        user_prompt = f"请为公司'{company_name}'生成一个简称，只返回简称本身，不要解释。"

        try:
            headers = {
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json"
            }

            data = {
                "model": self.model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                "temperature": self.temperature,
                "max_tokens": self.max_tokens
            }

            response = requests.post(
                f"{self.api_base}/chat/completions",
                headers=headers,
                json=data,
                timeout=self.timeout
            )

            print(f"API响应状态: {response.status_code}")
            if response.status_code != 200:
                print(f"API错误响应: {response.text}")
                return None

            if response.status_code == 200:
                result = response.json()
                print(f"API响应内容: {result}")
                if "choices" in result and len(result["choices"]) > 0:
                    abbreviation = result["choices"][0]["message"]["content"].strip()
                    # 简单验证：不应该是通用称谓
                    if abbreviation not in ["甲方", "乙方", "公司", "企业", "机构"]:
                        return abbreviation

            print(f"警告：为公司 {company_name} 生成简称失败")
            return None

        except Exception as e:
            print(f"警告：调用大模型API失败: {e}")
            return None

    def generate_with_retry(self, company_name: str, max_retries: int = 3) -> Optional[str]:
        """
        带重试机制的简称生成

        Args:
            company_name: 公司名称
            max_retries: 最大重试次数

        Returns:
            生成的简称
        """
        for attempt in range(max_retries):
            try:
                abbreviation = self.generate_company_abbreviation(company_name)
                if abbreviation:
                    return abbreviation
                time.sleep(1)  # 等待1秒后重试
            except Exception as e:
                if attempt == max_retries - 1:
                    print(f"生成简称最终失败: {e}")
                continue
        return None


def clean_value(value) -> Optional[str]:
    """清理数据值，处理NaN和空值"""
    if pd.isna(value) or value is None:
        return None
    value = str(value).strip()
    if value in ['', 'nan', 'None', '-', '--', 'N/A', 'n/a']:
        return None
    return value


def create_negative_training_sample(text: str, entities: List[Dict] = None) -> Dict:
    """
    创建负样本训练数据（不包含实体或包含混淆实体的样本）
    
    Args:
        text: 输入文本
        entities: 实体列表，默认为空列表
        
    Returns:
        训练样本字典
    """
    if entities is None:
        entities = []
    
    system_prompt = (
        "你是一个专业的命名实体识别助手。请识别文本中的敏感信息，包括："
        "公司/机构名称、人名、手机号、电话号、金额数字、成立日期、省份名称、"
        "城市名称、区县名称、地址、统一社会信用代码、纳税人识别号、组织机构代码、"
        "网址、邮箱。注意：甲方、乙方这种不是简称，但企业的真实简称（如华为、腾讯、"
        "阿里等）应该被识别为公司/机构名称。"
    )
    
    user_prompt = (
        "请识别以下文本中的实体信息，返回JSON格式，包含字段："
        "span(实体文本), type(实体类型), start(起始位置), end(结束位置)。\n"
        f"文本：{text}"
    )
    
    assistant_response = json.dumps(entities, ensure_ascii=False)
    
    return {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": assistant_response}
        ]
    }


def generate_negative_samples(num_samples: int = 100) -> List[Dict]:
    """
    生成负样本训练数据
    
    Args:
        num_samples: 需要生成的负样本数量
        
    Returns:
        负样本列表
    """
    negative_samples = []
    
    # 从纯负样本中选择
    pure_negative_count = min(num_samples // 2, len(NEGATIVE_SAMPLES))
    selected_negatives = random.sample(NEGATIVE_SAMPLES, pure_negative_count)
    for text in selected_negatives:
        sample = create_negative_training_sample(text, [])
        negative_samples.append(sample)
    
    # 从混淆样本中选择
    confusing_count = min(num_samples - pure_negative_count, len(CONFUSING_SAMPLES_TEMPLATES))
    selected_confusing = random.sample(CONFUSING_SAMPLES_TEMPLATES, confusing_count)
    for text, entities in selected_confusing:
        sample = create_negative_training_sample(text, entities)
        negative_samples.append(sample)
    
    # 如果还需要更多样本，重复使用
    while len(negative_samples) < num_samples:
        if random.random() < 0.5 and NEGATIVE_SAMPLES:
            text = random.choice(NEGATIVE_SAMPLES)
            sample = create_negative_training_sample(text, [])
        else:
            text, entities = random.choice(CONFUSING_SAMPLES_TEMPLATES)
            sample = create_negative_training_sample(text, entities)
        negative_samples.append(sample)
    
    return negative_samples[:num_samples]


def find_all_occurrences(text: str, substring: str) -> List[int]:
    """找到所有子字符串出现的位置"""
    positions = []
    start = 0
    while True:
        pos = text.find(substring, start)
        if pos == -1:
            break
        positions.append(pos)
        start = pos + 1
    return positions


def generate_text_and_entities(row: pd.Series, template: str) -> Tuple[Optional[str], List[Dict]]:
    """
    根据模板和数据行生成文本和实体标注
    
    Args:
        row: Excel中的一行数据
        template: 文本模板
        
    Returns:
        生成的文本和实体列表
    """
    # 找出模板中需要的字段
    required_fields = re.findall(r'\{(\w+)\}', template)
    
    # 检查是否所有必需字段都有有效值
    field_values = {}
    for field in required_fields:
        if field not in row.index:
            return None, []
        value = clean_value(row.get(field))
        if value is None:
            return None, []
        field_values[field] = value
    
    # 生成文本
    text = template
    entities = []
    
    # 按字段在模板中出现的顺序处理，以正确计算位置
    # 先替换所有占位符，同时记录实体信息
    for field in required_fields:
        value = field_values[field]
        placeholder = "{" + field + "}"
        
        # 找到占位符位置
        pos = text.find(placeholder)
        if pos == -1:
            continue
            
        # 替换占位符
        text = text[:pos] + value + text[pos + len(placeholder):]
        
        # 记录实体
        entity_type = COLUMN_TO_ENTITY_TYPE.get(field)
        if entity_type:
            entities.append({
                "span": value,
                "type": entity_type,
                "start": pos,
                "end": pos + len(value)
            })
    
    # 按start位置排序
    entities.sort(key=lambda x: x["start"])
    
    return text, entities


def create_training_sample(text: str, entities: List[Dict]) -> Dict:
    """
    创建训练样本
    
    Args:
        text: 输入文本
        entities: 实体列表
        
    Returns:
        训练样本字典
    """
    system_prompt = (
        "你是一个专业的命名实体识别助手。请识别文本中的敏感信息，包括："
        "公司/机构名称、人名、手机号、电话号、金额数字、成立日期、省份名称、"
        "城市名称、区县名称、地址、统一社会信用代码、纳税人识别号、组织机构代码、"
        "网址、邮箱。注意：甲方、乙方这种不是简称，但企业的真实简称（如华为、腾讯、"
        "阿里等）应该被识别为公司/机构名称。"
    )
    
    user_prompt = (
        "请识别以下文本中的实体信息，返回JSON格式，包含字段："
        "span(实体文本), type(实体类型), start(起始位置), end(结束位置)。\n"
        f"文本：{text}"
    )
    
    assistant_response = json.dumps(entities, ensure_ascii=False)
    
    return {
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
            {"role": "assistant", "content": assistant_response}
        ]
    }


def process_excel(excel_path: str, output_path: str, samples_per_row: int = 3, header_row: int = None, enable_abbreviation: bool = True, max_rows: int = None, negative_ratio: float = 0.2):
    """
    处理Excel文件，生成训练数据（增量写入模式）

    Args:
        excel_path: Excel文件路径
        output_path: 输出JSONL文件路径
        samples_per_row: 每行数据生成的样本数量
        header_row: 表头所在行号（0-based），None表示自动检测
        enable_abbreviation: 是否启用公司简称生成
        max_rows: 最多处理多少行数据，None表示处理所有行
        negative_ratio: 负样本占比，默认20%
    """
    print(f"读取Excel文件: {excel_path}")

    # 初始化LLM客户端（用于生成公司简称）
    llm_client = None
    if enable_abbreviation:
        llm_client = LLMClient()
        if not llm_client.config:
            print("警告：LLM配置失败，将不生成公司简称")
            llm_client = None
        else:
            print("LLM客户端初始化成功，将为公司生成简称")

    # 先读取Excel检测表头位置
    if header_row is None:
        # 自动检测表头行：查找包含"公司名称"的行
        df_raw = pd.read_excel(excel_path, header=None, nrows=10)
        header_row = 0
        for idx, row in df_raw.iterrows():
            row_values = [str(v) for v in row.values if pd.notna(v)]
            if any('公司名称' in v for v in row_values):
                header_row = idx
                print(f"检测到表头在第 {header_row + 1} 行")
                break
    
    # 读取Excel，使用检测到的表头行
    df = pd.read_excel(excel_path, header=header_row)
    total_rows = len(df)
    print(f"共读取 {total_rows} 行数据")
    print(f"列名: {list(df.columns)}")
    
    # 限制处理行数
    if max_rows is not None:
        df = df.head(max_rows)
        print(f"将处理前 {len(df)} 行数据")
    
    success_count = 0
    abbreviation_cache = {}  # 缓存已生成的简称
    
    # 使用追加模式打开文件，每处理完一行就写入
    # 如果文件已存在，先清空
    with open(output_path, 'w', encoding='utf-8') as f:
        pass  # 清空文件
    
    print(f"\n开始处理，每行处理完立即写入 {output_path}")
    print("-" * 50)

    for idx, row in df.iterrows():
        row_samples = []  # 当前行生成的样本
        
        # 生成公司简称（如果启用）
        enhanced_row = row.copy()
        if llm_client and "公司名称" in row.index:
            company_name = clean_value(row.get("公司名称"))
            if company_name:
                # 检查缓存
                if company_name in abbreviation_cache:
                    abbreviation = abbreviation_cache[company_name]
                else:
                    abbreviation = llm_client.generate_with_retry(company_name)
                    abbreviation_cache[company_name] = abbreviation
                    if abbreviation:
                        print(f"  为 '{company_name}' 生成简称: '{abbreviation}'")
                        time.sleep(0.5)  # 避免API调用过快

                # 将简称添加到行数据中
                if abbreviation:
                    enhanced_row["公司简称"] = abbreviation

        # 随机选择模板
        selected_templates = random.sample(TEXT_TEMPLATES, min(samples_per_row, len(TEXT_TEMPLATES)))

        for template in selected_templates:
            text, entities = generate_text_and_entities(enhanced_row, template)

            if text and entities:
                sample = create_training_sample(text, entities)
                row_samples.append(sample)
                success_count += 1

        # 立即将当前行的样本写入文件
        if row_samples:
            with open(output_path, 'a', encoding='utf-8') as f:
                for sample in row_samples:
                    f.write(json.dumps(sample, ensure_ascii=False) + '\n')
            print(f"[{idx + 1}/{len(df)}] 已写入 {len(row_samples)} 个样本，累计 {success_count} 个")

    print("-" * 50)
    print(f"\n正样本生成完成！共生成 {success_count} 个正样本")
    
    # 生成负样本
    if negative_ratio > 0:
        num_negative = int(success_count * negative_ratio / (1 - negative_ratio))
        print(f"\n开始生成负样本，目标数量: {num_negative}")
        negative_samples = generate_negative_samples(num_negative)
        
        # 写入负样本
        with open(output_path, 'a', encoding='utf-8') as f:
            for sample in negative_samples:
                f.write(json.dumps(sample, ensure_ascii=False) + '\n')
        
        print(f"已添加 {len(negative_samples)} 个负样本")
        total_samples = success_count + len(negative_samples)
        print(f"总样本数: {total_samples} (正样本: {success_count}, 负样本: {len(negative_samples)})")
    else:
        total_samples = success_count
        print(f"\n总样本数: {total_samples}")
    
    if llm_client:
        print(f"生成了 {len([v for v in abbreviation_cache.values() if v])} 个公司简称")
    print(f"训练数据已保存到: {output_path}")
    
    return total_samples


def main():
    parser = argparse.ArgumentParser(description='将Excel企业数据转换为NER训练数据集')
    parser.add_argument('--input', '-i', type=str, required=True, help='输入Excel文件路径')
    parser.add_argument('--output', '-o', type=str, default='ner_training_data.jsonl', help='输出JSONL文件路径')
    parser.add_argument('--samples', '-s', type=int, default=3, help='每行数据生成的样本数量')
    parser.add_argument('--seed', type=int, default=42, help='随机种子')
    parser.add_argument('--header', type=int, default=None, help='表头所在行号（0-based），默认自动检测')
    parser.add_argument('--enable-abbreviation', action='store_true', default=True, help='启用公司简称生成（默认启用）')
    parser.add_argument('--disable-abbreviation', dest='enable_abbreviation', action='store_false', help='禁用公司简称生成')
    parser.add_argument('--max-rows', '-n', type=int, default=None, help='最多处理多少行数据，不指定则处理所有行')
    parser.add_argument('--negative-ratio', '-r', type=float, default=0.2, help='负样本占总样本的比例，默认0.2（20%%）')

    args = parser.parse_args()

    # 设置随机种子
    random.seed(args.seed)

    # 检查输入文件是否存在
    if not Path(args.input).exists():
        print(f"错误：输入文件不存在: {args.input}")
        return

    # 处理Excel
    process_excel(args.input, args.output, args.samples, args.header, args.enable_abbreviation, args.max_rows, args.negative_ratio)


if __name__ == '__main__':
    main()

