"""Flask Web 页面与 RESTful API 接口集成测试。"""

import io
import json

from app_pkg.models import AnalysisRecord, GuestRecordOwner, Resume, db


def test_health_and_pages_return_200(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["ok"] is True
    assert data["llm_mode_effective"] == "mock"
    assert data["stats"]["jobs"] >= 5

    for route in ["/", "/history", "/jobs", "/auth"]:
        page_resp = client.get(route)
        assert page_resp.status_code == 200


def test_analyze_docx_full_workflow_and_history_crud(client, sample_docx_bytes):
    # 1. 上传 Word 简历 + 指定预设岗位执行分析
    resp = client.post(
        "/api/analyze",
        data={
            "resume_file": (io.BytesIO(sample_docx_bytes), "张测试_简历.docx"),
            "job_id": "1",
            "privacy_mask": "true",
            "prompt_strategy": "optimized",
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 201
    payload = resp.get_json()
    assert payload["ok"] is True
    rec = payload["record"]
    rec_id = rec["id"]

    # 验证隐私脱敏已生效（手机 + 邮箱至少脱敏 2 处）
    assert rec["resume"]["privacy_masked"] is True
    assert rec["resume"]["mask_stats"]["total"] >= 2
    assert 0 <= rec["total_score"] <= 100
    with client.application.app_context():
        resume = db.session.get(Resume, rec["resume_id"])
        assert resume.raw_text == resume.masked_text == ""

    # 2. 查询历史记录列表与详情页
    list_resp = client.get("/api/records?min_score=10")
    assert list_resp.status_code == 200
    assert list_resp.get_json()["total"] == 1

    detail_api = client.get(f"/api/records/{rec_id}")
    assert detail_api.status_code == 200

    detail_page = client.get(f"/records/{rec_id}")
    assert detail_page.status_code == 200

    # 3. 导出 Markdown 报告
    export_resp = client.get(f"/api/records/{rec_id}/export")
    assert export_resp.status_code == 200
    assert "智能简历分析报告" in export_resp.get_data(as_text=True)

    # 4. 再创建一条文本简历分析记录并测试横向对比
    resp2 = client.post(
        "/api/analyze",
        data={
            "resume_text": "姓名：对比测试\n教育背景：某大学 人工智能 本科\n专业技能：Python、Pandas、SQL、Scikit-learn。",
            "job_title": "数据分析实习生",
            "jd_text": "熟悉 Python、Pandas、SQL、Scikit-learn 与数据可视化。",
            "privacy_mask": "false",
            "prompt_strategy": "baseline",
        },
        content_type="multipart/form-data",
    )
    assert resp2.status_code == 201
    rec2_id = resp2.get_json()["record"]["id"]

    cmp_resp = client.get(f"/api/records/compare?ids={rec_id},{rec2_id}")
    assert cmp_resp.status_code == 200
    assert len(cmp_resp.get_json()["records"]) == 2

    # 5. 删除记录
    del_resp = client.delete(f"/api/records/{rec_id}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/records/{rec_id}").status_code == 404
    with client.application.app_context():
        assert db.session.get(Resume, rec["resume_id"]) is None
        assert db.session.get(GuestRecordOwner, rec_id) is None


def test_record_access_is_scoped_to_account_or_guest_session(app, client):
    other_guest = app.test_client()
    account = app.test_client()
    account.post("/auth", data={"action": "login", "username": "demo", "password": "123456"})

    def create_record(browser, title):
        response = browser.post("/api/analyze", data={
            "resume_text": "姓名：示例用户\n专业技能：Python、Flask，具备团队开发经验。",
            "job_title": title,
            "jd_text": "负责团队协作和沟通，提交工作记录并及时反馈。",
        })
        assert response.status_code == 201
        record = response.get_json()["record"]
        assert record["rule_skill_rate"] is None
        return record["id"]

    guest_id = create_record(client, "游客专属岗位")
    other_id = create_record(other_guest, "另一游客岗位")
    account_id = create_record(account, "账号专属岗位")
    with app.app_context():
        db.session.delete(db.session.get(GuestRecordOwner, other_id))
        db.session.commit()

    assert [r["id"] for r in client.get("/api/records").get_json()["records"]] == [guest_id]
    assert [r["id"] for r in account.get("/api/records").get_json()["records"]] == [account_id]
    assert other_guest.get("/api/records").get_json()["records"] == []
    for path in ("/", "/history"):
        visible_html = client.get(path).get_data(as_text=True)
        assert "游客专属岗位" in visible_html
        assert "账号专属岗位" not in visible_html

    assert client.get(f"/api/records/{account_id}").status_code == 404
    assert client.delete(f"/api/records/{account_id}").status_code == 404
    assert client.get(f"/api/records/{account_id}/export").status_code == 404
    assert client.get(f"/api/records/compare?ids={guest_id},{account_id}").status_code == 404
    assert client.get(f"/records/{account_id}").status_code == 302
    assert client.get(f"/job-search?record_id={account_id}").status_code == 404
    assert account.get(f"/api/records/{account_id}").status_code == 200
    assert account.get(f"/api/records/{guest_id}").status_code == 404

    with app.app_context():
        guest_record = db.session.get(AnalysisRecord, guest_id)
        resume_id = guest_record.resume_id
        related_record = AnalysisRecord(user_id=guest_record.user_id, resume_id=resume_id, job_title="共用简历", jd_text="共用简历")
        db.session.add(related_record)
        db.session.commit()

    assert client.delete(f"/api/records/{guest_id}").status_code == 200
    with app.app_context():
        assert db.session.get(Resume, resume_id) is not None


def test_analyze_error_handling_cases(client):
    # 缺少岗位要求
    r1 = client.post("/api/analyze", data={"resume_text": "这是一份测试简历内容" * 5})
    assert r1.status_code == 400

    # 缺少简历文件与文本
    r2 = client.post("/api/analyze", data={"job_title": "AI", "jd_text": "熟悉 Python 与深度学习算法研发。"})
    assert r2.status_code == 400

    # 不支持的文件扩展名
    r3 = client.post(
        "/api/analyze",
        data={
            "resume_file": (io.BytesIO(b"bad binary"), "virus.exe"),
            "job_title": "AI",
            "jd_text": "熟悉 Python 与深度学习算法研发。",
        },
        content_type="multipart/form-data",
    )
    assert r3.status_code == 400


def test_jobs_crud_and_user_auth(client):
    # 创建并删除岗位模板
    create_resp = client.post(
        "/api/jobs",
        json={
            "title": "视觉算法实习生",
            "category": "计算机视觉",
            "required_skills": "Python, PyTorch, YOLO, OpenCV",
            "jd_text": "负责目标检测与图像分类模型的训练、评估与部署落地。",
        },
    )
    assert create_resp.status_code == 201
    job_id = create_resp.get_json()["job"]["id"]

    del_resp = client.delete(f"/api/jobs/{job_id}")
    assert del_resp.status_code == 200

    # 注册、退出、登录流程
    reg = client.post(
        "/auth",
        data={"action": "register", "username": "alice", "password": "password123"},
        follow_redirects=True,
    )
    assert reg.status_code == 200
    assert "alice" in reg.get_data(as_text=True)

    client.get("/logout")
    login = client.post(
        "/auth",
        data={"action": "login", "username": "demo", "password": "123456"},
        follow_redirects=True,
    )
    assert login.status_code == 200
    assert "demo" in login.get_data(as_text=True)


def test_interview_prep_api_generate_cache_force_and_access_control(app, client):
    """验证定向面试押题接口：首次生成、缓存命中、force 刷新与越权/404 拦截。"""
    # 1. 游客创建分析记录
    create_resp = client.post(
        "/api/analyze",
        data={
            "resume_text": (
                "姓名：面试测试同学\n教育背景：广东理工学院 人工智能 本科\n"
                "专业技能：Python、Flask、SQLite、Git。\n"
                "项目名称：基于大语言模型的智能简历分析系统\n负责文档解析、隐私脱敏与两阶段评分。"
            ),
            "job_id": "1",
            "privacy_mask": "true",
        },
        content_type="multipart/form-data",
    )
    assert create_resp.status_code == 201
    rec_id = create_resp.get_json()["record"]["id"]
    assert create_resp.get_json()["record"]["interview_prep"] is None

    # 2. 首次生成（应未命中缓存并持久化入库）
    first_resp = client.post(f"/api/records/{rec_id}/interview-prep")
    assert first_resp.status_code == 200
    first_data = first_resp.get_json()
    assert first_data["ok"] is True
    assert first_data["cached"] is False
    assert 4 <= len(first_data["interview_prep"]["questions"]) <= 8
    assert "metrics" in first_data

    # 验证详情接口与详情页可读取缓存结果
    detail_api = client.get(f"/api/records/{rec_id}").get_json()
    assert detail_api["record"]["interview_prep"] == first_data["interview_prep"]
    detail_html = client.get(f"/records/{rec_id}").get_data(as_text=True)
    assert "generateInterviewPrepBtn" in detail_html
    assert "initInterviewPrep" in detail_html

    # 3. 二次请求（不带 force，应直接命中缓存）
    second_resp = client.post(f"/api/records/{rec_id}/interview-prep")
    assert second_resp.status_code == 200
    second_data = second_resp.get_json()
    assert second_data["ok"] is True
    assert second_data["cached"] is True
    assert second_data["interview_prep"] == first_data["interview_prep"]

    # 4. 传入 force=true（JSON 体及查询参数均应强制重新生成）
    force_json_resp = client.post(f"/api/records/{rec_id}/interview-prep", json={"force": True})
    assert force_json_resp.status_code == 200
    assert force_json_resp.get_json()["cached"] is False

    force_qs_resp = client.post(f"/api/records/{rec_id}/interview-prep?force=true")
    assert force_qs_resp.status_code == 200
    assert force_qs_resp.get_json()["cached"] is False

    # 5. 越权访问其他账号记录与不存在记录均返回 404
    account = app.test_client()
    account.post("/auth", data={"action": "login", "username": "demo", "password": "123456"})
    acc_create = account.post(
        "/api/analyze",
        data={
            "resume_text": "姓名：账号用户\n专业技能：Python、PyTorch，参与视觉检测项目。",
            "job_title": "算法实习生",
            "jd_text": "熟悉 Python、PyTorch、OpenCV 与模型部署优化。",
        },
    )
    assert acc_create.status_code == 201
    acc_rec_id = acc_create.get_json()["record"]["id"]

    assert client.post(f"/api/records/{acc_rec_id}/interview-prep").status_code == 404
    assert client.post("/api/records/999999/interview-prep").status_code == 404


def test_analyze_rolls_back_on_db_commit_failure(client, monkeypatch):
    """验证 /api/analyze 写入数据库失败时执行回滚并返回 500，不影响后续请求。"""
    def boom():
        raise RuntimeError("simulated db failure")

    monkeypatch.setattr(db.session, "commit", boom)
    resp = client.post(
        "/api/analyze",
        data={
            "resume_text": "姓名：回滚测试\n教育背景：某大学 人工智能 本科\n专业技能：Python、Flask、SQLite。",
            "job_title": "Python 后端",
            "jd_text": "熟悉 Python、Flask、SQLite 与自动化测试。",
        },
    )
    assert resp.status_code == 500
    assert resp.get_json()["ok"] is False

    # 恢复 commit 后会话应仍可正常查询
    monkeypatch.undo()
    assert client.get("/api/records").status_code == 200


def test_star_rewrite_api_workflow_and_boundaries(app, client):
    """验证追问式 STAR 改写两个接口：正常两步流转、空 qa_pairs 跳过、越界 400 与越权/不存在 404。"""
    create_resp = client.post(
        "/api/analyze",
        data={
            "resume_text": (
                "姓名：改写测试同学\n教育背景：广东理工学院 人工智能 本科\n"
                "专业技能：Python、Flask、SQLite、Git。\n"
                "项目名称：智能简历分析与匹配系统\n负责 PDF/Word 文档解析、隐私脱敏与人岗匹配评分。"
            ),
            "job_id": "1",
            "privacy_mask": "true",
        },
        content_type="multipart/form-data",
    )
    assert create_resp.status_code == 201
    rec_id = create_resp.get_json()["record"]["id"]

    # 详情页应渲染触发按钮与弹窗
    detail_html = client.get(f"/records/{rec_id}").get_data(as_text=True)
    assert "js-star-rewrite-btn" in detail_html
    assert "starRewriteModal" in detail_html

    # Step 1：获取引导追问
    q_resp = client.post(f"/api/records/{rec_id}/projects/0/star-questions")
    assert q_resp.status_code == 200
    q_data = q_resp.get_json()
    assert q_data["ok"] is True
    assert 2 <= len(q_data["star_questions"]["questions"]) <= 3

    # Step 2 A：正常带回答 + 严谨写实档
    rw_resp = client.post(
        f"/api/records/{rec_id}/projects/0/star-rewrite",
        json={
            "polish_mode": "factual",
            "qa_pairs": [
                {"question": q_data["star_questions"]["questions"][0]["question"], "answer": "独立完成了多格式解析和异常兜底"},
                {"question": "空回答测试", "answer": "   "},
            ],
        },
    )
    assert rw_resp.status_code == 200
    rw_data = rw_resp.get_json()
    assert rw_data["ok"] is True
    assert rw_data["star_rewrite"]["polish_mode"] == "factual"
    assert len(rw_data["star_rewrite"]["versions"]) == 3
    assert any("多格式解析" in v["content"] for v in rw_data["star_rewrite"]["versions"])

    # Step 2 B：零门槛跳过（空 qa_pairs + 非法 polish_mode 回退为 professional）
    skip_resp = client.post(
        f"/api/records/{rec_id}/projects/0/star-rewrite",
        json={"qa_pairs": [], "polish_mode": "unknown"},
    )
    assert skip_resp.status_code == 200
    skip_data = skip_resp.get_json()
    assert skip_data["star_rewrite"]["polish_mode"] == "professional"
    assert len(skip_data["star_rewrite"]["versions"]) == 3
    assert 1 <= len(skip_data["star_rewrite"]["interview_warnings"]) <= 3

    # 项目索引越界返回 400
    assert client.post(f"/api/records/{rec_id}/projects/99/star-questions").status_code == 400
    assert client.post(f"/api/records/{rec_id}/projects/99/star-rewrite", json={}).status_code == 400

    # 越权访问其他账号记录与不存在记录返回 404
    account = app.test_client()
    account.post("/auth", data={"action": "login", "username": "demo", "password": "123456"})
    acc_create = account.post(
        "/api/analyze",
        data={
            "resume_text": "姓名：账号用户\n专业技能：Python、PyTorch。\n项目名称：视觉检测实验\n使用 YOLO 完成目标检测。",
            "job_title": "算法实习生",
            "jd_text": "熟悉 Python、PyTorch、OpenCV。",
        },
    )
    acc_rec_id = acc_create.get_json()["record"]["id"]
    assert client.post(f"/api/records/{acc_rec_id}/projects/0/star-questions").status_code == 404
    assert client.post(f"/api/records/{acc_rec_id}/projects/0/star-rewrite", json={}).status_code == 404
    assert client.post("/api/records/999999/projects/0/star-questions").status_code == 404
    assert client.post("/api/records/999999/projects/0/star-rewrite", json={}).status_code == 404


def _parse_sse_stream(raw_text: str) -> list[tuple[str, dict]]:
    events = []
    for block in raw_text.replace("\r\n", "\n").split("\n\n"):
        block = block.strip()
        if not block:
            continue
        evt_name = "message"
        data_lines = []
        for line in block.split("\n"):
            if line.startswith("event:"):
                evt_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((evt_name, json.loads("\n".join(data_lines))))
    return events


def test_analyze_stream_sse_events_persistence_and_errors(client, sample_docx_bytes, monkeypatch):
    """验证 POST /api/analyze/stream：SSE 事件顺序、游客 Cookie 持久化、前置 400 校验与流内错误处理。"""
    # 1. 正常上传 Word 简历执行流式分析
    resp = client.post(
        "/api/analyze/stream",
        data={
            "resume_file": (io.BytesIO(sample_docx_bytes), "流式测试简历.docx"),
            "job_id": "1",
            "privacy_mask": "true",
            "prompt_strategy": "optimized",
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    assert "text/event-stream" in resp.content_type
    assert resp.headers.get("Cache-Control") == "no-cache"
    assert resp.headers.get("X-Accel-Buffering") == "no"

    events = _parse_sse_stream(resp.get_data(as_text=True))
    event_names = [name for name, _ in events]
    assert "stage" in event_names
    assert "rule_match" in event_names
    assert "parsed_resume" in event_names
    assert "done" in event_names
    assert event_names.index("rule_match") < event_names.index("parsed_resume") < event_names.index("done")

    evt_map = {}
    for name, payload in events:
        evt_map.setdefault(name, []).append(payload)

    rule_payload = evt_map["rule_match"][0]
    assert "mask_stats" in rule_payload and rule_payload["mask_stats"]["total"] >= 2
    assert "rule_match" in rule_payload

    parsed_payload = evt_map["parsed_resume"][0]
    assert "parsed_resume" in parsed_payload
    assert "skills" in parsed_payload["parsed_resume"]

    done_payload = evt_map["done"][0]
    assert done_payload["ok"] is True
    rec_id = done_payload["record"]["id"]
    assert "metrics" in done_payload

    # 验证游客会话 Cookie 已在流启动前正确写入，后续可通过 GET /api/records/<id> 访问该持久化记录
    detail_resp = client.get(f"/api/records/{rec_id}")
    assert detail_resp.status_code == 200
    assert detail_resp.get_json()["record"]["id"] == rec_id

    # 2. 前置校验失败直接返回 400 JSON（不进入 SSE 流）
    bad_jd = client.post(
        "/api/analyze/stream",
        data={"resume_text": "这是一份用于校验流式前置参数的测试简历文本" * 3},
    )
    assert bad_jd.status_code == 400
    assert bad_jd.get_json()["ok"] is False

    bad_ext = client.post(
        "/api/analyze/stream",
        data={
            "resume_file": (io.BytesIO(b"bad binary"), "malware.exe"),
            "job_title": "AI",
            "jd_text": "熟悉 Python、Flask 与大模型应用工程化落地。",
        },
        content_type="multipart/form-data",
    )
    assert bad_ext.status_code == 400
    assert bad_ext.get_json()["ok"] is False

    # 3. 流执行期间发生 LLMServiceError 时推送 error 事件
    from app_pkg.services.llm_service import DeepSeekAnalyzerService, LLMServiceError

    def failing_stream(self, *args, **kwargs):
        yield ("rule_match", {"rule_match": {"overlap_rate": 50.0, "matched_skills": ["Python"], "missing_skills": ["Docker"]}})
        raise LLMServiceError("模拟上游接口超时")

    monkeypatch.setattr(DeepSeekAnalyzerService, "analyze_resume_stream", failing_stream)
    err_resp = client.post(
        "/api/analyze/stream",
        data={
            "resume_text": "姓名：异常流测试\n专业技能：Python、Flask、SQLite，参与 Web 后端开发。",
            "job_title": "Python 后端",
            "jd_text": "熟悉 Python、Flask、Docker 与数据库优化。",
        },
    )
    assert err_resp.status_code == 200
    err_events = _parse_sse_stream(err_resp.get_data(as_text=True))
    assert any(name == "error" and "模拟上游接口超时" in payload.get("error", "") for name, payload in err_events)
