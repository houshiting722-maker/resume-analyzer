"""生成示例 Word (.docx) 简历文件，便于直接上传体验与功能测试。

用法：
    python scripts/generate_demo_docx.py
生成文件：
    sample_data/demo_resume.docx
"""

from pathlib import Path
from docx import Document

ROOT = Path(__file__).resolve().parent.parent
TXT_PATH = ROOT / "sample_data" / "demo_resume.txt"
OUT_PATH = ROOT / "sample_data" / "demo_resume.docx"


def main():
    doc = Document()
    doc.add_heading("个人简历", level=1)

    # 添加基本资料表格（验证表格型简历解析能力）
    table = doc.add_table(rows=2, cols=4)
    cells = [
        ["姓名", "林明轩", "求职意向", "大模型应用开发实习生"],
        ["手机", "138-1234-5678", "邮箱", "linmingxuan@example.com"],
    ]
    for r_idx, row_vals in enumerate(cells):
        for c_idx, val in enumerate(row_vals):
            table.rows[r_idx].cells[c_idx].text = val

    # 写入正文段落
    text = TXT_PATH.read_text(encoding="utf-8")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("姓名：", "求职意向：", "手机号：", "邮箱：")):
            continue
        if line.startswith("【") and line.endswith("】"):
            doc.add_heading(line.strip("【】"), level=2)
        else:
            doc.add_paragraph(line)

    doc.save(OUT_PATH)
    print(f"已生成示例 Word 简历：{OUT_PATH}")


if __name__ == "__main__":
    main()
