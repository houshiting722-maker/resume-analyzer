"""Flask 应用工厂与初始化模块。

负责：
1. 创建并配置 Flask 实例。
2. 初始化 SQLAlchemy 数据库并自动建表。
3. 预置 5 个常见人工智能/计算机校招岗位模板与演示用户，开箱即用。
4. 注册页面路由蓝图（web）与 RESTful 接口蓝图（api）。
"""

from pathlib import Path
from flask import Flask, jsonify
from sqlalchemy import inspect, text
from werkzeug.exceptions import RequestEntityTooLarge

from config import Config
from app_pkg.models import JobPosition, User, db

# 预置典型校招/实习岗位模板，便于演示与评测实验
DEFAULT_JOB_POSITIONS = [
    {
        "title": "大模型应用开发实习生",
        "category": "大模型与AI应用",
        "required_skills": ["Python", "Prompt", "RAG", "LangChain", "Flask", "FAISS", "Git", "SQLite"],
        "jd_text": (
            "岗位职责：\n"
            "1. 负责基于大语言模型（DeepSeek/Qwen/OpenAI等）的智能问答、文档解析与信息抽取应用开发；\n"
            "2. 设计与优化 Prompt 提示词及结构化输出校验，提升抽取准确率与稳定性；\n"
            "3. 结合 RAG、向量检索与 Flask/FastAPI 后端服务完成业务集成与评测。\n"
            "任职要求：\n"
            "1. 人工智能、计算机等相关专业本科及以上学历，熟练掌握 Python 编程；\n"
            "2. 熟悉大语言模型 API 调用、Prompt 工程，了解 LangChain、RAG 及 FAISS/Chroma 向量数据库；\n"
            "3. 熟悉 Flask 或 FastAPI 框架、Git 协作及基本数据库操作，有完整 AI 应用项目经验者优先。"
        ),
    },
    {
        "title": "Python 后端开发工程师（校招）",
        "category": "后端研发",
        "required_skills": ["Python", "Flask", "FastAPI", "MySQL", "Redis", "Docker", "Linux", "Git", "RESTful"],
        "jd_text": (
            "岗位职责：\n"
            "1. 负责 Web 后端业务接口与数据处理服务的设计、开发与维护；\n"
            "2. 负责数据库表结构设计、SQL 优化及系统异常处理与日志监控；\n"
            "3. 编写单元测试，协助完成服务容器化部署与性能优化。\n"
            "任职要求：\n"
            "1. 计算机、软件工程或人工智能相关专业，扎实的 Python 与数据结构基础；\n"
            "2. 熟悉 Flask / Django / FastAPI 至少一种 Web 框架及 RESTful API 设计规范；\n"
            "3. 熟悉 MySQL/SQLite、Redis，了解 Linux 常用命令与 Docker 部署，熟练使用 Git。"
        ),
    },
    {
        "title": "人工智能算法实习生（CV/NLP）",
        "category": "算法研发",
        "required_skills": ["Python", "PyTorch", "机器学习", "深度学习", "OpenCV", "BERT", "YOLO", "Scikit-learn", "Linux"],
        "jd_text": (
            "岗位职责：\n"
            "1. 参与计算机视觉（目标检测/图像分类）或自然语言处理（文本分类/信息抽取）模型调研与训练；\n"
            "2. 负责数据清洗、标注规范制定、模型微调与指标评估（准确率、F1、mAP等）；\n"
            "3. 配合工程团队完成模型推理部署与延迟优化。\n"
            "任职要求：\n"
            "1. 人工智能、计算机相关专业，熟练使用 Python 与 PyTorch 深度学习框架；\n"
            "2. 掌握常见机器学习与深度学习算法（CNN、ResNet、YOLO、Transformer/BERT等）；\n"
            "3. 熟悉 OpenCV 或 HuggingFace 生态，具备良好实验分析与论文阅读能力。"
        ),
    },
    {
        "title": "数据分析与机器学习实习生",
        "category": "数据与算法",
        "required_skills": ["Python", "Pandas", "NumPy", "SQL", "Scikit-learn", "Matplotlib", "数据分析", "机器学习"],
        "jd_text": (
            "岗位职责：\n"
            "1. 负责业务数据采集、清洗、特征工程与探索性数据分析（EDA）；\n"
            "2. 使用回归、分类、聚类或时间序列算法构建预测与用户分群模型；\n"
            "3. 输出可视化分析报告，为业务优化提供数据支撑。\n"
            "任职要求：\n"
            "1. 熟练使用 Python（Pandas、NumPy、Scikit-learn、Matplotlib/Seaborn）与 SQL；\n"
            "2. 理解常见机器学习模型及 MAE、RMSE、AUC、F1 等评估指标；\n"
            "3. 具备良好的数据敏感度、逻辑表达与可视化展示能力。"
        ),
    },
    {
        "title": "AI 测试与质量保障工程师",
        "category": "测试与质量",
        "required_skills": ["Python", "Pytest", "Postman", "Linux", "SQL", "Git", "Docker"],
        "jd_text": (
            "岗位职责：\n"
            "1. 负责 AI 应用系统与 Web 服务的测试计划制定、功能与异常测试用例编写；\n"
            "2. 搭建 Pytest 自动化测试脚本，跟踪测试覆盖率并推动缺陷定位修复；\n"
            "3. 设计大模型输出稳定性、响应耗时与安全性评测方案。\n"
            "任职要求：\n"
            "1. 熟悉软件测试流程与黑盒/白盒测试方法，掌握 Python 与 Pytest/Postman 工具；\n"
            "2. 了解数据库 SQL 查询与 Linux 环境排查日志能力；\n"
            "3. 工作严谨细心，具备良好的沟通协调与缺陷分析能力。"
        ),
    },
]


def seed_default_data() -> None:
    """初始化预置岗位模板与默认演示账号（幂等执行）。"""
    preset_titles = {
        title for (title,) in db.session.query(JobPosition.title).filter_by(is_preset=True)
    }
    for item in DEFAULT_JOB_POSITIONS:
        if item["title"] in preset_titles:
            continue
        job = next(
            (
                candidate for candidate in JobPosition.query.filter_by(
                    title=item["title"], category=item["category"], jd_text=item["jd_text"],
                    is_preset=False, user_id=None, guest_token=None,
                ).order_by(JobPosition.id)
                if candidate.required_skills == item["required_skills"]
            ),
            None,
        )
        if job is None:
            job = JobPosition(
                title=item["title"],
                category=item["category"],
                jd_text=item["jd_text"],
            )
            job.required_skills = item["required_skills"]
            db.session.add(job)
        job.is_preset = True

    if User.query.filter_by(username="demo").first() is None:
        demo_user = User(username="demo", role="student")
        demo_user.set_password("123456")
        db.session.add(demo_user)

    db.session.commit()


def ensure_schema_compatibility() -> None:
    """兼容已有 SQLite 数据库：自动补齐新增列，避免旧库启动报错。"""
    inspector = inspect(db.engine)
    additions = {
        "analysis_records": {"interview_prep_json": "TEXT NOT NULL DEFAULT ''"},
        "job_positions": {
            "is_preset": "BOOLEAN NOT NULL DEFAULT FALSE",
            "user_id": "INTEGER REFERENCES users(id)",
            "guest_token": "VARCHAR(64)",
        },
    }
    tables = set(inspector.get_table_names())
    for table, definitions in additions.items():
        if table not in tables:
            continue
        columns = {col["name"] for col in inspector.get_columns(table)}
        for name, definition in definitions.items():
            if name not in columns:
                db.session.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}"))
    if "job_positions" in tables:
        for index in JobPosition.__table__.indexes:
            index.create(db.session.connection(), checkfirst=True)
    db.session.commit()


def create_app(config_class=Config) -> Flask:
    """Flask 应用工厂函数。"""
    app = Flask(
        __name__,
        template_folder="../templates",
        static_folder="../static",
    )
    app.config.from_object(config_class)

    # 非测试模式下按需创建运行期目录，避免导入 config 时产生磁盘副作用
    if not app.config.get("TESTING", False):
        for key in ("INSTANCE_DIR", "UPLOAD_FOLDER"):
            dir_path = app.config.get(key)
            if dir_path:
                Path(dir_path).mkdir(parents=True, exist_ok=True)

    # 初始化数据库
    db.init_app(app)
    with app.app_context():
        db.create_all()
        ensure_schema_compatibility()
        seed_default_data()

    # 注册蓝图
    from app_pkg.routes.web import web_bp
    from app_pkg.routes.api import api_bp

    app.register_blueprint(web_bp)
    app.register_blueprint(api_bp, url_prefix="/api")

    # 全局错误处理：上传文件超限时返回清晰 JSON 提示
    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(_err):
        max_mb = round(app.config.get("MAX_CONTENT_LENGTH", 5 * 1024 * 1024) / (1024 * 1024), 1)
        return jsonify({"ok": False, "error": f"上传文件超过大小限制（最大 {max_mb} MB）。"}), 413

    return app
