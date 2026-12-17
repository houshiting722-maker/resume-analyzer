"""数据库 ORM 模型定义模块。

包含 4 张核心数据表：
1. users            - 用户信息表（支持注册/登录与个人记录隔离）
2. job_positions    - 预设岗位 JD 模板表
3. resumes          - 简历文档与结构化解析结果表
4. analysis_records - 人岗匹配分析与历史记录表
"""

from datetime import datetime
import json
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()


class User(db.Model):
    """用户表。"""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(32), default="student", nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)

    resumes = db.relationship("Resume", backref="owner", lazy="dynamic")
    records = db.relationship("AnalysisRecord", backref="owner", lazy="dynamic")

    def set_password(self, raw_password: str) -> None:
        """使用加盐哈希存储密码，禁止明文入库。"""
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password: str) -> bool:
        """校验用户密码。"""
        return check_password_hash(self.password_hash, raw_password)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "username": self.username,
            "role": self.role,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S"),
        }


class JobPosition(db.Model):
    """系统预置与个人岗位模板。"""

    __tablename__ = "job_positions"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    title = db.Column(db.String(120), nullable=False, index=True)
    category = db.Column(db.String(64), default="技术研发", nullable=False)
    jd_text = db.Column(db.Text, nullable=False)
    required_skills_json = db.Column(db.Text, default="[]", nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False)
    is_preset = db.Column(db.Boolean, default=False, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    guest_token = db.Column(db.String(64), nullable=True, index=True)

    @property
    def required_skills(self) -> list:
        try:
            return json.loads(self.required_skills_json or "[]")
        except json.JSONDecodeError:
            return []

    @required_skills.setter
    def required_skills(self, value: list) -> None:
        self.required_skills_json = json.dumps(value or [], ensure_ascii=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "category": self.category,
            "jd_text": self.jd_text,
            "required_skills": self.required_skills,
            "is_preset": self.is_preset,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S"),
        }


class Resume(db.Model):
    """简历文件及解析结果表。"""

    __tablename__ = "resumes"

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    filename = db.Column(db.String(255), nullable=False)
    file_type = db.Column(db.String(16), nullable=False)  # pdf / docx / txt
    file_size = db.Column(db.Integer, default=0, nullable=False)
    raw_text = db.Column(db.Text, nullable=False)
    masked_text = db.Column(db.Text, nullable=False)
    privacy_masked = db.Column(db.Boolean, default=True, nullable=False)
    mask_stats_json = db.Column(db.Text, default="{}", nullable=False)
    parsed_json = db.Column(db.Text, default="{}", nullable=False)
    upload_time = db.Column(db.DateTime, default=datetime.now, nullable=False)

    records = db.relationship(
        "AnalysisRecord",
        backref="resume",
        lazy="dynamic",
        cascade="all, delete-orphan",
    )

    @property
    def parsed_data(self) -> dict:
        try:
            return json.loads(self.parsed_json or "{}")
        except json.JSONDecodeError:
            return {}

    @property
    def mask_stats(self) -> dict:
        try:
            return json.loads(self.mask_stats_json or "{}")
        except json.JSONDecodeError:
            return {}

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "filename": self.filename,
            "file_type": self.file_type,
            "file_size": self.file_size,
            "privacy_masked": self.privacy_masked,
            "mask_stats": self.mask_stats,
            "parsed_data": self.parsed_data,
            "upload_time": self.upload_time.strftime("%Y-%m-%d %H:%M:%S"),
        }


class AnalysisRecord(db.Model):
    """简历人岗匹配分析历史记录表。"""

    __tablename__ = "analysis_records"
    UNAVAILABLE_SKILL_RATE = -1.0  # 兼容原有 SQLite 表的 NOT NULL 约束

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True, index=True)
    resume_id = db.Column(db.Integer, db.ForeignKey("resumes.id"), nullable=False, index=True)
    job_id = db.Column(db.Integer, db.ForeignKey("job_positions.id"), nullable=True)

    job_title = db.Column(db.String(120), nullable=False, index=True)
    jd_text = db.Column(db.Text, nullable=False)

    # 核心评分与匹配结果
    total_score = db.Column(db.Float, default=0.0, nullable=False, index=True)
    rule_skill_rate = db.Column(db.Float, default=0.0, nullable=False)  # 规则硬技能重合率(0-100)
    dim_scores_json = db.Column(db.Text, default="{}", nullable=False)  # 五维分数 JSON
    matched_skills_json = db.Column(db.Text, default="[]", nullable=False)
    missing_skills_json = db.Column(db.Text, default="[]", nullable=False)
    strengths_json = db.Column(db.Text, default="[]", nullable=False)
    weaknesses_json = db.Column(db.Text, default="[]", nullable=False)
    suggestions_json = db.Column(db.Text, default="[]", nullable=False)
    evaluation_summary = db.Column(db.Text, default="", nullable=False)
    interview_prep_json = db.Column(db.Text, default="", nullable=False)

    # 模型推理与性能监控字段（用于系统性能评估）
    prompt_strategy = db.Column(db.String(32), default="optimized", nullable=False)
    model_name = db.Column(db.String(64), default="deepseek-chat", nullable=False)
    llm_mode_used = db.Column(db.String(16), default="deepseek", nullable=False)
    latency_ms = db.Column(db.Integer, default=0, nullable=False)
    prompt_tokens = db.Column(db.Integer, default=0, nullable=False)
    completion_tokens = db.Column(db.Integer, default=0, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.now, nullable=False, index=True)

    guest_owner = db.relationship("GuestRecordOwner", uselist=False, cascade="all, delete-orphan")

    @property
    def skill_overlap_rate(self):
        if self.rule_skill_rate == self.UNAVAILABLE_SKILL_RATE:
            return None
        return round(self.rule_skill_rate, 1)

    @property
    def skill_overlap_label(self) -> str:
        rate = self.skill_overlap_rate
        return "未识别到岗位技能" if rate is None else f"{rate}%"

    def _loads(self, raw: str, default):
        try:
            return json.loads(raw) if raw else default
        except json.JSONDecodeError:
            return default

    @property
    def dim_scores(self) -> dict:
        return self._loads(self.dim_scores_json, {})

    @property
    def matched_skills(self) -> list:
        return self._loads(self.matched_skills_json, [])

    @property
    def missing_skills(self) -> list:
        return self._loads(self.missing_skills_json, [])

    @property
    def strengths(self) -> list:
        return self._loads(self.strengths_json, [])

    @property
    def weaknesses(self) -> list:
        return self._loads(self.weaknesses_json, [])

    @property
    def suggestions(self) -> list:
        return self._loads(self.suggestions_json, [])

    @property
    def interview_prep(self):
        raw = (self.interview_prep_json or "").strip()
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def to_dict(self, include_resume: bool = True) -> dict:
        data = {
            "id": self.id,
            "user_id": self.user_id,
            "resume_id": self.resume_id,
            "job_id": self.job_id,
            "job_title": self.job_title,
            "jd_text": self.jd_text,
            "total_score": round(self.total_score, 1),
            "rule_skill_rate": self.skill_overlap_rate,
            "dim_scores": self.dim_scores,
            "matched_skills": self.matched_skills,
            "missing_skills": self.missing_skills,
            "strengths": self.strengths,
            "weaknesses": self.weaknesses,
            "suggestions": self.suggestions,
            "evaluation_summary": self.evaluation_summary,
            "interview_prep": self.interview_prep,
            "prompt_strategy": self.prompt_strategy,
            "model_name": self.model_name,
            "llm_mode_used": self.llm_mode_used,
            "latency_ms": self.latency_ms,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "created_at": self.created_at.strftime("%Y-%m-%d %H:%M:%S"),
        }
        if include_resume and self.resume is not None:
            data["resume"] = self.resume.to_dict()
        return data


class GuestRecordOwner(db.Model):
    """记录游客会话归属，可在已有数据库中独立建表。"""

    __tablename__ = "guest_record_owners"

    record_id = db.Column(db.Integer, db.ForeignKey("analysis_records.id"), primary_key=True)
    session_token = db.Column(db.String(64), nullable=False, index=True)
