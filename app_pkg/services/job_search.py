"""检索公开招聘信息，并使用岗位 JD 对简历技能进行匹配。"""

import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from app_pkg.services.skill_matcher import extract_skills_from_text

# BOSS 直聘常用城市编码映射（官方公开页面参数）
BOSS_CITY_CODES = {
    "全国": "100010000",
    "北京": "101010100",
    "上海": "101020100",
    "广州": "101280100",
    "深圳": "101280600",
    "杭州": "101210100",
    "成都": "101270100",
    "南京": "101190100",
    "武汉": "101200100",
    "西安": "101110100",
    "苏州": "101190400",
    "天津": "101030100",
    "重庆": "101040100",
    "长沙": "101250100",
    "厦门": "101230200",
    "佛山": "101280800",
    "东莞": "101281600",
    "珠海": "101280700",
    "肇庆": "101280900",
}


def build_boss_zhipin_url(role: str = "", city: str = "", skills: list[str] | None = None) -> tuple[str, str]:
    """根据岗位方向、期望城市与简历核心技能，构造 BOSS 直聘官方公开搜索页外链。

    仅拼接岗位方向与最多 2 个不重复核心技能词，避免关键词过长导致搜索无结果，
    且绝不携带任何个人敏感信息。
    """
    clean_role = (role or "").strip()
    clean_city = (city or "").strip().removesuffix("市")
    tokens: list[str] = []
    if clean_role:
        tokens.append(clean_role)

    role_lower = clean_role.casefold()
    max_skills = 2 if clean_role else 3
    added = 0
    for sk in skills or []:
        s = str(sk).strip()
        if not s or s.casefold() in role_lower or any(s.casefold() == t.casefold() for t in tokens):
            continue
        tokens.append(s)
        added += 1
        if added >= max_skills:
            break

    query = " ".join(tokens) or "人工智能 实习"
    params = {"query": query}
    city_code = BOSS_CITY_CODES.get(clean_city)
    if city_code:
        params["city"] = city_code
    elif clean_city:
        params["query"] = f"{clean_city} {query}"

    return f"https://www.zhipin.com/web/geek/job?{urlencode(params)}", params["query"]


class JobSearchError(RuntimeError):
    """职位搜索服务未能完成请求。"""


_JOB_SCHEMA = {
    "type": "object",
    "properties": {
        "jobs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "title": {"type": "string"},
                    "company": {"type": "string"},
                    "location": {"type": "string"},
                    "jd": {"type": "string"},
                },
                "required": ["url", "title", "company", "location", "jd"],
            },
        },
    },
    "required": ["jobs"],
}


def _source_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and parts.hostname and not parts.username and not parts.password:
            return urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))
    except ValueError:
        pass
    return ""


def search_jobs(api_key: str, skills: list[str], role: str, city: str) -> list[dict]:
    """从公开职位详情页提取公司、岗位和可溯源的 JD。"""
    directions = " ".join(part for part in (city, role, " ".join(skills[:8])) if part)
    body = {
        "query": f"{directions} 公司招聘职位详情 实习 校招 社招 岗位职责 任职要求 job description",
        "type": "auto",
        "numResults": 20,
        "userLocation": "CN",
        "contents": {"text": True, "highlights": True},
        "outputSchema": _JOB_SCHEMA,
        "systemPrompt": (
            "只提取搜索结果中公开且独立的招聘职位详情页。跳过列表、文章和已关闭的职位。"
            "每个岗位保留该搜索结果的 URL、公司、名称、地点，未知地点用空字符串。"
            "jd 从同一页面逐字复制一段岗位职责或任职要求，保留原文，禁止改写或拼接。"
            "无法确认公司、岗位、URL 或 JD 原文时跳过该岗位。"
        ),
    }
    request = Request(
        "https://api.exa.ai/search",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-api-key": api_key},
        method="POST",
    )
    try:
        with urlopen(request, timeout=35) as response:
            payload = json.load(response)
        sources = {
            _source_url(item["url"]): item
            for item in payload["results"]
        }
        if not sources:
            return []
        output = payload["output"]["content"]
        jobs = json.loads(output)["jobs"] if isinstance(output, str) else output["jobs"]
        if not isinstance(jobs, list):
            raise ValueError("jobs must be a list")
    except HTTPError as error:
        if error.code in (401, 403):
            raise JobSearchError("Exa API Key 无效或无访问权限，请检查 .env 中的 EXA_API_KEY 配置。") from error
        if error.code == 429:
            raise JobSearchError("职位搜索请求过于频繁（已触发限流），请稍后再试。") from error
        raise JobSearchError(f"职位搜索服务返回异常状态（HTTP {error.code}），请稍后重试。") from error
    except TimeoutError as error:
        raise JobSearchError("职位搜索请求超时，请检查网络连接或稍后重试。") from error
    except (URLError, OSError, ValueError, KeyError, TypeError) as error:
        raise JobSearchError("职位搜索服务暂时不可用，请检查 Exa 配置或稍后重试。") from error

    result = []
    seen_urls = set()
    seen_jobs = set()
    resume_skills = {skill.casefold() for skill in skills}
    for job in jobs:
        if not isinstance(job, dict) or not all(isinstance(job.get(key), str) for key in ("url", "title", "company", "location", "jd")):
            continue
        url = _source_url(job["url"])
        title, company, job_location, jd = (job[key].strip() for key in ("title", "company", "location", "jd"))
        if not url or url in seen_urls or url not in sources or not title or not company or len(jd) < 25:
            continue
        source = sources[url]
        excerpts = [source.get("text") or "", *(source.get("highlights") or [])]
        normalized_jd = re.sub(r"\s+", "", jd)
        if not any(normalized_jd in re.sub(r"\s+", "", excerpt) for excerpt in excerpts if isinstance(excerpt, str)):
            continue
        identity = (title.casefold(), company.casefold(), job_location.casefold(), normalized_jd)
        if identity in seen_jobs:
            continue
        seen_urls.add(url)
        seen_jobs.add(identity)
        job_skills = extract_skills_from_text(jd)
        matched = [skill for skill in job_skills if skill.casefold() in resume_skills]
        missing = [skill for skill in job_skills if skill.casefold() not in resume_skills]
        result.append({
            "title": title,
            "company": company,
            "location": job_location,
            "jd": jd,
            "url": url,
            "matched": matched,
            "missing": missing,
            "skills": job_skills,
            "score": round(100 * len(matched) / len(job_skills), 1) if job_skills else None,
        })
    return sorted(result, key=lambda item: (item["score"] is not None, item["score"] or 0, len(item["matched"])), reverse=True)
