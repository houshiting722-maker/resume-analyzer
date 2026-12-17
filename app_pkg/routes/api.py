"""RESTful API 路由蓝图。

提供以下核心接口：
- GET    /api/health                  系统健康检查与模型模式查询
- POST   /api/analyze                 上传简历 + 指定岗位要求，执行完整智能分析（同步）
- POST   /api/analyze/stream          上传简历 + 指定岗位要求，按阶段 SSE 流式推送分析结果
- GET    /api/records                 查询历史分析记录（支持关键词/最低分筛选）
- GET    /api/records/<id>            获取单条分析记录完整详情
- POST   /api/records/<id>/interview-prep  基于简历短板生成/刷新定向面试押题
- POST   /api/records/<id>/projects/<idx>/star-questions  追问式 STAR 第一步：生成引导问题
- POST   /api/records/<id>/projects/<idx>/star-rewrite    追问式 STAR 第二步：多版本改写与防穿帮提示
- DELETE /api/records/<id>            删除指定分析记录
- GET    /api/records/<id>/export     导出分析报告为 Markdown 文件
- GET    /api/records/compare         多条历史分析记录横向对比
- GET    /api/jobs                    获取预设岗位模板列表
- POST   /api/jobs                    新增预设岗位模板
- DELETE /api/jobs/<id>               删除预设岗位模板
"""

import json
import logging
from flask import Blueprint, Response, current_app, jsonify, request, session, stream_with_context
from sqlalchemy import delete, update

from app_pkg.models import AnalysisRecord, GuestRecordOwner, JobPosition, Resume, db
from app_pkg.routes.job_access import visible_job_templates
from app_pkg.routes.record_access import ensure_guest_token, visible_records
from app_pkg.services.document_parser import DocumentParseError, read_resume_input
from app_pkg.services.llm_service import DeepSeekAnalyzerService, LLMServiceError
from app_pkg.services.privacy_masker import mask_resume_privacy

logger = logging.getLogger(__name__)
api_bp = Blueprint("api", __name__)


def build_analyzer_service() -> DeepSeekAnalyzerService:
    """根据当前 Flask 配置构造 DeepSeek 分析服务实例。"""
    cfg = current_app.config
    return DeepSeekAnalyzerService(
        api_key=cfg.get("DEEPSEEK_API_KEY", ""),
        base_url=cfg.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        model=cfg.get("DEEPSEEK_MODEL", "deepseek-chat"),
        mode=cfg.get("LLM_MODE", "auto"),
        timeout=cfg.get("DEEPSEEK_TIMEOUT", 60),
        max_retries=cfg.get("DEEPSEEK_MAX_RETRIES", 2),
    )


@api_bp.route("/health", methods=["GET"])
def health_check():
    """健康检查接口，返回当前运行模式与数据库统计。"""
    service = build_analyzer_service()
    try:
        effective_mode = service.resolve_effective_mode()
    except LLMServiceError as exc:
        effective_mode = f"error: {exc}"

    records = visible_records()
    return jsonify(
        {
            "ok": True,
            "llm_mode_configured": current_app.config.get("LLM_MODE"),
            "llm_mode_effective": effective_mode,
            "model": service.model,
            "stats": {
                "jobs": visible_job_templates().count(),
                "resumes": records.with_entities(AnalysisRecord.resume_id).distinct().count(),
                "records": records.count(),
            },
        }
    )


def _format_sse_event(event_name: str, data: dict) -> str:
    """格式化单条标准 SSE 数据帧。"""
    return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _prepare_analyze_request():
    """校验岗位参数、解析简历文件并完成前置 PII 脱敏（同步与流式接口共用）。"""
    job_id_raw = request.form.get("job_id", "").strip()
    job_title = request.form.get("job_title", "").strip()
    jd_text = request.form.get("jd_text", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    preset_skills = []
    job_obj = None

    if job_id_raw:
        try:
            job_id = int(job_id_raw)
        except ValueError:
            return None, (jsonify({"ok": False, "error": "岗位模板编号无效。"}), 400)
        if 0 < job_id <= 2**63 - 1:
            job_obj = visible_job_templates().filter_by(id=job_id).first()
        if job_obj is None:
            return None, (jsonify({"ok": False, "error": "岗位模板不存在。"}), 404)

    if job_obj is not None:
        if not job_title:
            job_title = job_obj.title
        template_jd = job_obj.jd_text.replace("\r\n", "\n").replace("\r", "\n").strip()
        jd_text = jd_text or template_jd
        if jd_text == template_jd:
            preset_skills = job_obj.required_skills

    if not jd_text or len(jd_text) < 10:
        return None, (jsonify({"ok": False, "error": "请先选择目标岗位或输入至少 10 字的岗位要求（JD）。"}), 400)

    if not job_title:
        job_title = "自定义目标岗位"

    privacy_mask_enabled = request.form.get("privacy_mask", "true").lower() in ("true", "1", "on", "yes")
    prompt_strategy = request.form.get("prompt_strategy", "optimized").strip().lower()
    if prompt_strategy not in ("optimized", "baseline"):
        prompt_strategy = "optimized"

    try:
        resume_input = read_resume_input(
            request.files.get("resume_file"),
            request.form.get("resume_text", ""),
            current_app.config["ALLOWED_EXTENSIONS"],
            current_app.config["MAX_RESUME_CHARS"],
        )
    except DocumentParseError as exc:
        return None, (jsonify({"ok": False, "error": str(exc)}), 400)

    if privacy_mask_enabled:
        text_for_llm, mask_stats = mask_resume_privacy(resume_input.text)
    else:
        mask_stats = {"phone": 0, "email": 0, "id_card": 0, "address": 0, "total": 0}
        text_for_llm = resume_input.text

    return (
        {
            "job_obj": job_obj,
            "job_title": job_title,
            "jd_text": jd_text,
            "preset_skills": preset_skills,
            "privacy_mask_enabled": privacy_mask_enabled,
            "prompt_strategy": prompt_strategy,
            "resume_input": resume_input,
            "text_for_llm": text_for_llm,
            "mask_stats": mask_stats,
        },
        None,
    )


def _persist_analysis_result(user_id, guest_token: str | None, prepared: dict, result: dict) -> AnalysisRecord:
    """将结构化简历与匹配评价写入 SQLite 并提交事务。"""
    resume_input = prepared["resume_input"]
    parsed_resume = result["parsed_resume"]
    evaluation = result["evaluation"]
    rule_match = result["rule_match"]
    metrics = result["metrics"]
    job_obj = prepared["job_obj"]

    resume_obj = Resume(
        user_id=user_id,
        filename=resume_input.filename,
        file_type=resume_input.file_type,
        file_size=resume_input.file_size,
        raw_text="",  # 保留旧库字段，新的分析记录只保存结构化结果
        masked_text="",
        privacy_masked=prepared["privacy_mask_enabled"],
        mask_stats_json=json.dumps(prepared["mask_stats"], ensure_ascii=False),
        parsed_json=json.dumps(parsed_resume, ensure_ascii=False),
    )
    db.session.add(resume_obj)
    db.session.flush()  # 获取自增 resume_obj.id

    overlap_rate = rule_match["overlap_rate"]
    record_obj = AnalysisRecord(
        user_id=user_id,
        resume_id=resume_obj.id,
        job_id=job_obj.id if job_obj else None,
        job_title=prepared["job_title"],
        jd_text=prepared["jd_text"],
        total_score=evaluation["total_score"],
        rule_skill_rate=AnalysisRecord.UNAVAILABLE_SKILL_RATE if overlap_rate is None else overlap_rate,
        dim_scores_json=json.dumps(evaluation["dim_scores"], ensure_ascii=False),
        matched_skills_json=json.dumps(evaluation["matched_skills"], ensure_ascii=False),
        missing_skills_json=json.dumps(evaluation["missing_skills"], ensure_ascii=False),
        strengths_json=json.dumps(evaluation["strengths"], ensure_ascii=False),
        weaknesses_json=json.dumps(evaluation["weaknesses"], ensure_ascii=False),
        suggestions_json=json.dumps(evaluation["suggestions"], ensure_ascii=False),
        evaluation_summary=evaluation["evaluation_summary"],
        prompt_strategy=metrics["prompt_strategy"],
        model_name=metrics["model_name"],
        llm_mode_used=metrics["llm_mode_used"],
        latency_ms=metrics["latency_ms"],
        prompt_tokens=metrics["prompt_tokens"],
        completion_tokens=metrics["completion_tokens"],
    )
    if user_id is None and guest_token:
        record_obj.guest_owner = GuestRecordOwner(session_token=guest_token)
    db.session.add(record_obj)
    db.session.commit()
    return record_obj


@api_bp.route("/analyze", methods=["POST"])
def analyze_resume_api():
    """上传 PDF/Word/TXT 简历（或粘贴文本）并结合岗位要求执行智能分析（同步接口）。"""
    prepared, err = _prepare_analyze_request()
    if err is not None:
        return err

    service = build_analyzer_service()
    try:
        result = service.analyze_resume(
            resume_text=prepared["text_for_llm"],
            job_title=prepared["job_title"],
            jd_text=prepared["jd_text"],
            preset_required_skills=prepared["preset_skills"],
            strategy=prepared["prompt_strategy"],
        )
    except LLMServiceError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502

    user_id = session.get("user_id")
    guest_token = ensure_guest_token() if user_id is None else None
    try:
        record_obj = _persist_analysis_result(user_id, guest_token, prepared, result)
    except Exception:
        db.session.rollback()
        logger.exception("保存简历分析记录到数据库失败")
        return jsonify({"ok": False, "error": "保存分析结果失败，请稍后重试。"}), 500

    return jsonify(
        {
            "ok": True,
            "record": record_obj.to_dict(include_resume=True),
            "rule_match": result["rule_match"],
            "metrics": result["metrics"],
        }
    ), 201


@api_bp.route("/analyze/stream", methods=["POST"])
def analyze_resume_stream_api():
    """上传简历并按阶段通过 SSE（text/event-stream）实时推送解析与匹配结果。"""
    # 前置处理：参数校验、文件解析、隐私脱敏与游客会话 Cookie 提前写入
    prepared, err = _prepare_analyze_request()
    if err is not None:
        return err

    user_id = session.get("user_id")
    guest_token = ensure_guest_token() if user_id is None else None
    service = build_analyzer_service()

    def generate():
        try:
            yield _format_sse_event(
                "stage",
                {
                    "step": 1,
                    "progress": 15,
                    "message": "文档解析与隐私脱敏完成，正在执行规则硬技能初筛...",
                },
            )
            for event_type, payload in service.analyze_resume_stream(
                resume_text=prepared["text_for_llm"],
                job_title=prepared["job_title"],
                jd_text=prepared["jd_text"],
                preset_required_skills=prepared["preset_skills"],
                strategy=prepared["prompt_strategy"],
            ):
                if event_type == "rule_match":
                    yield _format_sse_event(
                        "stage",
                        {
                            "step": 2,
                            "progress": 30,
                            "message": "硬技能匹配完成，正在执行 Stage 1 简历结构化抽取...",
                        },
                    )
                    yield _format_sse_event(
                        "rule_match",
                        {
                            "privacy_masked": prepared["privacy_mask_enabled"],
                            "mask_stats": prepared["mask_stats"],
                            "rule_match": payload["rule_match"],
                        },
                    )
                elif event_type == "parsed_resume":
                    yield _format_sse_event(
                        "stage",
                        {
                            "step": 3,
                            "progress": 65,
                            "message": "简历结构化抽取完成，正在执行 Stage 2 五维匹配评估...",
                        },
                    )
                    yield _format_sse_event(
                        "parsed_resume",
                        {"parsed_resume": payload["parsed_resume"]},
                    )
                elif event_type == "result":
                    record_obj = _persist_analysis_result(user_id, guest_token, prepared, payload)
                    yield _format_sse_event(
                        "stage",
                        {
                            "step": 4,
                            "progress": 100,
                            "message": "五维匹配评估完成并已归档至历史记录。",
                        },
                    )
                    yield _format_sse_event(
                        "done",
                        {
                            "ok": True,
                            "record": record_obj.to_dict(include_resume=True),
                            "rule_match": payload["rule_match"],
                            "metrics": payload["metrics"],
                        },
                    )
        except LLMServiceError as exc:
            db.session.rollback()
            yield _format_sse_event("error", {"ok": False, "error": str(exc)})
        except Exception:
            db.session.rollback()
            logger.exception("流式分析执行失败")
            yield _format_sse_event(
                "error",
                {"ok": False, "error": "流式分析过程中发生异常，请稍后重试。"},
            )

    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    }
    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers=headers,
    )


@api_bp.route("/records", methods=["GET"])
def list_records_api():
    """查询历史分析记录列表。"""
    q = request.args.get("q", "").strip()
    min_score = request.args.get("min_score", type=float)
    limit = max(1, min(request.args.get("limit", default=50, type=int), 200))

    query = visible_records()
    if q:
        query = query.filter(AnalysisRecord.job_title.contains(q))
    if min_score is not None:
        query = query.filter(AnalysisRecord.total_score >= min_score)

    records = query.order_by(AnalysisRecord.created_at.desc()).limit(limit).all()
    return jsonify({"ok": True, "total": len(records), "records": [r.to_dict() for r in records]})


@api_bp.route("/records/<int:record_id>", methods=["GET"])
def get_record_api(record_id: int):
    """获取单条历史分析记录详情。"""
    record = visible_records().filter_by(id=record_id).first()
    if record is None:
        return jsonify({"ok": False, "error": "记录不存在。"}), 404
    return jsonify({"ok": True, "record": record.to_dict(include_resume=True)})


def _is_truthy_flag(val) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1", "yes", "on")
    return False


@api_bp.route("/records/<int:record_id>/interview-prep", methods=["POST"])
def generate_interview_prep_api(record_id: int):
    """基于分析记录的简历项目与短板生成定向面试押题（支持缓存与强制刷新）。"""
    record = visible_records().filter_by(id=record_id).first()
    if record is None:
        return jsonify({"ok": False, "error": "记录不存在。"}), 404

    payload = request.get_json(silent=True) or {}
    force = (
        _is_truthy_flag(request.args.get("force"))
        or _is_truthy_flag(payload.get("force"))
        or _is_truthy_flag(request.form.get("force"))
    )

    cached_prep = record.interview_prep
    if not force and cached_prep is not None:
        return jsonify(
            {
                "ok": True,
                "cached": True,
                "record_id": record.id,
                "interview_prep": cached_prep,
            }
        )

    parsed_resume = record.resume.parsed_data if record.resume else {}
    service = build_analyzer_service()
    try:
        result = service.generate_interview_prep(
            parsed_resume=parsed_resume,
            job_title=record.job_title,
            jd_text=record.jd_text,
            weaknesses=record.weaknesses,
            missing_skills=record.missing_skills,
        )
    except LLMServiceError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502

    record.interview_prep_json = json.dumps(result["interview_prep"], ensure_ascii=False)
    db.session.commit()

    return jsonify(
        {
            "ok": True,
            "cached": False,
            "record_id": record.id,
            "interview_prep": result["interview_prep"],
            "metrics": result["metrics"],
        }
    )


def _get_visible_record_project(record_id: int, proj_idx: int):
    """校验记录访问权限与项目索引合法性。"""
    record = visible_records().filter_by(id=record_id).first()
    if record is None:
        return None, None, (jsonify({"ok": False, "error": "记录不存在。"}), 404)

    parsed = record.resume.parsed_data if record.resume else {}
    projects = parsed.get("projects", []) if isinstance(parsed, dict) else []
    if not isinstance(projects, list) or proj_idx < 0 or proj_idx >= len(projects):
        return None, None, (jsonify({"ok": False, "error": "指定的项目经历不存在。"}), 400)

    project = projects[proj_idx] if isinstance(projects[proj_idx], dict) else {}
    return record, project, None


@api_bp.route("/records/<int:record_id>/projects/<int:proj_idx>/star-questions", methods=["POST"])
def star_questions_api(record_id: int, proj_idx: int):
    """追问式 STAR 第一步：针对单段项目经历输出诊断与 2~3 个选填引导问题。"""
    record, project, err = _get_visible_record_project(record_id, proj_idx)
    if err is not None:
        return err

    service = build_analyzer_service()
    try:
        result = service.generate_star_questions(
            project=project,
            job_title=record.job_title,
            jd_text=record.jd_text,
        )
    except LLMServiceError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502

    return jsonify(
        {
            "ok": True,
            "record_id": record.id,
            "proj_idx": proj_idx,
            "star_questions": result["star_questions"],
            "metrics": result["metrics"],
        }
    )


@api_bp.route("/records/<int:record_id>/projects/<int:proj_idx>/star-rewrite", methods=["POST"])
def star_rewrite_api(record_id: int, proj_idx: int):
    """追问式 STAR 第二步：结合可选回答与润色档位生成 3 种改写版本及防穿帮提示。"""
    record, project, err = _get_visible_record_project(record_id, proj_idx)
    if err is not None:
        return err

    payload = request.get_json(silent=True) or {}
    raw_qa = payload.get("qa_pairs")
    qa_pairs = []
    if isinstance(raw_qa, list):
        for item in raw_qa:
            if not isinstance(item, dict):
                continue
            ans = str(item.get("answer", "")).strip()
            if ans:
                qa_pairs.append(
                    {
                        "question": str(item.get("question", "")).strip(),
                        "answer": ans,
                    }
                )

    polish_mode = str(payload.get("polish_mode") or "professional").strip().lower()
    if polish_mode not in ("factual", "professional"):
        polish_mode = "professional"

    service = build_analyzer_service()
    try:
        result = service.generate_star_rewrite(
            project=project,
            job_title=record.job_title,
            jd_text=record.jd_text,
            qa_pairs=qa_pairs,
            polish_mode=polish_mode,
        )
    except LLMServiceError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 502

    return jsonify(
        {
            "ok": True,
            "record_id": record.id,
            "proj_idx": proj_idx,
            "star_rewrite": result["star_rewrite"],
            "metrics": result["metrics"],
        }
    )


@api_bp.route("/records/<int:record_id>", methods=["DELETE"])
def delete_record_api(record_id: int):
    """删除单条历史分析记录。"""
    record = visible_records().filter_by(id=record_id).first()
    if record is None:
        return jsonify({"ok": False, "error": "记录不存在。"}), 404
    resume_id = record.resume_id
    db.session.delete(record)
    db.session.flush()
    db.session.execute(
        delete(Resume).where(
            Resume.id == resume_id,
            ~Resume.records.any(),
        )
    )
    db.session.commit()
    return jsonify({"ok": True, "deleted_id": record_id})


@api_bp.route("/records/compare", methods=["GET"])
def compare_records_api():
    """根据逗号分隔的 ids 返回多条分析记录，用于前端横向对比。"""
    ids_raw = request.args.get("ids", "").strip()
    if not ids_raw:
        return jsonify({"ok": False, "error": "请提供至少两条记录 ID，例如 ?ids=1,2"}), 400

    try:
        ids = list(dict.fromkeys(int(x.strip()) for x in ids_raw.split(",") if x.strip()))[:4]
    except ValueError:
        return jsonify({"ok": False, "error": "记录 ID 必须为整数。"}), 400

    if len(ids) < 2:
        return jsonify({"ok": False, "error": "请提供至少两条不同的记录 ID。"}), 400
    records = {record.id: record for record in visible_records().filter(AnalysisRecord.id.in_(ids))}
    if len(records) != len(ids):
        return jsonify({"ok": False, "error": "记录不存在。"}), 404
    return jsonify({"ok": True, "records": [records[record_id].to_dict() for record_id in ids]})


@api_bp.route("/records/<int:record_id>/export", methods=["GET"])
def export_record_markdown(record_id: int):
    """将单次分析结果导出为结构化 Markdown 报告文件。"""
    record = visible_records().filter_by(id=record_id).first()
    if record is None:
        return jsonify({"ok": False, "error": "记录不存在。"}), 404

    parsed = record.resume.parsed_data if record.resume else {}
    dims = record.dim_scores
    missing_skills = ", ".join(record.missing_skills)
    if not missing_skills:
        missing_skills = "未识别到岗位技能" if record.skill_overlap_rate is None else "暂无"
    lines = [
        f"# 智能简历分析报告 - {record.job_title}",
        "",
        f"- **简历文件**：{record.resume.filename if record.resume else '未知'}",
        f"- **分析时间**：{record.created_at.strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **综合匹配得分**：**{record.total_score} / 100**（规则硬技能重合率：{record.skill_overlap_label}）",
        f"- **使用模型与策略**：{record.model_name} / {record.prompt_strategy}（耗时 {record.latency_ms} ms）",
        "",
        "## 一、五维能力评估",
        f"- 专业技能匹配度：{dims.get('skill_match', '-')}",
        f"- 项目/实践契合度：{dims.get('project_relevance', '-')}",
        f"- 学历与专业匹配度：{dims.get('education_fit', '-')}",
        f"- 简历结构与量化表达：{dims.get('resume_expression', '-')}",
        f"- 岗位胜任与成长潜力：{dims.get('growth_potential', '-')}",
        "",
        "## 二、技能匹配详情",
        f"- **已命中技能**：{', '.join(record.matched_skills) or '无'}",
        f"- **缺失/建议补充技能**：{missing_skills}",
        "",
        "## 三、总体评价",
        record.evaluation_summary or "无",
        "",
        "## 四、核心优势与短板",
        "### 优势",
        *[f"- {s}" for s in record.strengths],
        "### 短板",
        *[f"- {w}" for w in record.weaknesses],
        "",
        "## 五、分优先级优化建议",
    ]
    for idx, sug in enumerate(record.suggestions, 1):
        lines.append(
            f"{idx}. **[{sug.get('priority', '中')}优先级 · {sug.get('category', '建议')}]** "
            f"{sug.get('issue', '')} → {sug.get('action', '')}"
        )

    lines.extend(
        [
            "",
            "## 六、提取的结构化简历信息",
            "```json",
            json.dumps(parsed, ensure_ascii=False, indent=2),
            "```",
        ]
    )

    md_content = "\n".join(lines)
    headers = {
        "Content-Disposition": f"attachment; filename=resume_report_{record.id}.md",
    }
    return Response(md_content, mimetype="text/markdown; charset=utf-8", headers=headers)


@api_bp.route("/jobs", methods=["GET"])
def list_jobs_api():
    """列出系统预置模板和当前所有者的个人模板。"""
    jobs = visible_job_templates().order_by(JobPosition.id.asc()).all()
    return jsonify({"ok": True, "jobs": [j.to_dict() for j in jobs]})


@api_bp.route("/jobs", methods=["POST"])
def create_job_api():
    """新增自定义岗位模板。"""
    payload = request.get_json(silent=True) or request.form
    title = (payload.get("title") or "").strip()
    category = (payload.get("category") or "技术研发").strip()
    jd_text = (payload.get("jd_text") or "").strip()
    skills_raw = payload.get("required_skills", [])

    if not title or len(jd_text) < 10:
        return jsonify({"ok": False, "error": "岗位名称不能为空，且岗位要求至少 10 字。"}), 400

    if isinstance(skills_raw, str):
        skills = [s.strip() for s in skills_raw.replace("，", ",").split(",") if s.strip()]
    elif isinstance(skills_raw, list):
        skills = [str(s).strip() for s in skills_raw if str(s).strip()]
    else:
        skills = []

    user_id = session.get("user_id")
    job = JobPosition(
        title=title, category=category, jd_text=jd_text, user_id=user_id,
        guest_token=ensure_guest_token() if user_id is None else None,
    )
    job.required_skills = skills
    db.session.add(job)
    db.session.commit()
    return jsonify({"ok": True, "job": job.to_dict()}), 201


@api_bp.route("/jobs/<int:job_id>", methods=["DELETE"])
def delete_job_api(job_id: int):
    """删除当前所有者的个人模板，保留历史报告中的 JD。"""
    job = visible_job_templates().filter_by(id=job_id).first() if job_id <= 2**63 - 1 else None
    if job is None:
        return jsonify({"ok": False, "error": "岗位模板不存在。"}), 404
    if job.is_preset:
        return jsonify({"ok": False, "error": "系统预置模板不能删除。"}), 403
    db.session.execute(update(AnalysisRecord).where(AnalysisRecord.job_id == job.id).values(job_id=None))
    db.session.delete(job)
    db.session.commit()
    return jsonify({"ok": True, "deleted_id": job_id})
