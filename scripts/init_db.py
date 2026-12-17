"""独立数据库初始化脚本。

用途：
    python scripts/init_db.py
初始化 instance/resume_analyzer.db，创建 4 张表并写入预置岗位模板与演示账号。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app_pkg import create_app  # noqa: E402
from app_pkg.models import JobPosition, User  # noqa: E402


def main():
    app = create_app()
    with app.app_context():
        print(f"数据库初始化完成：{app.config['SQLALCHEMY_DATABASE_URI']}")
        print(f"预置岗位模板数量：{JobPosition.query.filter_by(is_preset=True).count()}")
        print(f"系统用户数量：{User.query.count()}（默认演示账号：demo / 123456）")


if __name__ == "__main__":
    main()
