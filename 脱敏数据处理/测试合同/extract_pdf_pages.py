#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
使用PyMuPDF提取PDF每一页为图片
"""
import fitz  # PyMuPDF
import os
import sys
from pathlib import Path

def extract_pdf_pages(pdf_path, output_dir):
    """提取PDF的每一页为PNG图片"""
    # 创建输出目录
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # 打开PDF
    pdf_document = fitz.open(pdf_path)
    page_count = pdf_document.page_count
    
    print(f"PDF文件: {pdf_path}")
    print(f"总页数: {page_count}")
    print("-" * 50)
    
    image_paths = []
    
    # 遍历每一页
    for page_num in range(page_count):
        page = pdf_document[page_num]
        
        # 设置缩放比例以提高图片质量
        zoom = 2.0  # 2倍缩放
        mat = fitz.Matrix(zoom, zoom)
        
        # 渲染页面为图片
        pix = page.get_pixmap(matrix=mat, alpha=False)
        
        # 保存图片
        output_path = output_dir / f"page_{page_num + 1:02d}.png"
        pix.save(str(output_path))
        
        image_paths.append(str(output_path))
        print(f"✓ 已导出第 {page_num + 1}/{page_count} 页: {output_path.name}")
    
    pdf_document.close()
    print("-" * 50)
    print(f"完成！共导出 {len(image_paths)} 张图片")
    
    return image_paths

if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法: python extract_pdf_pages.py <PDF文件> <输出目录>")
        sys.exit(1)
    
    pdf_path = sys.argv[1]
    output_dir = sys.argv[2]
    
    if not os.path.exists(pdf_path):
        print(f"错误: PDF文件不存在: {pdf_path}")
        sys.exit(1)
    
    extract_pdf_pages(pdf_path, output_dir)

