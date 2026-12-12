"""系统配置模块。

负责从环境变量（.env）加载 Flask、SQLite 数据库、上传限制与 DeepSeek API 配置。
"""

import os
from pathlib import Path
from secrets import token_hex
from dotenv import load_dotenv

# 项目根目录
BASE_DIR = Path(__file__).resolve().parent

# 加载项目根目录下的 .env 文件（若存在）
load_dotenv(BASE_DIR / ".env")


class Config:
    """应用默认配置类。"""

    SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
    if SECRET_KEY in {"", "dev-resume-analyzer-secret-key", "dev-secret-key-change-in-production"}:
        SECRET_KEY = token_hex(32)

    # 数据目录与上传目录（在 create_app() 运行时按需创建，避免模块导入副作用）
    INSTANCE_DIR = BASE_DIR / "instance"
    UPLOAD_FOLDER = BASE_DIR / "uploads"

    # SQLite 数据库配置（生成独立 .db 文件，便于实训材料打包提交）
    SQLALCHEMY_DATABASE_URI = os.getenv(
        "DATABASE_URL",
        f"sqlite:///{(INSTANCE_DIR / 'resume_analyzer.db').as_posix()}",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # 上传文件限制：默认最大 5MB，仅允许 PDF、DOCX 与 TXT（便于文本测试）
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_CONTENT_LENGTH", 5 * 1024 * 1024))
    ALLOWED_EXTENSIONS = {"pdf", "docx", "txt"}

    # DeepSeek 大语言模型配置（OpenAI 协议兼容）
    LLM_MODE = os.getenv("LLM_MODE", "auto").lower()  # auto | deepseek | mock
    DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip()
    DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip()
    DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()
    DEEPSEEK_TIMEOUT = int(os.getenv("DEEPSEEK_TIMEOUT", 60))
    DEEPSEEK_MAX_RETRIES = int(os.getenv("DEEPSEEK_MAX_RETRIES", 2))

    EXA_API_KEY = os.getenv("EXA_API_KEY", "").strip()

    # 简历文本最大截断长度（防止极端超长文档超 Token 限制）
    MAX_RESUME_CHARS = int(os.getenv("MAX_RESUME_CHARS", 12000))


class TestingConfig(Config):
    """自动化测试专用配置（使用内存 SQLite 与本地 Mock 模式）。"""

    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    LLM_MODE = "mock"
    EXA_API_KEY = ""
    WTF_CSRF_ENABLED = False
