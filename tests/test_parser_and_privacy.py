"""文档解析（document_parser）与隐私脱敏（privacy_masker）单元测试。"""

from io import BytesIO
from docx import Document
import pytest

from app_pkg.services.document_parser import (
    DocumentParseError,
    allowed_file,
    clean_resume_text,
    parse_resume_document,
)
from app_pkg.services.privacy_masker import mask_resume_privacy


def test_allowed_file_whitelist():
    allowed = {"pdf", "docx", "txt"}
    assert allowed_file("resume.pdf", allowed) is True
    assert allowed_file("我的简历.DOCX", allowed) is True
    assert allowed_file("resume.exe", allowed) is False
    assert allowed_file("no_extension", allowed) is False


def test_clean_resume_text_normalizes_and_truncates():
    raw = "姓名：张三\r\n\r\n\r\n第 1 页 / 共 2 页\r\n技能：  Python    Flask  "
    cleaned = clean_resume_text(raw, max_chars=100)
    assert "第 1 页" not in cleaned
    assert "Python Flask" in cleaned

    truncated = clean_resume_text("A" * 200, max_chars=50)
    assert "已按系统上限截断" in truncated


def test_parse_docx_extracts_paragraphs_and_tables(sample_docx_bytes):
    ftype, text = parse_resume_document(sample_docx_bytes, "test_resume.docx")
    assert ftype == "docx"
    assert "张测试" in text
    assert "广东理工学院" in text
    assert "Flask" in text


def test_parse_docx_preserves_mixed_paragraph_and_table_order():
    """验证 Word 段落与表格混排时严格保留原始 DOM 阅读顺序，且合并单元格不重复。"""
    doc = Document()
    doc.add_paragraph("第一段：个人简介与求职意向")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).merge(tbl.cell(0, 1))
    tbl.cell(0, 0).text = "表格第一行合并单元格"
    tbl.cell(1, 0).text = "技能栈"
    tbl.cell(1, 1).text = "Python、Flask、Pytest"
    doc.add_paragraph("第二段：核心项目经历与成果总结")

    buf = BytesIO()
    doc.save(buf)
    ftype, text = parse_resume_document(buf.getvalue(), "mixed_order.docx")
    assert ftype == "docx"
    idx_p1 = text.index("第一段：个人简介与求职意向")
    idx_tbl = text.index("表格第一行合并单元格")
    idx_p2 = text.index("第二段：核心项目经历与成果总结")
    assert idx_p1 < idx_tbl < idx_p2
    assert text.count("表格第一行合并单元格") == 1


def test_parse_txt_supports_utf8_and_gbk():
    content = "姓名：李四\n教育背景：广东理工学院 人工智能 本科\n技能：Python、PyTorch、Flask。"
    ftype, text = parse_resume_document(content.encode("gbk"), "resume_gbk.txt")
    assert ftype == "txt"
    assert "广东理工学院" in text


def make_pdf(content: bytes) -> bytes:
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 400] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"\nendstream",
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(data))
        data.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        data.extend(f"{offset:010} 00000 n \n".encode())
    data.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(data)


def test_parse_pdf_with_text_and_table_without_duplicating_cells():
    content = (
        b"60 240 200 60 re S 160 240 m 160 300 l S 60 270 m 260 270 l S\n"
        b"BT /F1 12 Tf 65 282 Td (Skill) Tj 100 0 Td (Experience) Tj ET\n"
        b"BT /F1 12 Tf 65 251 Td (Python) Tj 100 0 Td (Flask) Tj ET\n"
        b"BT /F1 12 Tf 65 330 Td (Resume: backend developer) Tj ET"
    )
    file_type, text = parse_resume_document(make_pdf(content), "table.pdf")
    assert file_type == "pdf"
    assert "Resume: backend developer" in text
    assert text.count("Python") == text.count("Flask") == 1


def test_pdf_without_text_guides_user_to_provide_selectable_text():
    with pytest.raises(DocumentParseError, match="扫描版"):
        parse_resume_document(make_pdf(b"60 240 200 60 re f"), "graphics-only.pdf")
    with pytest.raises(DocumentParseError, match="PDF 文件解析失败"):
        parse_resume_document(b"broken PDF", "broken.pdf")


def test_parse_invalid_and_empty_documents():
    with pytest.raises(DocumentParseError):
        parse_resume_document(b"", "empty.docx")

    with pytest.raises(DocumentParseError):
        parse_resume_document(b"short", "tiny.txt")

    with pytest.raises(DocumentParseError):
        parse_resume_document(b"hello world" * 10, "script.py")

    with pytest.raises(DocumentParseError):
        parse_resume_document(b"not a real docx zip", "broken.docx")


def test_mask_resume_privacy_masks_all_pii_types():
    raw = (
        "姓名：林明轩\n"
        "手机号：138-1234-5678\n"
        "邮箱：linmingxuan@example.com\n"
        "身份证：44120220050615123X\n"
        "联系地址：广东省肇庆市高要区祈福大道99号\n"
        "技能：Python、Flask"
    )
    masked, stats = mask_resume_privacy(raw)

    assert "138****5678" in masked
    assert "138-1234-5678" not in masked
    assert "li***@example.com" in masked
    assert "linmingxuan@example.com" not in masked
    assert "4412**********123X" in masked
    assert "[已脱敏地址]" in masked
    assert stats["phone"] == 1
    assert stats["email"] == 1
    assert stats["id_card"] == 1
    assert stats["address"] == 1
    assert stats["total"] == 4


def test_mask_address_stops_before_double_spaces_or_tab():
    """验证住址脱敏在遇到连续空格或制表符时终止，不误吞同一行后续字段。"""
    raw_spaces = "联系地址：广东省广州市天河区某路18号   求职意向：大模型应用开发实习生\n"
    masked_s, stats_s = mask_resume_privacy(raw_spaces)
    assert "联系地址：[已脱敏地址]   求职意向：大模型应用开发实习生" in masked_s
    assert stats_s["address"] == 1

    raw_tab = "现居地：深圳市南山区科技园南区\t期望薪资：15k\n"
    masked_t, stats_t = mask_resume_privacy(raw_tab)
    assert "现居地：[已脱敏地址]\t期望薪资：15k" in masked_t
    assert stats_t["address"] == 1
