#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys
import json
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QLineEdit, QPushButton, QComboBox,
    QGroupBox, QMessageBox, QSpinBox, QDoubleSpinBox,
    QTabWidget, QWidget, QTextEdit
)
from PyQt5.QtCore import Qt

# 导入配置工具函数
from Data_Masking.remote_ner_model import (
    load_config, save_config, get_user_config_path, 
    is_api_key_configured, set_api_key
)


class RemoteModelConfigDialog(QDialog):
    """远程模型配置对话框"""

    def __init__(self, parent=None, first_time_setup=False):
        super().__init__(parent)
        self.first_time_setup = first_time_setup
        self.init_ui()
        self.load_config_data()

    def init_ui(self):
        """初始化UI"""
        if self.first_time_setup:
            self.setWindowTitle("首次配置 - 请输入 API Key")
        else:
            self.setWindowTitle("远程模型配置")
        self.setMinimumWidth(600)
        self.setMinimumHeight(500)

        layout = QVBoxLayout()

        # 首次配置时显示提示信息
        if self.first_time_setup:
            info_label = QLabel("欢迎使用文档脱敏工具！\n请先配置 API Key 以使用远程模型进行实体识别。")
            info_label.setStyleSheet("""
                QLabel {
                    background-color: #e8f4fd;
                    border: 1px solid #0078d7;
                    border-radius: 4px;
                    padding: 10px;
                    font-size: 14px;
                    color: #0078d7;
                }
            """)
            layout.addWidget(info_label)

        # 创建标签页
        tab_widget = QTabWidget()

        # 模型配置标签页
        model_tab = self.create_model_config_tab()
        tab_widget.addTab(model_tab, "模型配置")

        # NER配置标签页
        ner_tab = self.create_ner_config_tab()
        tab_widget.addTab(ner_tab, "NER配置")

        # Prompt配置标签页
        prompt_tab = self.create_prompt_config_tab()
        tab_widget.addTab(prompt_tab, "提示词配置")

        layout.addWidget(tab_widget)

        # 配置文件路径提示
        config_path_label = QLabel(f"配置文件位置: {get_user_config_path()}")
        config_path_label.setStyleSheet("color: #666; font-size: 11px;")
        layout.addWidget(config_path_label)

        # 按钮组
        button_layout = QHBoxLayout()

        test_btn = QPushButton("测试连接")
        test_btn.clicked.connect(self.test_connection)
        button_layout.addWidget(test_btn)

        button_layout.addStretch()

        save_btn = QPushButton("保存")
        save_btn.clicked.connect(self.save_config_data)
        button_layout.addWidget(save_btn)

        cancel_btn = QPushButton("取消")
        cancel_btn.clicked.connect(self.reject)
        button_layout.addWidget(cancel_btn)

        layout.addLayout(button_layout)

        self.setLayout(layout)

    def create_model_config_tab(self):
        """创建模型配置标签页"""
        widget = QWidget()
        layout = QFormLayout()

        # API类型
        self.api_type_combo = QComboBox()
        self.api_type_combo.addItems(["openai", "anthropic", "custom"])
        layout.addRow("API类型:", self.api_type_combo)

        # API地址
        self.api_base_input = QLineEdit()
        self.api_base_input.setPlaceholderText("http://localhost:8000/v1")
        layout.addRow("API地址:", self.api_base_input)

        # API密钥
        self.api_key_input = QLineEdit()
        self.api_key_input.setPlaceholderText("your-api-key-here")
        self.api_key_input.setEchoMode(QLineEdit.Password)
        layout.addRow("API密钥:", self.api_key_input)

        # 模型名称
        self.model_name_input = QLineEdit()
        self.model_name_input.setPlaceholderText("gpt-3.5-turbo")
        layout.addRow("模型名称:", self.model_name_input)

        # Temperature
        self.temperature_input = QDoubleSpinBox()
        self.temperature_input.setRange(0.0, 2.0)
        self.temperature_input.setSingleStep(0.1)
        self.temperature_input.setValue(0.1)
        layout.addRow("Temperature:", self.temperature_input)

        # Max Tokens
        self.max_tokens_input = QSpinBox()
        self.max_tokens_input.setRange(1, 128000)
        self.max_tokens_input.setValue(4096)
        layout.addRow("Max Tokens:", self.max_tokens_input)

        # Timeout
        self.timeout_input = QSpinBox()
        self.timeout_input.setRange(10, 600)
        self.timeout_input.setValue(60)
        layout.addRow("超时时间(秒):", self.timeout_input)

        widget.setLayout(layout)
        return widget

    def create_ner_config_tab(self):
        """创建NER配置标签页"""
        widget = QWidget()
        layout = QFormLayout()

        # 并行处理
        self.enable_parallel_combo = QComboBox()
        self.enable_parallel_combo.addItems(["否", "是"])
        layout.addRow("启用并行处理:", self.enable_parallel_combo)

        # 工作线程数
        self.num_workers_input = QSpinBox()
        self.num_workers_input.setRange(1, 16)
        self.num_workers_input.setValue(4)
        layout.addRow("工作线程数:", self.num_workers_input)

        # 最大分块大小
        self.max_chunk_size_input = QSpinBox()
        self.max_chunk_size_input.setRange(100, 2000)
        self.max_chunk_size_input.setValue(450)
        layout.addRow("最大分块大小:", self.max_chunk_size_input)

        # 支持的实体类型
        self.entity_types_input = QTextEdit()
        self.entity_types_input.setPlaceholderText("每行一个实体类型，例如：\n人名\n地名\n机构名")
        self.entity_types_input.setMaximumHeight(150)
        layout.addRow("支持的实体类型:", self.entity_types_input)

        widget.setLayout(layout)
        return widget

    def create_prompt_config_tab(self):
        """创建提示词配置标签页"""
        widget = QWidget()
        layout = QVBoxLayout()

        # System Prompt
        system_group = QGroupBox("系统提示词")
        system_layout = QVBoxLayout()
        self.system_prompt_input = QTextEdit()
        self.system_prompt_input.setPlaceholderText("输入系统提示词...")
        system_layout.addWidget(self.system_prompt_input)
        system_group.setLayout(system_layout)
        layout.addWidget(system_group)

        # User Prompt
        user_group = QGroupBox("用户提示词模板")
        user_layout = QVBoxLayout()

        # 提示信息
        info_label = QLabel("使用 {text} 作为占位符，将被实际文本替换")
        info_label.setStyleSheet("color: #666;")
        user_layout.addWidget(info_label)

        self.user_prompt_input = QTextEdit()
        self.user_prompt_input.setPlaceholderText("输入用户提示词模板，使用{text}作为占位符...")
        user_layout.addWidget(self.user_prompt_input)
        user_group.setLayout(user_layout)
        layout.addWidget(user_group)

        widget.setLayout(layout)
        return widget

    def load_config_data(self):
        """加载配置"""
        try:
            config = load_config()

            # 加载模型配置
            model_config = config.get('model_config', {})
            self.api_type_combo.setCurrentText(model_config.get('api_type', 'openai'))
            self.api_base_input.setText(model_config.get('api_base', ''))
            self.api_key_input.setText(model_config.get('api_key', ''))
            self.model_name_input.setText(model_config.get('model_name', ''))
            self.temperature_input.setValue(model_config.get('temperature', 0.1))
            self.max_tokens_input.setValue(model_config.get('max_tokens', 4096))
            self.timeout_input.setValue(model_config.get('timeout', 60))

            # 加载NER配置
            ner_config = config.get('ner_config', {})
            self.enable_parallel_combo.setCurrentText("是" if ner_config.get('enable_parallel', False) else "否")
            self.num_workers_input.setValue(ner_config.get('num_workers', 4))
            self.max_chunk_size_input.setValue(ner_config.get('max_chunk_size', 450))

            entity_types = ner_config.get('supported_entity_types', [])
            self.entity_types_input.setText('\n'.join(entity_types))

            # 加载提示词配置
            prompt_template = config.get('prompt_template', {})
            self.system_prompt_input.setText(prompt_template.get('system_prompt', ''))
            self.user_prompt_input.setText(prompt_template.get('user_prompt', ''))

        except Exception as e:
            # 首次配置时可能加载失败，忽略错误
            if not self.first_time_setup:
                QMessageBox.warning(self, "加载配置失败", f"无法加载配置: {str(e)}")

    def save_config_data(self):
        """保存配置"""
        # 验证 API Key
        api_key = self.api_key_input.text().strip()
        if not api_key:
            QMessageBox.warning(self, "配置错误", "API Key 不能为空，请输入有效的 API Key")
            return
        
        config = {
            "model_config": {
                "model_type": "remote",
                "api_type": self.api_type_combo.currentText(),
                "api_base": self.api_base_input.text(),
                "api_key": api_key,
                "model_name": self.model_name_input.text(),
                "temperature": self.temperature_input.value(),
                "max_tokens": self.max_tokens_input.value(),
                "enable_thinking": False,
                "timeout": self.timeout_input.value()
            },
            "ner_config": {
                "enable_parallel": self.enable_parallel_combo.currentText() == "是",
                "num_workers": self.num_workers_input.value(),
                "max_chunk_size": self.max_chunk_size_input.value(),
                "supported_entity_types": [
                    line.strip() for line in self.entity_types_input.toPlainText().split('\n')
                    if line.strip()
                ]
            },
            "prompt_template": {
                "system_prompt": self.system_prompt_input.toPlainText(),
                "user_prompt": self.user_prompt_input.toPlainText()
            }
        }

        try:
            save_config(config)
            
            # 重置 NER 模型单例，以便重新加载配置
            from Data_Masking.remote_ner_model import RemoteNERModel
            RemoteNERModel._instance = None
            RemoteNERModel._initialized = False

            QMessageBox.information(self, "保存成功", f"配置已成功保存到:\n{get_user_config_path()}")
            self.accept()
        except Exception as e:
            QMessageBox.critical(self, "保存失败", f"无法保存配置: {str(e)}")

    def test_connection(self):
        """测试连接"""
        try:
            from openai import OpenAI

            api_base = self.api_base_input.text()
            api_key = self.api_key_input.text()
            model_name = self.model_name_input.text()

            if not api_base or not model_name:
                QMessageBox.warning(self, "参数错误", "请填写API地址和模型名称")
                return

            # 创建客户端
            client = OpenAI(
                base_url=api_base,
                api_key=api_key or "dummy-key",
                timeout=10
            )

            # 测试简单请求
            response = client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": "你是一个测试助手"},
                    {"role": "user", "content": "请回复'连接成功'"}
                ],
                max_tokens=50
            )

            result = response.choices[0].message.content
            QMessageBox.information(self, "连接成功", f"远程模型响应:\n{result}")

        except Exception as e:
            QMessageBox.critical(self, "连接失败", f"无法连接到远程模型:\n{str(e)}")


if __name__ == "__main__":
    from PyQt5.QtWidgets import QApplication
    import sys

    app = QApplication(sys.argv)
    dialog = RemoteModelConfigDialog()
    dialog.show()
    sys.exit(app.exec_())
