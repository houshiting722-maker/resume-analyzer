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

    def fake_open(request, timeout):
        body = json.loads(request.data)
        assert request.full_url == "https://api.exa.ai/search"
        assert request.get_header("X-api-key") == "test-search-key"
        assert "Python" in body["query"] and "广州" in body["query"]
        assert "测试姓名" not in body["query"] and "example.net" not in body["query"]
        response = {
            "results": [
                {"url": best["url"], "text": best_jd},
                {"url": second["url"], "text": second_jd},
                {"url": unverified["url"], "text": "不同的页面文本"},
            ],
            "output": {"content": json.dumps({"jobs": [second, best, best, unverified]})},
        }
        return io.BytesIO(json.dumps(response).encode())

    monkeypatch.setattr("app_pkg.services.job_search.urlopen", fake_open)
    response = client.post("/job-search", data={
        "resume_file": (io.BytesIO("姓名：测试姓名\n邮箱：sample@example.net\n专业技能：Python、Flask，熟悉软件开发。".encode()), "resume.txt"),
        "role": "后端实习",
        "city": "广州",
    })
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert html.index("后端工程师") < html.index("部署工程师")
    assert html.count(best["url"]) == 1
    assert best_jd in html and "实例公司" in html
    assert "无原文岗位" not in html


def test_job_search_unconfigured_and_saved_record(app, client, monkeypatch):
    assert client.post("/job-search").status_code == 503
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
    response = client.post(path)
    assert response.status_code == 200
    assert "未找到可核验 JD 原文的岗位" in response.get_data(as_text=True)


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
