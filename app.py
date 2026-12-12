"""智能简历分析系统主启动入口。

运行方式：
    python app.py
启动后默认访问：
    http://127.0.0.1:5000
"""

import os

from app_pkg import create_app

app = create_app()

if __name__ == "__main__":
    debug = os.getenv("FLASK_DEBUG", "false").strip().lower() in ("1", "true", "yes", "on")
    app.run(host="0.0.0.0", port=5000, debug=debug)
