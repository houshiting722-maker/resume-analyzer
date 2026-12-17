# Resume Analyzer · 基于大语言模型的智能简历分析系统

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.x-000000?logo=flask&logoColor=white)
![DeepSeek](https://img.shields.io/badge/LLM-DeepSeek%20API-4D6BFE)
![Pydantic](https://img.shields.io/badge/Pydantic-v2-E92063?logo=pydantic&logoColor=white)
![Pytest](https://img.shields.io/badge/Pytest-36%20passed%20%7C%2088%25%20coverage-0A9EDC?logo=pytest&logoColor=white)

> 面向求职者的端到端 AI 简历诊断、改写、面试押题与找岗闭环系统。基于 **Python 3.12 + Flask + SQLite + DeepSeek API + Pydantic v2 + Bootstrap 5 + ECharts 5** 构建，打通「多格式简历解析 → PII 隐私脱敏 → 规则硬技能预匹配 → SSE 流式两阶段推理 → 追问式 STAR 交互改写 → 短板定向面试押题 → 联网找岗 / BOSS 直聘直达」完整业务链路，并内置全链路离线 Mock 模式与自动化评测体系。

---

## 1. 核心功能与工程亮点

### 1.1 核心业务功能
- **多格式高保真解析**：支持 PDF（`pdfplumber` / `pypdf` 兜底）、Word（`.docx` 按底层 XML DOM 原始顺序交替提取段落与表格，并自动对合并单元格去重）及 TXT（兼容 UTF-8 / GB18030 / GBK）。
- **PII 隐私前置脱敏**：调用外部大模型前自动遮蔽手机号、电子邮箱、身份证号及详细住址（支持在连续空格或制表符处精准终止，避免误吞同一行后续字段）。
- **SSE 分阶段流式分析（“先出先看”）**：提供 `POST /api/analyze/stream`，通过 Server-Sent Events 依次推送 `stage` → `rule_match` → `parsed_resume` → `done` 事件；前端基于 `fetch` + `ReadableStream` 实时展示进度条、脱敏统计、硬技能初筛与结构化简历预览，显著降低等待大模型两阶段推理的感知延迟（同时完整保留原同步接口 `POST /api/analyze` 向后兼容）。
- **两阶段结构化推理与五维诊断**：
  - **Stage 1（`temperature=0.1`）**：精准抽取基础画像、教育背景、专业技能、项目经历与获奖信息；
  - **Stage 2（`temperature=0.3`）**：融合规则引擎硬技能重合率与目标岗位 JD，输出五维能力雷达图（ECharts 5 SVG 矢量渲染）、优势短板与分优先级 STAR 优化建议。
- **追问式 STAR 交互改写（零门槛 + 防穿帮）**：在分析详情页的每段项目经历旁提供「AI 深挖改写」两步式引导弹窗：
  - **Step 1**：AI 导师诊断短板并生成 2~3 个接地气的选填引导问题，支持一键「没有具体数据，直接专业润色」零门槛跳过；
  - **Step 2**：支持**专业包装档（推荐）**（术语升维 + 工程复杂度具象化 + 痛点解决导向，严禁编造虚假数字）与**严谨写实档**切换，输出 3 套可一键复制的改写版本（精简一页版 / 技术深挖版 / 业务结果版）、融入的 JD 关键词及 **1~3 条面试防穿帮提示**。
- **基于简历短板的定向面试押题**：在详情页结合 `projects`、`missing_skills`、`weaknesses` 与 `jd_text` 生成 5~6 道涵盖「项目深挖 / 短板防御 / 岗位场景」三类题型的定向押题，严禁泛化八股文；结果自动缓存至数据库避免重复消耗 Token，支持 `force=true` 强制刷新与前端自测折叠展开。
- **联网找岗 + BOSS 直聘合规直达**：支持配置 `EXA_API_KEY` 检索公开招聘详情页并执行 URL 溯源与 JD 原文核验（仅发脱敏技能词，绝不外发简历原文）；同时内置「带关键词去 BOSS 直聘看实时岗位」合规外链按钮（自动映射城市编码与核心技能词，无需爬虫、无 Key 也可直接使用），形成“找岗 → 复制 JD → 匹配诊断 → 改写 → 押题”完整闭环。

### 1.2 大模型链路与工程质量优化
- **DeepSeek 前缀缓存友好**：Stage 1/2、定向面试押题与 STAR 改写的静态 JSON Schema 示例均前置在 `System Prompt` 中，`User Prompt` 仅携带动态业务数据，提升上下文缓存命中率、降本提速。
- **规范多轮纠错重试与连接池复用**：JSON 校验失败重试时按标准 `assistant`（上一轮原始输出）+ `user`（精简修复指令）轮次拼接，杜绝连续 `user` 消息与重复 Token 浪费；复用 OpenAI SDK 客户端连接池并补充 `logging` 完整异常栈日志。
- **消除总分算术幻觉**：`MatchEvaluationSchema` 内置 Pydantic `@model_validator(mode="after")`，按 `技能 30% + 项目 30% + 学历 15% + 表达 15% + 潜力 10%` 强制重算 `total_score`；放宽数值字段自动兼容字符串数字（如 `"85.0"`）以减少无效重试，并严格约束枚举字段（`Literal`）。
- **数据库平滑兼容与事务保护**：启动时自动检测旧 SQLite 库缺失列并执行 `ALTER TABLE` 补齐；`/api/analyze` 与 `/api/analyze/stream` 写入失败自动 `db.session.rollback()`；按登录账号与游客会话 Cookie 实现记录级数据隔离。

---

## 2. 系统架构与数据流

```mermaid
flowchart TD
    A["简历输入 (PDF / Word / TXT) + 目标岗位 JD"] --> B["多格式高保真解析 (DOM 保序 + 合并单元格去重)"]
    B --> C["PII 隐私前置脱敏 (手机 / 邮箱 / 身份证 / 住址)"]
    C --> D["规则硬技能匹配 (标准化词典 + jieba 分词)"]

    D -->|"SSE: rule_match"| E["SSE 两阶段流式推理 (DeepSeek API / 离线 Mock)"]

    subgraph LLM["两阶段结构化推理引擎"]
        direction TB
        E1["Stage 1: 简历结构化抽取 (temperature=0.1, 前缀缓存)"]
        E2["Stage 2: 五维匹配评估 (temperature=0.3 + Pydantic @model_validator 确定性重算总分)"]
        E1 -->|"SSE: parsed_resume"| E2
    end

    E --> E1
    E2 -->|"SSE: done"| F[("SQLite 持久化存储 (按账号 / 游客 Cookie 隔离)")]

    F --> G1["追问式 STAR 交互改写 (选填追问 + 3 版本 + 防穿帮提示)"]
    F --> G2["定向面试押题 (项目深挖 / 短板防御 / 岗位场景 + 缓存)"]
    F --> G3["找岗闭环 (Exa 公开 JD 核验 + BOSS 直聘合规直达)"]
```

---

## 3. 项目目录结构

```text
resume-analyzer/
├── app.py                        # Flask 启动入口（从 FLASK_DEBUG 环境变量读取调试开关）
├── config.py                     # 环境变量与配置类（零导入副作用，运行期按需建目录）
├── requirements.txt              # Python 依赖清单
├── .env.example                  # DeepSeek / Exa / Flask 环境变量配置模板
├── app_pkg/
│   ├── __init__.py               # 应用工厂、SQLite 建表、旧库列兼容迁移与预置岗位初始化
│   ├── models.py                 # 5张核心表：User / JobPosition / Resume / AnalysisRecord / GuestRecordOwner
│   ├── schemas.py                # Pydantic v2 校验模型（简历抽取、加权重算评价、面试押题、STAR 追问与改写）
│   ├── services/
│   │   ├── document_parser.py    # PDF / Word（DOM 保序+合并单元格去重） / TXT 解析与清洗
│   │   ├── privacy_masker.py     # 手机/邮箱/身份证/住址（防吞字）PII 正则脱敏
│   │   ├── skill_matcher.py      # 标准化技能词典 + jieba 分词硬技能重合率计算
│   │   ├── prompts.py            # 前缀缓存优化 Prompt（抽取/匹配/面试押题/STAR 追问与改写）
│   │   ├── llm_service.py        # DeepSeek 客户端复用、SSE 流式推理、纠错重试与全链路离线 Mock
│   │   └── job_search.py         # Exa 公开岗位检索核验 + BOSS 直聘合规城市/关键词外链构造
│   └── routes/
│       ├── record_access.py      # 登录账号与游客会话 Cookie 记录访问隔离
│       ├── web.py                # 页面路由（工作台、历史记录、详情页、岗位模板库、联网找岗、认证）
│       └── api.py                # RESTful & SSE API（同步/流式分析、面试押题、STAR 改写、导出、对比）
├── templates/                    # Bootstrap 5 + ECharts 5 页面模板（含 STAR 两步式 Modal）
├── static/                       # 现代 SaaS 样式与前端交互脚本（SSE 流读取、押题、STAR、找岗）
├── sample_data/                  # 示例简历（.docx / .txt）、评测样本集与真实评测 CSV
├── scripts/
│   ├── init_db.py                # 数据库初始化脚本
│   ├── generate_demo_docx.py     # 生成示例 Word 简历
│   └── evaluate_prompts.py       # Prompt 对比评测脚本（含单条容错与 Stage 2 等级命中率统计）
└── tests/                        # Pytest 自动化单元与集成测试套件（36 项用例，88% 覆盖率）
```

---

## 4. 核心 API 接口一览

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/api/health` | 系统健康检查、当前模型生效模式（`deepseek`/`mock`）与统计 |
| `POST` | `/api/analyze` | 同步接口：上传简历并执行两阶段分析（向后兼容） |
| `POST` | `/api/analyze/stream` | **SSE 流式接口**：依次推送 `stage` / `rule_match` / `parsed_resume` / `done` / `error` |
| `GET` | `/api/records` | 查询当前可见历史记录（支持 `q` 与 `min_score` 筛选） |
| `GET` / `DELETE` | `/api/records/<id>` | 获取单条分析记录完整详情 / 删除记录（孤立简历自动清理） |
| `GET` | `/api/records/compare?ids=1,2` | 多条历史分析记录横向对比 |
| `GET` | `/api/records/<id>/export` | 导出结构化 Markdown 诊断报告 |
| `POST` | `/api/records/<id>/interview-prep` | 生成/读取缓存的定向面试押题（支持 `force=true` 强制刷新） |
| `POST` | `/api/records/<id>/projects/<idx>/star-questions` | 追问式 STAR 第一步：诊断项目并生成 2~3 个选填引导问题 |
| `POST` | `/api/records/<id>/projects/<idx>/star-rewrite` | 追问式 STAR 第二步：结合可选回答与档位生成 3 版本文案与防穿帮提示 |
| `GET` / `POST` / `DELETE` | `/api/jobs` / `/api/jobs/<id>` | 预设岗位 JD 模板的查询、新增与删除 |

---

## 5. 快速启动指南

### 5.1 克隆项目并安装依赖

```bash
git clone https://github.com/houshiting722-maker/resume-analyzer.git
cd resume-analyzer
pip install -r requirements.txt
```

### 5.2 配置环境变量

复制 `.env.example` 为 `.env` 并按需填写：

```env
SECRET_KEY=请替换为固定随机密钥
FLASK_DEBUG=false

# auto（有 Key 走 DeepSeek，无 Key 自动降级 Mock）| deepseek | mock
LLM_MODE=auto
DEEPSEEK_API_KEY=sk-你的真实Key
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
DEEPSEEK_TIMEOUT=60
DEEPSEEK_MAX_RETRIES=2

# 可选：用于 Exa 公开招聘页联网检索（不填仍可使用 BOSS 直聘直达与全部简历分析功能）
EXA_API_KEY=
```

> **离线演示**：提前安装 Python 依赖，在 `.env` 设置 `LLM_MODE=mock` 并启动服务。Bootstrap 5.3.3 和 ECharts 5.5.0 随项目存放在 `static/vendor/`。打开本地页面后，可断网演示 SSE 流式分析、五维雷达图、面试题生成、STAR 改写和历史记录，模型 Token 消耗为零。Exa 找岗和招聘网站跳转需要联网。

### 5.3 启动运行

```bash
# （可选）生成示例 Word 简历用于快速上传体验
python scripts/generate_demo_docx.py

# 启动 Web 服务（默认监听 0.0.0.0:5000）
python app.py
```

浏览器访问 `http://127.0.0.1:5000` 即可使用（内置演示账号：`demo` / `123456`，也支持游客免登录体验）。

- **访问隔离说明**：游客仅可查看当前浏览器会话 Cookie 创建的记录；登录账号仅可查看本账号记录。如需服务重启后保留游客会话，请在 `.env` 中配置固定的 `SECRET_KEY`。
- **联网找岗说明**：配置 `EXA_API_KEY` 后可从公开招聘详情页检索并校验 JD 原文；无论是否配置 `EXA_API_KEY`，均可使用「带关键词去 BOSS 直聘看实时岗位」合规外链直达实时招聘页。

---

## 6. 自动化测试与 Prompt 评测

### 6.1 运行测试与评测脚本

```bash
# 运行全部 36 项单元测试与 Flask API/SSE 集成测试，并输出覆盖率报告（88% 语句覆盖率）
pytest -v --cov=app_pkg --cov-report=term-missing

# 运行 Prompt 对比评测实验（baseline vs optimized），统计字段准确率、技能精确率/召回率、Stage 2 等级命中率与 JSON 首次合法率
python scripts/evaluate_prompts.py --mode mock

# 配置真实 DeepSeek API Key 后运行真实模型对比实验（默认导出 sample_data/eval_results_deepseek.csv）
python scripts/evaluate_prompts.py --mode deepseek
```

评测脚本内置单条样本 `LLMServiceError` 异常隔离机制，单样本失败不会中断整轮评测，结果将连同 `status`、`predicted_level`、`level_match` 与 `error` 一并导出至 CSV。

### 6.2 真实 DeepSeek 消融评测对比（`eval_results_deepseek.csv`）

在真实 DeepSeek API（`deepseek-chat`）下，基于 5 份覆盖高/中/低匹配度的标注简历样本开展 `Baseline` 与 `Optimized` 策略消融对比实验，实测结果如下：

| 评测指标 | Baseline 策略 | Optimized 策略 | 变化对比 |
| :--- | :---: | :---: | :---: |
| 样本执行成功率 | 100.0% (5/5) | 100.0% (5/5) | 持平 |
| 标注字段准确率 | 100.0% | 100.0% | 持平 |
| 技能提取精确率 | 66.5% | 96.0% | **+29.5%** |
| 技能提取召回率 | 51.7% | 78.2% | **+26.5%** |
| Stage 2 等级命中率 | 100.0% (5/5) | 100.0% (5/5) | 持平 |
| JSON 首次合法率 | 100.0% | 100.0% | 持平 |
| 平均响应耗时 | 8,135.8 ms | 7,448.2 ms | **-687.6 ms (-8.5%)** |
| 5 样本总 Token 消耗 | 8,663 | 14,846 | +6,183 |

> **核心结论**：在保持 100% 首次 JSON 合法率与 100% 等级命中率的前提下，`Optimized` 策略将技能提取精确率由 66.5% 提升至 **96.0%（+29.5%）**、召回率由 51.7% 提升至 **78.2%（+26.5%）**。尽管注入了更完整的约束与 Schema 示例导致总 Token 增加，但得益于静态 Schema 前置至 `System Prompt` 命中 DeepSeek 上下文前缀缓存，单样本平均响应耗时反而从 8,135.8 ms 下降至 **7,448.2 ms（-8.5%）**。

---

## 7. 合规与工程伦理说明

- **模型声明**：本系统通过 OpenAI 兼容协议调用第三方 **DeepSeek API** 完成语义解析、评价、押题与改写，不宣称为自主预训练模型。
- **隐私最小化**：向大模型发送文本前默认开启 PII 正则脱敏；联网找岗与 BOSS 直聘直达链接仅携带岗位方向、城市及标准化技能词，绝不外发简历原文或个人联系方式。
- **防幻觉与数据治理**：STAR 改写严禁编造虚假量化数据并附面试防穿帮提示；数据库仅持久化结构化结果与元数据，删除某份简历的最后一条分析记录时自动清理关联简历记录。
