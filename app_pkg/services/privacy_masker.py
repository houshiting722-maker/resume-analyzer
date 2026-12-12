"""个人敏感信息（PII）隐私脱敏模块。

在调用第三方大语言模型 API（如 DeepSeek）前，对简历中的手机号、邮箱、
身份证号及详细住址等个人隐私字段进行正则替换脱敏，
以落实《个人信息保护法》与课程工程伦理中的数据安全要求。
"""

import re
from typing import Dict, Tuple

# 预编译脱敏正则规则
_PATTERNS = {
    "id_card": re.compile(
        r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
    ),
    "phone": re.compile(r"(?<!\d)(?:\+?86[-\s]?)?1[3-9]\d[-\s]?\d{4}[-\s]?\d{4}(?!\d)"),
    "email": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "address": re.compile(
        r"((?:住址|现居地|家庭住址|联系地址|通讯地址)\s*[：:]\s*)((?:(?![ \t]{2,})[^\n|\t]){4,40})"
    ),
}


def mask_resume_privacy(text: str) -> Tuple[str, Dict[str, int]]:
    """对简历文本执行隐私脱敏处理。

    Args:
        text: 清洗后的简历原始文本

    Returns:
        (masked_text, stats)
        其中 stats 记录各类敏感信息脱敏命中次数，供前端展示与实训报告统计。
    """
    if not text:
        return "", {"phone": 0, "email": 0, "id_card": 0, "address": 0, "total": 0}

    stats: Dict[str, int] = {"phone": 0, "email": 0, "id_card": 0, "address": 0}
    masked = text

    # 1. 身份证号脱敏
    def _mask_id(m: re.Match) -> str:
        stats["id_card"] += 1
        val = m.group(0)
        return f"{val[:4]}**********{val[-4:]}"

    masked = _PATTERNS["id_card"].sub(_mask_id, masked)

    # 2. 手机号脱敏（保留前 3 位与后 4 位）
    def _mask_phone(m: re.Match) -> str:
        stats["phone"] += 1
        digits = re.sub(r"\D", "", m.group(0))
        if len(digits) >= 11:
            local = digits[-11:]
            return f"{local[:3]}****{local[-4:]}"
        return "[已脱敏手机号]"

    masked = _PATTERNS["phone"].sub(_mask_phone, masked)

    # 3. 邮箱脱敏
    def _mask_email(m: re.Match) -> str:
        stats["email"] += 1
        val = m.group(0)
        user_part, domain_part = val.split("@", 1)
        prefix = user_part[:2] if len(user_part) > 2 else user_part[:1]
        return f"{prefix}***@{domain_part}"

    masked = _PATTERNS["email"].sub(_mask_email, masked)

    # 4. 详细住址脱敏
    def _mask_address(m: re.Match) -> str:
        stats["address"] += 1
        return f"{m.group(1)}[已脱敏地址]"

    masked = _PATTERNS["address"].sub(_mask_address, masked)

    stats["total"] = sum(stats.values())
    return masked, stats
