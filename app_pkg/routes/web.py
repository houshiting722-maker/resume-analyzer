"""前端页面路由蓝图（Jinja2 模板渲染）。"""

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from app_pkg.models import AnalysisRecord, JobPosition, User, db
from app_pkg.routes.api import build_analyzer_service
from app_pkg.routes.record_access import ensure_guest_token, visible_records
from app_pkg.services.document_parser import DocumentParseError, read_resume_input
from app_pkg.services.job_search import JobSearchError, build_boss_zhipin_url, search_jobs
from app_pkg.services.privacy_masker import mask_resume_privacy
from app_pkg.services.skill_matcher import extract_skills_from_text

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
    jobs = JobPosition.query.order_by(JobPosition.id.asc()).all()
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
    """预设岗位模板管理页面。"""
    jobs = JobPosition.query.order_by(JobPosition.id.asc()).all()
    return render_template("jobs.html", jobs=jobs)


def _extract_skills_from_record(record: AnalysisRecord) -> list[str]:
    """从已有分析记录的简历中提取标准化技能关键词（优先取结构化字段，缺省时回退脱敏正文）。"""
    parsed = record.resume.parsed_data if record and record.resume else {}
    labels = parsed.get("skills", []) if isinstance(parsed, dict) else []
    skill_text = "\n".join(item for item in labels if isinstance(item, str)) if isinstance(labels, list) else ""
    skills = extract_skills_from_text(skill_text)
    if not skills and record and record.resume and record.resume.masked_text:
        skills = extract_skills_from_text(record.resume.masked_text)
    return skills


@web_bp.route("/job-search", methods=["GET", "POST"])
def job_search_page():
    api_key = current_app.config["EXA_API_KEY"]
    record_id = request.args.get("record_id", type=int)
    record = None
    record_skills = []
    if record_id is not None:
        record = visible_records().filter_by(id=record_id).first()
        if record is None or record.resume is None:
            abort(404)
        record_skills = _extract_skills_from_record(record)

    role = request.form.get("role", "").strip()[:60]
    city = request.form.get("city", "").strip()[:32]
    if request.method == "GET" and record is not None and not role:
        candidate_role = (record.job_title or "").strip()
        if candidate_role and candidate_role not in {"自定义目标岗位", "未明确"}:
            role = candidate_role[:60]

    boss_url, boss_query = build_boss_zhipin_url(role=role, city=city, skills=record_skills)
    context = dict(
        record=record,
        record_skills=record_skills,
        search_enabled=bool(api_key),
        role=role,
        city=city,
        jobs=None,
        skills=[],
        boss_url=boss_url,
        boss_query=boss_query,
    )
    if request.method == "GET":
        return render_template("job_search.html", **context)
    if not api_key:
        flash("请在运行环境中配置 EXA_API_KEY 后重试。", "warning")
        return render_template("job_search.html", **context), 503

    try:
        _, sensitive = mask_resume_privacy(f"{role}\n{city}")
        if sensitive["total"]:
            raise DocumentParseError("岗位方向和城市只需填写搜索关键词，请移除个人联系方式或详细地址。")
        if record is None:
            resume_input = read_resume_input(
                request.files.get("resume_file"), request.form.get("resume_text", ""),
                current_app.config["ALLOWED_EXTENSIONS"], current_app.config["MAX_RESUME_CHARS"],
            )
            skills = extract_skills_from_text(resume_input.text)
        else:
            skills = record_skills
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
            db.session.add(user)
            db.session.commit()
            session["user_id"] = user.id
            flash(f"注册成功，欢迎 {username}！", "success")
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
