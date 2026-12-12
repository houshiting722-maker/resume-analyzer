"""基于规则与词典的技能提取与人岗硬技能匹配模块。

作用：
1. 在调用大模型前，先通过结构化技术词典 + 中文分词（jieba）计算客观的硬技能重合率，
   避免纯大模型评分出现漂移或幻觉。
2. 将规则匹配结果（已命中技能、缺失技能、重合率）注入 Stage-2 Prompt，实现“规则 + 大模型”混合评估。
"""

import re
from typing import Dict, List, Optional, Set

try:
    import jieba  # type: ignore

    _HAS_JIEBA = True
except ImportError:
    _HAS_JIEBA = False

# 常见计算机 / 人工智能 / 软件工程领域技能标准化词库（可扩展）
SKILL_CATALOG: List[str] = [
    # 编程语言
    "Python", "Java", "C++", "C#", "Go", "JavaScript", "TypeScript", "SQL", "R", "Shell", "Rust",
    # AI / 机器学习 / 深度学习 / 大模型
    "PyTorch", "TensorFlow", "Keras", "Scikit-learn", "OpenCV", "YOLO", "BERT", "Transformer",
    "LangChain", "RAG", "Prompt", "LLM", "大模型", "机器学习", "深度学习", "计算机视觉",
    "自然语言处理", "NLP", "数据分析", "数据挖掘", "推荐系统", "时间序列", "FAISS", "Chroma",
    "HuggingFace", "PaddlePaddle", "OCR", "MediaPipe", "强化学习", "微调", "LoRA",
    # 数据处理与可视化
    "Pandas", "NumPy", "Matplotlib", "Seaborn", "ECharts", "Tableau", "PowerBI", "Excel",
    "Spark", "Hadoop", "Hive", "Flink",
    # 后端 / 前端 / Web
    "Flask", "Django", "FastAPI", "SpringBoot", "Spring", "Node.js", "Vue", "React",
    "HTML", "CSS", "Bootstrap", "RESTful", "MyBatis",
    # 数据库与中间件
    "MySQL", "PostgreSQL", "SQLite", "MongoDB", "Redis", "Elasticsearch", "Kafka", "RabbitMQ",
    # 工程工具与运维
    "Git", "Docker", "Linux", "Kubernetes", "Nginx", "CI/CD", "Pytest", "Postman", "Swagger",
]

# 常见别名映射到标准技能名（小写 key）
SKILL_ALIASES: Dict[str, str] = {
    "sklearn": "Scikit-learn",
    "scikit learn": "Scikit-learn",
    "spring boot": "SpringBoot",
    "vue.js": "Vue",
    "vuejs": "Vue",
    "react.js": "React",
    "reactjs": "React",
    "nodejs": "Node.js",
    "js": "JavaScript",
    "ts": "TypeScript",
    "cv": "计算机视觉",
    "aigc": "大模型",
    "提示词": "Prompt",
    "prompt engineering": "Prompt",
    "向量数据库": "FAISS",
    "大语言模型": "大模型",
    "paddleocr": "OCR",
    "easyocr": "OCR",
    "mysql数据库": "MySQL",
}


def extract_skills_from_text(text: str, extra_skills: Optional[List[str]] = None) -> List[str]:
    """从简历或岗位 JD 文本中提取标准化技能关键词列表。"""
    if not text:
        return []

    lower_text = text.lower()
    found: List[str] = []
    seen: Set[str] = set()

    def _add(skill_name: str) -> None:
        key = skill_name.lower()
        if key not in seen:
            seen.add(key)
            found.append(skill_name)

    candidates = list(SKILL_CATALOG)
    if extra_skills:
        for s in extra_skills:
            if s and s.strip():
                candidates.append(s.strip())

    # 1. 精确边界匹配（英文短词如 R、Go、C++ 需防止子串误命中）
    for skill in candidates:
        s_low = skill.lower()
        if re.fullmatch(r"[a-z0-9+#./-]+", s_low):
            # 对纯 ASCII 技能词，使用非字母数字边界匹配
            pattern = r"(?<![a-z0-9])" + re.escape(s_low) + r"(?![a-z0-9])"
            if re.search(pattern, lower_text):
                _add(skill)
        else:
            if s_low in lower_text:
                _add(skill)

    # 2. 别名词典补充匹配
    for alias, canonical in SKILL_ALIASES.items():
        if re.fullmatch(r"[a-z0-9+#./\s-]+", alias):
            pattern = r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])"
            if re.search(pattern, lower_text):
                _add(canonical)
        elif alias in lower_text:
            _add(canonical)

    return found


def compute_skill_overlap(
    resume_text: str,
    jd_text: str,
    preset_required_skills: Optional[List[str]] = None,
) -> Dict[str, object]:
    """计算简历与目标岗位 JD 之间的规则级硬技能匹配情况。

    Returns:
        {
            "resume_skills": [...],
            "jd_skills": [...],
            "matched_skills": [...],
            "missing_skills": [...],
            "overlap_rate": float (0~100) 或 None（未识别到岗位技能）,
            "keyword_similarity": float (0~100),
        }
    """
    jd_skills = extract_skills_from_text(jd_text, extra_skills=preset_required_skills)
    # 若预设模板提供了技能标签，一并纳入目标技能集合
    if preset_required_skills:
        existing_low = {s.lower() for s in jd_skills}
        for s in preset_required_skills:
            if s and s.strip() and s.strip().lower() not in existing_low:
                jd_skills.append(s.strip())
                existing_low.add(s.strip().lower())

    resume_skills = extract_skills_from_text(resume_text, extra_skills=jd_skills)
    resume_low = {s.lower() for s in resume_skills}

    matched = [s for s in jd_skills if s.lower() in resume_low]
    missing = [s for s in jd_skills if s.lower() not in resume_low]

    if jd_skills:
        overlap_rate = round(len(matched) / len(jd_skills) * 100.0, 1)
    else:
        overlap_rate = None

    # 补充词汇集合 Jaccard/余弦相似度（使用 jieba 分词或正则分词）
    sim_score = _compute_token_similarity(resume_text, jd_text)

    return {
        "resume_skills": resume_skills,
        "jd_skills": jd_skills,
        "matched_skills": matched,
        "missing_skills": missing,
        "overlap_rate": overlap_rate,
        "keyword_similarity": sim_score,
    }


def _tokenize(text: str) -> Set[str]:
    """将中英文文本切分为有效词集合。"""
    if _HAS_JIEBA:
        tokens = jieba.lcut(text.lower())
    else:
        tokens = re.findall(r"[a-z0-9+#.]{2,}|[\u4e00-\u9fa5]{2,}", text.lower())
    stopwords = {"熟悉", "掌握", "了解", "具备", "良好", "相关", "能力", "工作", "负责", "参与", "经验", "优先"}
    return {t.strip() for t in tokens if len(t.strip()) >= 2 and t.strip() not in stopwords}


def _compute_token_similarity(text_a: str, text_b: str) -> float:
    """计算两段文本基于词袋的 Dice/余弦近似相似度（0~100）。"""
    set_a = _tokenize(text_a)
    set_b = _tokenize(text_b)
    if not set_a or not set_b:
        return 0.0
    inter = len(set_a & set_b)
    score = inter / ((len(set_a) * len(set_b)) ** 0.5)
    return round(min(100.0, score * 100.0), 1)
