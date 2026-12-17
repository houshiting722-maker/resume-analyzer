"""前端页面路由蓝图（Jinja2 模板渲染）。"""

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for
from sqlalchemy.exc import SQLAlchemyError

from app_pkg.models import AnalysisRecord, JobPosition, User, db
from app_pkg.routes.api import build_analyzer_service
from app_pkg.routes.job_access import visible_job_templates
from app_pkg.routes.record_access import ensure_guest_token, transfer_guest_records, visible_records
from app_pkg.services.document_parser import DocumentParseError, read_resume_input
from app_pkg.services.job_search import MAX_SEARCH_SKILLS, JobSearchError, build_boss_zhipin_url, search_jobs
from app_pkg.services.job_search_skills import extract_search_skills, is_search_keyword, split_search_keywords
from app_pkg.services.privacy_masker import mask_resume_privacy

web_bp = Blueprint("web", __name__)


def get_current_user():
    """获取当前已登录用户（未登录时返回 None，支持游客直接体验）。"""
    uid = session.get("user_id")
    if not uid:
        return None
    return db.session.get(User, uid)


@web_bp.app_context_processor
def inject_global_context():
    """向所有模板注入当前用户及模型运行模式状态。"""
    service = build_analyzer_service()
    try:
        effective_mode = service.resolve_effective_mode()
    except Exception:
        effective_mode = "unconfigured"
    return {
        "current_user": get_current_user(),
        "effective_llm_mode": effective_mode,
        "configured_model": service.model,
    }


@web_bp.route("/")
def index():
    """首页：简历上传与人岗匹配分析工作台。"""
    if session.get("user_id") is None:
        ensure_guest_token()
    jobs = visible_job_templates().order_by(JobPosition.id.asc()).all()
    recent_records = visible_records().order_by(AnalysisRecord.created_at.desc()).limit(5).all()
    return render_template("index.html", jobs=jobs, recent_records=recent_records)


@web_bp.route("/history")
def history():
    """历史分析记录查询、筛选与对比页面。"""
    keyword = request.args.get("q", "").strip()
    min_score_raw = request.args.get("min_score", "").strip()

    query = visible_records()

    if keyword:
        query = query.filter(AnalysisRecord.job_title.contains(keyword))

    if min_score_raw:
        try:
            min_score = float(min_score_raw)
            query = query.filter(AnalysisRecord.total_score >= min_score)
        except ValueError:
            pass

    records = query.order_by(AnalysisRecord.created_at.desc()).limit(100).all()
    return render_template(
        "history.html",
        records=records,
        keyword=keyword,
        min_score=min_score_raw,
    )


@web_bp.route("/records/<int:record_id>")
def record_detail(record_id: int):
    """单次分析结果完整报告页面。"""
    record = visible_records().filter_by(id=record_id).first()
    if record is None:
        flash("未找到对应的分析记录。", "warning")
        return redirect(url_for("web.history"))
    return render_template("detail.html", record=record)


@web_bp.route("/jobs")
def jobs_page():
    """系统预置与个人岗位模板库。"""
    jobs = visible_job_templates().order_by(JobPosition.id.asc()).all()
    return render_template("jobs.html", jobs=jobs)


@web_bp.route("/job-search", methods=["GET", "POST"])
def job_search_page():
    api_key = current_app.config["EXA_API_KEY"]
    record_id = request.args.get("record_id", type=int)
    record = None
    if record_id is not None:
        record = visible_records().filter_by(id=record_id).first()
        if record is None or record.resume is None:
            abort(404)

    role = request.form.get("role", "").strip()[:60]
    city = request.form.get("city", "").strip()[:32]
    searching = request.form.get("step") == "search"
    keywords = request.form.get("keywords", "")[:400] if searching else ""
    if request.method == "GET" and record is not None:
        parsed = record.resume.parsed_data
        suggested = extract_search_skills(record.resume.masked_text or "", parsed if isinstance(parsed, dict) else None)
        keywords = "、".join(suggested[:MAX_SEARCH_SKILLS])
    if request.method == "GET" and record is not None and not role:
        candidate_role = (record.job_title or "").strip()
        if candidate_role and candidate_role not in {"自定义目标岗位", "未明确"}:
            role = candidate_role[:60]

    boss_url, boss_query = build_boss_zhipin_url()
    context = dict(
        record=record,
        keywords=keywords,
        keyword_limit=MAX_SEARCH_SKILLS,
        keywords_ready=record is not None or searching,
        search_enabled=bool(api_key),
        role=role,
        city=city,
        jobs=None,
        skills=[],
        boss_url=boss_url,
        boss_query=boss_query,
    )
    if request.method == "GET":
        context["boss_url"], context["boss_query"] = build_boss_zhipin_url(role, city, split_search_keywords(keywords))
        return render_template("job_search.html", **context)

    try:
        _, sensitive = mask_resume_privacy(f"{role}\n{city}\n{keywords}")
        if sensitive["total"]:
            raise DocumentParseError("请从岗位方向、城市和关键词中移除个人联系方式或详细地址。")
        if not searching and record is None:
            resume_input = read_resume_input(
                request.files.get("resume_file"), request.form.get("resume_text", ""),
                current_app.config["ALLOWED_EXTENSIONS"], current_app.config["MAX_RESUME_CHARS"],
            )
            masked_text, _ = mask_resume_privacy(resume_input.text)
            skills = extract_search_skills(masked_text)[:MAX_SEARCH_SKILLS]
            context.update(keywords_ready=True, keywords="、".join(skills))
            context["boss_url"], context["boss_query"] = build_boss_zhipin_url(role, city, skills)
            return render_template("job_search.html", **context)
        if not searching:
            raise DocumentParseError("请先确认搜索关键词。")
        if not api_key:
            flash("请在运行环境中配置 EXA_API_KEY 后重试。", "warning")
            return render_template("job_search.html", **context), 503
        skills = split_search_keywords(keywords)
        if len(skills) > MAX_SEARCH_SKILLS or not all(is_search_keyword(skill) for skill in skills):
            raise DocumentParseError(f"请输入最多 {MAX_SEARCH_SKILLS} 个简短技能词（每个最多 40 字），用逗号或顿号分隔。")
        if not skills and not role:
            raise DocumentParseError("简历中未识别到技能关键词，请填写岗位方向后搜索。")
        context["skills"] = skills
        context["boss_url"], context["boss_query"] = build_boss_zhipin_url(role=role, city=city, skills=skills)
        context["jobs"] = search_jobs(api_key, skills, role, city)
    except DocumentParseError as exc:
        flash(str(exc), "warning")
        return render_template("job_search.html", **context), 400
    except JobSearchError as exc:
        flash(str(exc), "danger")
        return render_template("job_search.html", **context), 502
    return render_template("job_search.html", **context)


@web_bp.route("/auth", methods=["GET", "POST"])
def auth_page():
    """轻量用户登录与注册页面（内置测试账号 demo / 123456）。"""
    if request.method == "POST":
        action = request.form.get("action", "login")
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()

        if len(username) < 2 or len(password) < 4:
            flash("用户名至少 2 位，密码至少 4 位。", "danger")
            return render_template("auth.html")

        if action == "register":
            if User.query.filter_by(username=username).first():
                flash("该用户名已被注册，请更换用户名。", "warning")
                return render_template("auth.html")
            user = User(username=username, role="student")
            user.set_password(password)
            guest_token = session.get("guest_record_token") if session.get("user_id") is None else None
            try:
                db.session.add(user)
                db.session.flush()
                transferred = transfer_guest_records(guest_token, user.id) if guest_token else 0
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                current_app.logger.exception("注册或迁移游客分析记录失败")
                flash("注册暂未完成，请稍后重试。", "danger")
                return render_template("auth.html"), 500
            session["user_id"] = user.id
            flash(f"注册成功，欢迎 {username}！", "success")
            if transferred:
                flash(f"已将当前游客会话的 {transferred} 条分析记录转入账号。", "success")
            return redirect(url_for("web.index"))

        # 登录逻辑
        user = User.query.filter_by(username=username).first()
        if user and user.check_password(password):
            session["user_id"] = user.id
            flash(f"登录成功，欢迎回来 {username}！", "success")
            return redirect(url_for("web.index"))
        flash("用户名或密码错误。", "danger")

    return render_template("auth.html")


@web_bp.route("/logout")
def logout():
    """退出登录。"""
    session.pop("user_id", None)
    flash("已退出登录。", "info")
    return redirect(url_for("web.index"))
