"""验证职位搜索仅发送必要关键词，并展示可溯源的职位原文。"""

import io
import json


def test_job_search_upload_ranks_and_verifies_sources(app, client, monkeypatch):
    app.config["EXA_API_KEY"] = "test-search-key"
    best_jd = "岗位职责：使用 Python 和 Flask 开发、测试和维护后台接口，参与代码评审和系统部署。"
    second_jd = "岗位职责：使用 Python 和 Docker 进行开发部署，维护日常测试与交付流程。"
    best = {"url": "https://example.com/jobs/1", "title": "后端工程师", "company": "实例公司", "location": "广州", "jd": best_jd}
    second = {**best, "url": "https://example.com/jobs/2", "title": "部署工程师", "jd": second_jd}
    unverified = {**best, "url": "https://example.com/jobs/3", "title": "无原文岗位"}
    closed = {**best, "url": "https://example.com/jobs/4", "title": "已关闭的后端岗"}
    expired = {**best, "url": "https://example.com/jobs/5", "title": "已过期的后端岗"}
    removed = {**best, "url": "https://example.com/jobs/6", "title": "已下线的后端岗"}
    jobs = [second, best, best, unverified, closed, expired, removed]
    requests = []

    def fake_open(request, timeout):
        body = json.loads(request.data)
        requests.append(request.full_url)
        assert request.get_header("X-api-key") == "test-search-key"
        if request.full_url.endswith("/search"):
            assert "Docker Python" in body["query"] and "广州" in body["query"]
            assert all(term not in body["query"] for term in ("测试姓名", "example.net", "LangGraph", "Flask", "Redis"))
            response = {
                "results": [
                    {"url": job["url"], "text": "不同的页面文本" if job is unverified else job["jd"]}
                    for job in jobs
                ],
                "output": {"content": json.dumps({"jobs": jobs})},
            }
        else:
            assert request.full_url == "https://api.exa.ai/contents"
            assert body["maxAgeHours"] == 0 and unverified["url"] not in body["urls"]
            response = {
                "results": [
                    {"url": best["url"], "text": f"职位状态：招聘中\n{best_jd}"},
                    {"url": closed["url"], "text": f"该职位已关闭\n{best_jd}"},
                    {"url": expired["url"], "text": f"投递截止：2020年1月2日\n{best_jd}"},
                ],
                "statuses": [
                    {"id": job["url"], "status": "success", "source": "crawled"}
                    for job in (best, closed, expired)
                ] + [
                    {"id": job["url"], "status": "error", "error": {"httpStatusCode": code}}
                    for job, code in ((second, 504), (removed, 410))
                ],
            }
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr("app_pkg.services.job_search.urlopen", fake_open)
    preview = client.post("/job-search", data={
        "step": "preview",
        "resume_file": (io.BytesIO(
            "姓名：测试姓名\n邮箱：sample@example.net\n专业技能：Python、Flask，未使用 Redis。\n"
            "项目经历\n技术栈：LangGraph、Docker、K8s。".encode()
        ), "resume.txt"),
        "role": "后端实习",
        "city": "广州",
    })
    assert preview.status_code == 200
    assert not requests
    assert 'name="keywords"' in preview.text
    assert "LangGraph、Docker、Kubernetes、Python、Flask</textarea>" in preview.text
    assert "Redis" not in preview.text

    response = client.post("/job-search", data={
        "step": "search", "keywords": "Docker，Python、docker", "role": "后端实习", "city": "广州",
    })
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert len(requests) == 2
    assert html.index("后端工程师") < html.index("部署工程师")
    assert "原页显示开放" in html and "状态待确认" in html
    assert html.count(best["url"]) == 1
    assert best_jd in html and "实例公司" in html
    assert "无原文岗位" not in html
    assert all(label not in html for label in ("已关闭的后端岗", "已过期的后端岗", "已下线的后端岗"))


def test_job_search_unconfigured_and_saved_record(app, client, monkeypatch):
    assert client.post("/job-search", data={"step": "search"}).status_code == 503
    app.config["EXA_API_KEY"] = "test-search-key"
    record = client.post("/api/analyze", data={
        "resume_text": "姓名：测试用户\n技能：Python、Flask，熟悉应用接口和软件测试。",
        "job_id": "1",
    }).get_json()["record"]
    path = f"/job-search?record_id={record['id']}"
    assert app.test_client().post(path).status_code == 404

    def fake_search(api_key, skills, role, city):
        assert {"Python", "Flask"} <= set(skills)
        return []

    monkeypatch.setattr("app_pkg.routes.web.search_jobs", fake_search)
    response = client.post(path, data={"step": "search", "keywords": "Python、Flask"})
    assert response.status_code == 200
    assert "未找到符合条件的公开岗位" in response.get_data(as_text=True)


def test_job_search_record_get_prefills_role_and_skills(app, client):
    app.config["EXA_API_KEY"] = "test-search-key"
    record = client.post("/api/analyze", data={
        "resume_text": "姓名：测试用户\n技能：Python、Flask、PyTorch，熟悉大模型应用开发。",
        "job_title": "大模型应用开发实习生",
        "jd_text": "熟悉 Python、Flask、Prompt、RAG 与大模型应用开发。",
    }).get_json()["record"]

    resp = client.get(f"/job-search?record_id={record['id']}")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "大模型应用开发实习生" in html
    assert "Python" in html and "Flask" in html


def test_job_search_handles_http_errors_cleanly(monkeypatch):
    from urllib.error import HTTPError
    import pytest
    from app_pkg.services.job_search import JobSearchError, search_jobs

    def fake_401(request, timeout):
        raise HTTPError(request.full_url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr("app_pkg.services.job_search.urlopen", fake_401)
    with pytest.raises(JobSearchError, match="EXA_API_KEY"):
        search_jobs("bad-key", ["Python"], "后端", "广州")


def test_boss_zhipin_url_builder_and_page_rendering(client):
    from app_pkg.services.job_search import build_boss_zhipin_url

    url, query = build_boss_zhipin_url(
        role="大模型应用开发实习生",
        city="广州市",
        skills=["Python", "RAG", "Flask", "Docker"],
    )
    assert url.startswith("https://www.zhipin.com/web/geek/job?")
    assert "city=101280100" in url
    assert query == "大模型应用开发实习生 Python RAG"

    # 即使未配置 EXA_API_KEY，联网找岗页也应渲染 BOSS 直聘合规直达按钮
    resp = client.get("/job-search")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'id="bossZhipinBtn"' in html
    assert "https://www.zhipin.com/web/geek/job?" in html


def test_search_skill_extraction_prioritizes_project_evidence_and_resolves_aliases():
    from app_pkg.services.job_search_skills import extract_search_skills

    skills = extract_search_skills(
        "专业技能：了解 JavaScript、Python，未使用 Redis。\n"
        "项目经历\n基于 Node.js 搭建应用，使用 Spring Boot 和向量数据库。",
        {"skills": ["Redis", "Python"], "projects": [{"tech_stack": ["Milvus"]}]},
    )
    assert skills == ["Node.js", "SpringBoot", "向量数据库", "Milvus", "Python", "JavaScript"]
    assert extract_search_skills("技术栈：Node.js、Vue.js") == ["Node.js", "Vue"]


def test_job_search_rejects_private_edited_keywords(app, client, monkeypatch):
    app.config["EXA_API_KEY"] = "test-search-key"

    def fail(*args):
        raise AssertionError("未通过校验的关键词不应发送给 Exa")

    monkeypatch.setattr("app_pkg.routes.web.search_jobs", fail)
    response = client.post("/job-search", data={"step": "search", "keywords": "Docker、me@example.com"})
    assert response.status_code == 400
    assert "移除个人联系方式" in response.text
