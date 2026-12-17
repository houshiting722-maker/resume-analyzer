"""检索公开招聘信息，并使用岗位 JD 对简历技能进行匹配。"""

import json
import re
from datetime import date, datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from app_pkg.services.job_search_skills import extract_search_skills

MAX_SEARCH_SKILLS = 8

_CLOSED = re.compile(
    r"(?:职位|岗位)已(?:关闭|下线|失效|过期|招满)|(?:职位|岗位)已?暂停招聘|"
    r"招聘已(?:结束|截止)|(?:该|此)(?:职位|岗位)(?:已?停止招聘|不再招聘|不存在)|"
    r"已停止接受(?:申请|投递|简历)|不再接受(?:申请|投递|简历)|(?:投递|申请)(?:已截止|通道已关闭)|"
    r"\b(?:this (?:job|position) is (?:closed|no longer (?:available|open))|"
    r"no longer accepting applications|job (?:has expired|not found)|applications (?:are )?closed|"
    r"this (?:job|position) has been (?:filled|closed))\b",
    re.IGNORECASE,
)
_OPEN = re.compile(
    r"(?m)^[ \t]*(?:[-*#]+[ \t]*)?(?:职位状态[：:]\s*|招聘状态[：:]\s*)?"
    r"(?:正在招聘|招聘中|开放申请|正在接受申请|applications are open|now accepting applications)[。.! \t]*$",
    re.IGNORECASE,
)
_DEADLINE = re.compile(
    r"(?:有效期至|投递截止(?:日期|时间)?|申请截止(?:日期|时间)?|报名截止(?:日期|时间)?|招聘截止(?:日期|时间)?|"
    r"截止(?:日期|时间)|closing date|application deadline|apply by|validThrough)"
    r"[\s:：\"']*(?:至\s*)?(\d{4})[-/\.年](\d{1,2})[-/\.月](\d{1,2})(?!\d)",
    re.IGNORECASE,
)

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


def _exa_request(endpoint: str, body: dict, api_key: str, timeout: int) -> dict:
    request = Request(
        f"https://api.exa.ai/{endpoint}",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-api-key": api_key},
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        payload = json.load(response)
    if not isinstance(payload, dict):
        raise ValueError("Invalid Exa response")
    return payload


def _page_status(page: str, today: date) -> str:
    if _CLOSED.search(page):
        return "closed"
    for match in _DEADLINE.finditer(page):
        try:
            deadline = date(*(int(part) for part in match.groups()))
        except ValueError:
            continue
        if deadline < today:
            return "expired"
    return "unknown"


def _live_contents(api_key: str, urls: list[str]) -> tuple[dict, set[str]]:
    if not urls:
        return {}, set()
    try:
        payload = _exa_request(
            "contents", {"urls": urls, "text": True, "maxAgeHours": 0, "livecrawlTimeout": 8000},
            api_key, timeout=12,
        )
    except (OSError, ValueError):
        return {}, set()
    statuses = {
        item["id"]: item for item in (payload.get("statuses") or [])
        if isinstance(item, dict) and isinstance(item.get("id"), str)
    }
    requested = set(urls)
    unavailable = {
        _source_url(url) for url, item in statuses.items()
        if item.get("status") == "error" and isinstance(item.get("error"), dict)
        and item["error"].get("httpStatusCode") in (404, 410)
    } & requested
    pages = {}
    for item in payload.get("results") or []:
        if not isinstance(item, dict) or not isinstance(item.get("url"), str):
            continue
        url = _source_url(item["url"])
        item_id = item.get("id")
        status = statuses.get(url) or (statuses.get(item_id) if isinstance(item_id, str) else None)
        if (
            url in requested and status
            and status.get("status") == "success" and status.get("source") == "crawled"
            and isinstance(item.get("text"), str) and item["text"].strip()
        ):
            pages[url] = item["text"]
    return pages, unavailable


def _contains_jd(page: str, jd: str) -> bool:
    return re.sub(r"\s+", "", jd) in re.sub(r"\s+", "", page)


def search_jobs(api_key: str, skills: list[str], role: str, city: str) -> list[dict]:
    """从公开职位详情页提取公司、岗位和可溯源的 JD。"""
    directions = " ".join(part for part in (city, role, " ".join(skills[:MAX_SEARCH_SKILLS])) if part)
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
    try:
        payload = _exa_request("search", body, api_key, timeout=35)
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

    candidates = []
    seen_urls = set()
    for job in jobs:
        if not isinstance(job, dict) or not all(isinstance(job.get(key), str) for key in ("url", "title", "company", "location", "jd")):
            continue
        url = _source_url(job["url"])
        title, company, job_location, jd = (job[key].strip() for key in ("title", "company", "location", "jd"))
        if not url or url in seen_urls or url not in sources or not title or not company or len(jd) < 25:
            continue
        source = sources[url]
        excerpts = [source.get("text") or "", *(source.get("highlights") or [])]
        if not any(_contains_jd(excerpt, jd) for excerpt in excerpts if isinstance(excerpt, str)):
            continue
        seen_urls.add(url)
        candidates.append((url, title, company, job_location, jd, excerpts))

    live_pages, unavailable = _live_contents(api_key, [candidate[0] for candidate in candidates])
    today = datetime.now(timezone(timedelta(hours=8))).date()
    resume_skills = {skill.casefold() for skill in skills + extract_search_skills("、".join(skills))}
    result = []
    for url, title, company, job_location, jd, excerpts in candidates:
        if url in unavailable:
            continue
        live_page = live_pages.get(url, "")
        evidence = live_page or "\n".join(excerpt for excerpt in excerpts if isinstance(excerpt, str))
        if _page_status(evidence, today) in {"closed", "expired"}:
            continue
        is_open = bool(live_page and _contains_jd(live_page, jd) and _OPEN.search(live_page))
        job_skills = extract_search_skills(jd, extra_skills=skills)
        matched = [skill for skill in job_skills if skill.casefold() in resume_skills]
        missing = [skill for skill in job_skills if skill.casefold() not in resume_skills]
        result.append({
            "title": title,
            "company": company,
            "location": job_location,
            "jd": jd,
            "url": url,
            "status": "open" if is_open else "unknown",
            "matched": matched,
            "missing": missing,
            "skills": job_skills,
            "score": round(100 * len(matched) / len(job_skills), 1) if job_skills else None,
        })
    ranked = sorted(
        result,
        key=lambda item: (item["status"] == "open", item["score"] is not None, item["score"] or 0, len(item["matched"])),
        reverse=True,
    )
    distinct = {}
    for item in ranked:
        identity = (
            item["title"].casefold(), item["company"].casefold(), item["location"].casefold(),
            re.sub(r"\s+", "", item["jd"]),
        )
        distinct.setdefault(identity, item)
    return list(distinct.values())
