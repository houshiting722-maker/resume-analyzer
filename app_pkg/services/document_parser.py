"""PDF / Word / TXT 简历文档解析与文本清洗模块。

特点：
1. 支持 PDF（含表格型简历，优先使用 pdfplumber，缺省时兼容 pypdf）。
2. 支持 Word（.docx，完整提取正文段落及表格单元格内容）。
3. 支持纯文本（.txt，自动兼容 UTF-8 / GBK 编码）。
4. 对提取文本进行空白符规范化、页眉页脚噪音清理与长度保护截断。
"""

from dataclasses import dataclass
from io import BytesIO
import re
from typing import Tuple

from werkzeug.datastructures import FileStorage


class DocumentParseError(ValueError):
    """文档解析失败时抛出的业务异常。"""


@dataclass(frozen=True)
class ResumeInput:
    text: str
    file_type: str
    filename: str
    file_size: int


def read_resume_input(
    upload: FileStorage | None, pasted_text: str, allowed_extensions: set, max_chars: int
) -> ResumeInput:
    filename = upload.filename if upload is not None else None
    if filename:
        if not allowed_file(filename, allowed_extensions):
            raise DocumentParseError("文件格式不支持，请上传 PDF、DOCX 或 TXT 格式的简历。")
        data = upload.read()
        file_type, text = parse_resume_document(data, filename, max_chars=max_chars)
        return ResumeInput(text, file_type, filename[:200], len(data))

    pasted_text = pasted_text.strip()
    if not pasted_text:
        raise DocumentParseError("请上传 PDF、DOCX 或 TXT 简历，或粘贴简历文本。")
    text = clean_resume_text(pasted_text, max_chars=max_chars)
    if len(text) < 20:
        raise DocumentParseError("粘贴的简历文本过短（至少 20 字）。")
    return ResumeInput(text, "txt", "直接粘贴的简历文本.txt", len(pasted_text.encode("utf-8")))


def allowed_file(filename: str, allowed_extensions: set) -> bool:
    """检查上传文件扩展名是否在白名单内。"""
    if not filename or "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in allowed_extensions


def get_file_extension(filename: str) -> str:
    """获取小写文件扩展名。"""
    if not filename or "." not in filename:
        return ""
    return filename.rsplit(".", 1)[1].lower()


def clean_resume_text(text: str, max_chars: int = 12000) -> str:
    """清洗提取出的原始简历文本。

    - 统一换行符并移除不可见控制字符
    - 合并多余空格与连续空行
    - 去除常见分页噪音（如“第 1 页 / 共 2 页”）
    - 超长文本做保护截断，避免超出 LLM 上下文窗口
    """
    if not text:
        return ""

    # 统一换行符并去除除换行/制表外的控制字符
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", cleaned)

    # 清理常见页码行
    cleaned = re.sub(r"(?m)^\s*第\s*\d+\s*页(\s*/\s*共\s*\d+\s*页)?\s*$", "", cleaned)
    cleaned = re.sub(r"(?m)^\s*Page\s+\d+(\s+of\s+\d+)?\s*$", "", cleaned, flags=re.IGNORECASE)

    # 压缩行内多余空格与连续 3 个以上空行
    lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in cleaned.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()

    if max_chars > 0 and len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "\n...[简历内容过长，已按系统上限截断]"

    return cleaned


def _parse_pdf_bytes(file_bytes: bytes) -> str:
    """解析 PDF 二进制流，优先使用 pdfplumber 提取段落与表格。"""
    try:
        import pdfplumber  # type: ignore

        chunks = []
        with pdfplumber.open(BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text() or ""
                if page_text.strip():
                    chunks.append(page_text)
                normalized_text = "".join(page_text.split())
                # 若页面存在表格但普通文本漏检，可补充表格行
                tables = page.extract_tables() or []
                for tbl in tables:
                    for row in tbl:
                        cells = [str(c).strip() for c in row if c and str(c).strip()]
                        row_line = " | ".join(cells)
                        if row_line and any("".join(cell.split()) not in normalized_text for cell in cells):
                            chunks.append(row_line)
        return "\n".join(chunks)
    except ImportError:
        pass
    except Exception as exc:
        raise DocumentParseError(f"PDF 文件解析失败，请确认文件未加密或损坏：{exc}") from exc

    # 兜底尝试 pypdf
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(BytesIO(file_bytes))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except ImportError as exc:
        raise DocumentParseError(
            "当前环境未安装 pdfplumber（或 pypdf），请先执行 pip install -r requirements.txt"
        ) from exc
    except Exception as exc:
        raise DocumentParseError(f"PDF 文件解析失败：{exc}") from exc


def _parse_docx_bytes(file_bytes: bytes) -> str:
    """解析 Word (.docx) 二进制流，按原始 DOM 顺序交替提取正文段落与表格内容。"""
    try:
        from docx import Document  # type: ignore
        from docx.table import Table  # type: ignore
        from docx.text.paragraph import Paragraph  # type: ignore
    except ImportError as exc:
        raise DocumentParseError(
            "当前环境未安装 python-docx，请先执行 pip install -r requirements.txt"
        ) from exc

    try:
        doc = Document(BytesIO(file_bytes))
    except Exception as exc:
        raise DocumentParseError(f"Word 文档解析失败，请确认上传的是有效的 .docx 文件：{exc}") from exc

    parts = []
    seen_cells = set()

    for child in doc.element.body.iterchildren():
        tag = child.tag
        if tag.endswith("}p"):
            text = Paragraph(child, doc).text.strip()
            if text:
                parts.append(text)
        elif tag.endswith("}tbl"):
            table = Table(child, doc)
            for row in table.rows:
                row_values = []
                for cell in row.cells:
                    # 处理合并单元格重复读取的问题
                    if cell._tc in seen_cells:
                        continue
                    seen_cells.add(cell._tc)
                    cell_text = " ".join(p.text.strip() for p in cell.paragraphs if p.text.strip())
                    if cell_text:
                        row_values.append(cell_text)
                if row_values:
                    parts.append(" | ".join(row_values))

    return "\n".join(parts)


def _parse_txt_bytes(file_bytes: bytes) -> str:
    """解析纯文本文件，兼容 UTF-8 / GB18030 编码。"""
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return file_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return file_bytes.decode("utf-8", errors="ignore")


def parse_resume_document(
    file_bytes: bytes,
    filename: str,
    max_chars: int = 12000,
) -> Tuple[str, str]:
    """统一入口：根据文件类型解析简历并清洗文本。

    Args:
        file_bytes: 文件原始二进制内容
        filename: 原始文件名
        max_chars: 最大字符截断长度

    Returns:
        (file_type, cleaned_text)

    Raises:
        DocumentParseError: 文件为空、格式不支持或提取内容为空时抛出
    """
    if not file_bytes:
        raise DocumentParseError("上传的文件为空，请检查后重试。")

    ext = get_file_extension(filename)
    if ext == "pdf":
        raw = _parse_pdf_bytes(file_bytes)
    elif ext == "docx":
        raw = _parse_docx_bytes(file_bytes)
    elif ext == "txt":
        raw = _parse_txt_bytes(file_bytes)
    else:
        raise DocumentParseError(f"不支持的文件格式（.{ext or '未知'}），仅支持 PDF、DOCX 或 TXT。")

    cleaned = clean_resume_text(raw, max_chars=max_chars)
    if len(cleaned) < 20:
        raise DocumentParseError(
            "提取到的有效简历文本过少（少于 20 字）。若为扫描版图片 PDF，请先转为可复制文本的 PDF 或 Word。"
        )
    return ext, cleaned
