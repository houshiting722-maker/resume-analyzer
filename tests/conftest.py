"""Pytest 公共测试夹具（Fixtures）。

使用内存型 SQLite 数据库与离线 Mock 模式，保证测试快速、可重复且不依赖外网。
"""

import io
import sys
from pathlib import Path
import pytest
from docx import Document

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app_pkg import create_app  # noqa: E402
from config import TestingConfig  # noqa: E402


@pytest.fixture()
def app():
    """创建隔离的测试用 Flask 应用实例。"""
    application = create_app(TestingConfig)
    yield application


@pytest.fixture()
def client(app):
    """返回 Flask 测试客户端。"""
    return app.test_client()


@pytest.fixture()
def sample_docx_bytes() -> bytes:
    """动态构造一份含表格与正文的 Word (.docx) 简历二进制流用于测试。"""
    doc = Document()
    doc.add_heading("个人简历", level=1)
    tbl = doc.add_table(rows=2, cols=2)
    tbl.rows[0].cells[0].text = "姓名：张测试"
    tbl.rows[0].cells[1].text = "手机：13812345678"
    tbl.rows[1].cells[0].text = "邮箱：zhangtest@example.com"
    tbl.rows[1].cells[1].text = "求职意向：大模型应用开发实习生"

    doc.add_paragraph("教育背景：2024.09 - 2028.06 广东理工学院 人工智能 本科 GPA 3.8")
    doc.add_paragraph("专业技能：熟练掌握 Python、Flask、SQLite、Prompt、RAG、LangChain、Git。")
    doc.add_paragraph("项目名称：智能简历分析系统原型，负责文档解析、隐私脱敏与五维评估可视化，准确率提升 20%。")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
