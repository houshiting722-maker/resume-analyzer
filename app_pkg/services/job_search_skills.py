"""Extract and rank resume keywords for the job search form."""

import re
import unicodedata

from app_pkg.services.skill_matcher import SKILL_ALIASES, SKILL_CATALOG

_SKILL_NAMES = {skill.casefold(): skill for skill in SKILL_CATALOG}
_SKILL_NAMES.update(SKILL_ALIASES)
_SKILL_NAMES.update({
    "向量数据库": "向量数据库",
    "k8s": "Kubernetes",
    "golang": "Go",
    "langgraph": "LangGraph",
    "embedding": "Embedding",
    "pgvector": "pgvector",
    "vue3": "Vue",
    "vue2": "Vue",
})

_SEPARATORS = r"[,，、;；\r\n]+"
_KEYWORD = re.compile(r"[\w+#.][\w+#. /-]{0,39}")
_CLAUSES = re.compile(r"[。；;！!？?]|\.(?=\s|$)|[,，](?=\s*(?:未|没有|不熟悉|了解|学习|熟悉|掌握|使用|采用|基于|通过))")
_QUALIFIER = re.compile(
    r"(?:未曾?|没有)(?:在项目中|实际)?(?:使用|接触|掌握|学习|用过)|从未|不熟悉|"
    r"仅了解|了解|入门|正在学习|学习过|仅学习|学习|使用|采用|基于|通过",
)
_PROJECT_SECTION = re.compile(
    r"^(?:项目(?:经历|经验|[一二三四五\d]+\b|[：:])|实习(?:经历|经验)|工作(?:经历|经验)|projects?\b|internships?\b)",
    re.I,
)
_OTHER_SECTION = re.compile(r"^(?:专业技能|个人技能|技能清单|技能|教育背景|教育经历|获奖|自我评价|求职意向|skills\b|education\b)(?=[\s：:]|$)", re.I)
_STACK = re.compile(r"(?:技术栈|项目主栈|主要技术|tech(?:nology)? stack)\s*[:：]\s*(.*)", re.I)
_APPLIED = re.compile(r"使用|采用|基于|通过|搭建|开发|部署|实现|集成|[Uu]sing|[Bb]uilt with")


def split_search_keywords(value: str) -> list[str]:
    """Split editable terms while preserving their order and multiword skills."""
    keywords = {}
    for part in re.split(_SEPARATORS, unicodedata.normalize("NFKC", value)):
        keyword = " ".join(part.split())
        if keyword:
            keywords.setdefault(keyword.casefold(), keyword)
    return list(keywords.values())


def is_search_keyword(value: str) -> bool:
    return bool(_KEYWORD.fullmatch(value))


def _skill_pattern(names: dict[str, str]) -> re.Pattern:
    parts = []
    for label in sorted(names, key=len, reverse=True):
        escaped = re.escape(label)
        if label.isascii():
            escaped = rf"(?<![a-z0-9]){escaped}(?![a-z0-9])"
        parts.append(escaped)
    return re.compile("|".join(parts), re.I)


_BASE_PATTERN = _skill_pattern(_SKILL_NAMES)


def extract_search_skills(text: str, parsed: dict | None = None, extra_skills: list[str] | None = None) -> list[str]:
    """Rank project evidence ahead of declared skills and familiarity."""
    names = _SKILL_NAMES
    pattern = _BASE_PATTERN
    if extra_skills:
        names = dict(_SKILL_NAMES)
        for skill in extra_skills:
            if is_search_keyword(skill):
                names.setdefault(skill.casefold(), skill)
        pattern = _skill_pattern(names)
    ranked = {}
    negated = set()

    def add(skill: str, weight: int) -> None:
        key = skill.casefold()
        if key not in ranked or weight > ranked[key][0]:
            ranked[key] = (weight, skill)

    def collect(value: str, weight: int, explicit_stack: bool = False, from_resume: bool = False) -> None:
        for clause in _CLAUSES.split(value):
            for match in pattern.finditer(clause):
                skill = names[match[0].casefold()]
                qualifiers = list(_QUALIFIER.finditer(clause[:match.start()]))
                qualifier = qualifiers[-1][0] if qualifiers else ""
                if qualifier.startswith(("未", "从未", "没有", "不熟悉")):
                    negated.add(skill.casefold())
                    continue
                if qualifier in {"了解", "仅了解", "入门", "正在学习", "学习过", "仅学习", "学习"}:
                    add(skill, 1)
                elif from_resume and _APPLIED.search(clause[:match.start()]):
                    add(skill, 5)
                else:
                    add(skill, weight)
            if explicit_stack:
                for term in split_search_keywords(clause):
                    if re.fullmatch(r"[A-Za-z][A-Za-z0-9+#.-]{1,29}", term) and not pattern.search(term):
                        add(term, weight)

    in_project = False
    for raw_line in unicodedata.normalize("NFKC", text).splitlines():
        line = raw_line.strip(" \t#-*•")
        if _PROJECT_SECTION.match(line):
            in_project = True
        elif _OTHER_SECTION.match(line):
            in_project = False
        stack = _STACK.search(line)
        if stack:
            collect(stack[1], 5, explicit_stack=True)
        else:
            collect(line, 3 if in_project else 2, from_resume=True)

    if parsed:
        projects = parsed.get("projects")
        for project in projects if isinstance(projects, list) else []:
            if not isinstance(project, dict):
                continue
            stack = project.get("tech_stack")
            for skill in stack if isinstance(stack, list) else []:
                if not isinstance(skill, str):
                    continue
                collect(unicodedata.normalize("NFKC", skill), 4, explicit_stack=True)
            summary = project.get("summary")
            if isinstance(summary, str):
                collect(unicodedata.normalize("NFKC", summary), 4)
        labels = parsed.get("skills")
        for skill in labels if isinstance(labels, list) else []:
            if isinstance(skill, str):
                collect(unicodedata.normalize("NFKC", skill), 2)

    return [
        skill for key, (weight, skill) in sorted(ranked.items(), key=lambda item: -item[1][0])
        if key not in negated or weight == 5
    ]
