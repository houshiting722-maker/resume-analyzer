"""两阶段 Prompt 提示词工程模板模块。

设计思路：
1. Stage 1（简历信息抽取）：从非结构化简历文本中精准提取教育、技能、项目等 JSON 字段，严禁编造。
2. Stage 2（人岗匹配分析）：结合目标岗位 JD 与规则引擎预提取的硬技能匹配结果，从 5 个维度量化打分并给出 STAR 改写建议。
3. 同时保留 `baseline`（简单 Zero-shot）与 `optimized`（角色设定 + Few-shot + Schema 约束 + 规则先验）两套策略，
   方便在实训报告中进行 Prompt 消融对比实验。
"""

import json
from typing import Dict, List

EXTRACT_SCHEMA_EXAMPLE = """{
  "basic_info": {
    "name": "张同学",
    "target_role": "人工智能算法实习生",
    "location": "广州",
    "years_of_experience": "应届生（1段实习）"
  },
  "education": [
    {
      "school": "广东理工学院",
      "major": "人工智能",
      "degree": "本科",
      "period": "2024.09 - 2028.06",
      "highlights": "GPA 3.7/4.0，主修数据结构、机器学习、深度学习"
    }
  ],
  "skills": ["Python", "PyTorch", "Flask", "MySQL", "Git"],
  "projects": [
    {
      "name": "基于大语言模型的智能简历分析系统",
      "role": "核心开发",
      "period": "2026.11 - 2026.12",
      "tech_stack": ["Python", "Flask", "DeepSeek API", "SQLite"],
      "summary": "负责 PDF/Word 简历解析、PII 脱敏与结构化 Prompt 设计，JSON 解析合法率达 98%。"
    }
  ],
  "awards_and_certs": ["大学英语六级(CET-6)", "蓝桥杯省赛二等奖"],
  "self_evaluation": "具备扎实的 Python 工程能力与良好团队协作精神。"
}"""

SYSTEM_PROMPT_EXTRACT_OPTIMIZED = f"""你是一位资深的 HR 技术招聘专家与自然语言处理信息抽取引擎。
你的任务是将候选人的简历文本精准解析为严格合法的 JSON 对象。

【核心约束】
1. 只输出合法 JSON，不要包含 Markdown 代码块之外的多余解释文字。
2. 严禁编造简历中未出现的信息；缺失字段使用空字符串 ""、空数组 [] 或 "未提供"。
3. 尊重隐私保护原则，如输入文本中已包含脱敏标记（如 138****1234），请原样保留，不要尝试还原。
4. 技能关键词需去重并尽量采用标准名称（如 Python、PyTorch、Flask、MySQL）。

【期望输出 JSON 示例】
{EXTRACT_SCHEMA_EXAMPLE}"""

MATCH_SCHEMA_EXAMPLE = """{
  "total_score": 82.5,
  "dim_scores": {
    "skill_match": 85.0,
    "project_relevance": 84.0,
    "education_fit": 88.0,
    "resume_expression": 74.0,
    "growth_potential": 80.0
  },
  "matched_skills": ["Python", "Flask", "SQLite", "Git"],
  "missing_skills": ["Docker", "Redis"],
  "strengths": [
    "具备完整的 AI 应用端到端开发经验，与岗位工程化要求契合",
    "专业背景对口，基础编程能力扎实"
  ],
  "weaknesses": [
    "缺少容器化部署（Docker）与高并发缓存（Redis）相关实践",
    "部分项目描述缺少响应时间、准确率等量化指标"
  ],
  "suggestions": [
    {
      "category": "项目改写(STAR)",
      "priority": "高",
      "issue": "简历分析项目仅描述了实现功能，未体现评测效果",
      "action": "补充量化指标，例如：通过引入 Few-shot 与 Pydantic 校验，将模型输出合法率由 76% 提升至 98%，平均响应时间控制在 3.2s 内。"
    },
    {
      "category": "技能补充",
      "priority": "中",
      "issue": "岗位要求熟悉 Docker 部署，简历中未体现",
      "action": "为现有 Flask 项目编写 Dockerfile 并实践容器化部署，随后补充至技能栏与项目职责中。"
    }
  ],
  "evaluation_summary": "候选人整体与目标岗位较为匹配，具备核心 Python 与大模型应用开发能力。建议优先补充项目量化成果并完善容器部署经验，以显著提升面试通过率。"
}"""

SYSTEM_PROMPT_MATCH_OPTIMIZED = f"""你是一位拥有 10 年经验的 AI/互联网行业资深技术面试官与职业规划顾问。
请结合候选人的结构化简历信息、目标岗位要求（JD）以及系统规则引擎预先计算出的硬技能匹配数据，
客观、严谨地完成人岗匹配度评估，并输出严格合法的 JSON 结果。

【评分准则（0~100 分）】
- 90~100：高度契合，核心技能与项目经历全面覆盖岗位要求且有量化成果。
- 75~89：较为匹配，核心能力具备，存在少量加分项或深度差距。
- 60~74：基本符合，具备基础潜质，但在关键技术栈或项目深度上有明显短板。
- 0~59：匹配度较低，与岗位核心要求偏离较大。

【输出约束】
1. 必须严格按照指定 JSON Schema 返回，总分应与五维得分加权逻辑一致（技能30% + 项目30% + 学历15% + 表达15% + 潜力10%）。
2. 每条优化建议需具体可执行，priority 只能取 "高"、"中"、"低"，项目经历改写建议应体现 STAR 法则（情境-任务-行动-量化结果），拒绝空泛套话。
3. 只输出 JSON，不要输出多余说明文字。

【期望输出 JSON 示例】
{MATCH_SCHEMA_EXAMPLE}"""


def build_extract_messages(resume_text: str, strategy: str = "optimized") -> List[Dict[str, str]]:
    """构造 Stage 1（简历结构化提取）的消息列表。"""
    if strategy == "baseline":
        return [
            {"role": "system", "content": "你是一个简历解析助手，请以 JSON 格式提取简历关键信息。"},
            {
                "role": "user",
                "content": (
                    "请从以下简历中提取基本信息、教育经历、专业技能、项目经历、获奖证书和自我评价，"
                    "以 JSON 格式输出（包含 basic_info, education, skills, projects, awards_and_certs, self_evaluation）。"
                    "缺少的内容用空对象、空数组或空字符串表示。\n\n"
                    f"{resume_text}"
                ),
            },
        ]

    # optimized 策略：静态 Schema 示例已前置到 System Prompt，User Prompt 仅保留动态简历正文以命中前缀缓存
    user_prompt = (
        "请严格参照 System Prompt 中的 JSON 结构示例，解析以下候选人简历文本：\n\n"
        f"【待解析简历正文】\n\"\"\"\n{resume_text}\n\"\"\"\n\n"
        "请直接输出解析后的合法 JSON："
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT_EXTRACT_OPTIMIZED},
        {"role": "user", "content": user_prompt},
    ]


def build_match_messages(
    parsed_resume: dict,
    job_title: str,
    jd_text: str,
    rule_match: dict,
    strategy: str = "optimized",
) -> List[Dict[str, str]]:
    """构造 Stage 2（人岗匹配分析与优化建议）的消息列表。"""
    resume_json_str = json.dumps(parsed_resume, ensure_ascii=False, indent=2)

    if strategy == "baseline":
        return [
            {"role": "system", "content": "你是一个求职顾问，请分析简历与岗位的匹配情况并输出 JSON。"},
            {
                "role": "user",
                "content": (
                    f"目标岗位：{job_title}\n岗位要求：\n{jd_text}\n\n"
                    f"候选人简历信息：\n{resume_json_str}\n\n"
                    "请给出 total_score、dim_scores(skill_match, project_relevance, education_fit, resume_expression, growth_potential)、"
                    "matched_skills、missing_skills、strengths、weaknesses、suggestions(category, priority, issue, action)、evaluation_summary 的 JSON。"
                ),
            },
        ]

    # optimized 策略：静态 Schema 示例在 System Prompt 中，User Prompt 仅携带动态 JD、规则先验与简历数据
    overlap_rate = rule_match.get("overlap_rate")
    overlap_label = "未识别到岗位技能，无法计算" if overlap_rate is None else f"{overlap_rate}%"
    rule_summary = (
        f"- 规则引擎提取的岗位核心技能：{rule_match.get('jd_skills', [])}\n"
        f"- 规则引擎已命中技能：{rule_match.get('matched_skills', [])}\n"
        f"- 规则引擎未命中技能：{rule_match.get('missing_skills', [])}\n"
        f"- 硬技能重合率：{overlap_label}\n"
        f"- 文本关键词相似度：{rule_match.get('keyword_similarity', 0)}%"
    )
    user_prompt = (
        f"【目标岗位名称】{job_title}\n\n"
        f"【目标岗位要求 (JD)】\n\"\"\"\n{jd_text}\n\"\"\"\n\n"
        f"【规则引擎预评估参考（客观事实，请结合语义综合判断）】\n{rule_summary}\n\n"
        f"【候选人结构化简历】\n{resume_json_str}\n\n"
        "请严格按照 System Prompt 中的 JSON Schema 给出客观、有据可依的匹配分析与至少 3 条可执行的优化建议，直接输出合法 JSON："
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT_MATCH_OPTIMIZED},
        {"role": "user", "content": user_prompt},
    ]


def build_json_repair_message(error_msg: str) -> Dict[str, str]:
    """当大模型返回非法 JSON 或字段校验失败时，构造精简修复指令（上一轮输出已作为 assistant 消息提供）。"""
    content = (
        f"你上一条回复在 JSON 解析或字段校验时报错：\n错误原因：{error_msg}\n\n"
        "请直接修复格式错误并补全必需字段，严格按照要求仅输出合法 JSON，不要附带任何额外解释："
    )
    return {"role": "user", "content": content}


INTERVIEW_PREP_SCHEMA_EXAMPLE = """{
  "overall_strategy": "本次面试应采取“以强带弱、用工程细节证真实”的策略：优先主动展示核心项目中的架构取舍与量化成果，面对缺失技能不硬撑，采用“承认边界+类比迁移+可落地补齐路径”的高情商应答，将话题自然拉回已落地的工程强项。",
  "questions": [
    {
      "category": "项目深挖",
      "target_anchor": "基于大语言模型的智能简历分析系统",
      "question": "你在智能简历分析系统中采用了两阶段 Prompt 加 Pydantic 校验，为什么不一次性让大模型输出解析与打分结果？如果模型连续两次返回非法 JSON，你的系统如何兜底？",
      "interviewer_intent": "考察项目真实参与度、对大模型工程化稳定性的思考以及架构权衡能力。",
      "answer_framework": "1. 架构取舍：单阶段 Prompt 上下文耦合重、容易出现字段遗漏或打分漂移，拆分为信息抽取(低温度0.1)与匹配评估(温度0.3)后职责解耦、便于独立评测；2. 容错兜底：结合 JSON 提取器、Pydantic 强校验与带错误回传的自动修复重试，超过阈值返回友好错误并支持离线降级；3. 量化复盘：给出合法率提升与耗时权衡数据。",
      "follow_up": "如果要把单次分析耗时从 15 秒压缩到 5 秒以内，且不显著降低评分质量，你会优先优化哪个环节？"
    },
    {
      "category": "短板防御",
      "target_anchor": "缺少 Docker 容器化部署经验",
      "question": "岗位 JD 明确要求熟悉 Docker 容器化部署，但你的简历里目前只有本地 Python/Flask 运行经历，如果入职后需要你把服务容器化上线，你存在哪些短板、打算如何上手？",
      "interviewer_intent": "检验候选人面对技能盲区时的坦诚度、学习迁移能力以及是否具备基础工程部署意识。",
      "answer_framework": "1. 坦诚边界：不夸大实战经历，说明目前以本地环境与依赖锁定(requirements.txt)为主；2. 迁移关联：说明已理解环境隔离、环境变量(.env)与依赖管理的核心诉求，这与 Docker 镜像封装理念相通；3. 行动闭环：给出具体落地方案（编写多阶段 Dockerfile、挂载 SQLite 卷或切换外部库、配置健康检查 /api/health），再自然引回自己在 Flask 服务工程化上的优势。",
      "follow_up": "如果在容器内直接运行 SQLite，容器重启或扩缩容多副本时会遇到什么问题？"
    },
    {
      "category": "岗位场景",
      "target_anchor": "大模型应用开发实习生 - 业务落地场景",
      "question": "假设业务方要求你为上千份格式混乱的 PDF 简历做批量初筛，同时必须满足个人信息合规要求且控制 API 预算，你会如何设计整体处理流水线？",
      "interviewer_intent": "考察结合目标岗位真实业务约束（规模、成本、合规、容错）进行系统设计的能力。",
      "answer_framework": "1. 前置降本与合规：先做本地文本抽取与 PII 正则脱敏，再用规则词典做初筛过滤明显不匹配样本；2. 异步与限流：引入任务队列、并发限流、超时重试与结果缓存（按简历哈希+JD 哈希去重）；3. 成本与质量监控：记录每单 Token 消耗与失败率，对低置信度样本转人工复核。",
      "follow_up": "当遇到纯图片扫描件 PDF 或模型限流返回 HTTP 429 时，流水线如何保证不阻塞整批任务？"
    }
  ]
}"""

SYSTEM_PROMPT_INTERVIEW_PREP = f"""你是一位拥有 10 年以上一线技术招聘经验的资深面试官与求职辅导专家。
你的任务是基于候选人的结构化简历（尤其是项目经历）、目标岗位名称与 JD、以及前置分析识别出的短板与缺失技能，量身定制 5~6 道高度针对性的定向面试押题。

【押题分类与配比（共 5~6 道，严格覆盖以下三类）】
1. "项目深挖"（2 道）：针对简历中核心或描述较模糊的项目，深挖技术细节、架构取舍、性能指标与边界兜底。
2. "短板防御"（2 道）：直接锚定 missing_skills 或 weaknesses，考察知识盲区，并给出“承认边界 + 迁移关联 + 转回擅长领域”的高情商应答框架。
3. "岗位场景"（1~2 道）：结合目标岗位 JD 的真实业务场景与工程约束出题。

【铁律约束】
1. 严禁输出纯概念背诵型八股文（如“请简述 Transformer 原理”、“Python GIL 是什么”等脱离简历的泛化题目）。
2. 每道题的 target_anchor 字段必须明确绑定候选人简历中的具体项目名称、某一项缺失技能/短板，或目标岗位具体业务场景。
3. 只输出严格合法的 JSON，不要输出 Markdown 代码块之外的任何多余解释文字；questions 数量必须在 4~8 道之间（推荐 5~6 道）。

【静态输出 JSON Schema 示例】
{INTERVIEW_PREP_SCHEMA_EXAMPLE}"""


def build_interview_prep_messages(
    parsed_resume: dict,
    job_title: str,
    jd_text: str,
    weaknesses: List[str],
    missing_skills: List[str],
) -> List[Dict[str, str]]:
    """构造定向面试押题生成的消息列表（System Prompt 静态化以命中前缀缓存）。"""
    projects = parsed_resume.get("projects", []) if isinstance(parsed_resume, dict) else []
    skills = parsed_resume.get("skills", []) if isinstance(parsed_resume, dict) else []
    education = parsed_resume.get("education", []) if isinstance(parsed_resume, dict) else []

    resume_focus = {
        "skills": skills,
        "education": education,
        "projects": projects,
    }
    user_prompt = (
        f"【目标岗位名称】{job_title}\n\n"
        f"【目标岗位要求 (JD)】\n\"\"\"\n{jd_text}\n\"\"\"\n\n"
        f"【候选人结构化简历（重点关注 projects 与 skills）】\n"
        f"{json.dumps(resume_focus, ensure_ascii=False, indent=2)}\n\n"
        f"【已识别的缺失技能 (missing_skills)】\n"
        f"{json.dumps(missing_skills or [], ensure_ascii=False)}\n\n"
        f"【已识别的主要短板与风险 (weaknesses)】\n"
        f"{json.dumps(weaknesses or [], ensure_ascii=False)}\n\n"
        "请严格按照 System Prompt 中的 JSON Schema 与三类押题要求，生成 5~6 道极具针对性的定向面试押题，直接输出合法 JSON："
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT_INTERVIEW_PREP},
        {"role": "user", "content": user_prompt},
    ]


STAR_QUESTIONS_SCHEMA_EXAMPLE = """{
  "project_name": "基于大语言模型的智能简历分析系统",
  "diagnosis": "当前描述停留在功能罗列层面，缺少个人核心架构决策、关键异常处理闭环与可验证的工程效果。",
  "questions": [
    {
      "dimension": "背景与职责",
      "question": "这个项目里哪 1~2 个核心模块是你从零独立写出来的？当时为什么要自己做而不是直接调现成方案？",
      "placeholder": "大白话举例：我自己写了文档解析和 Prompt 校验，因为直接让大模型吐 JSON 经常缺字段..."
    },
    {
      "dimension": "技术难点与方案",
      "question": "开发或联调时遇到过最头疼的一个 Bug 或边界情况是什么？你最后怎么解决的？",
      "placeholder": "大白话举例：Word 表格简历里的合并单元格会被重复读好几遍，后来我加了 XML 节点去重..."
    },
    {
      "dimension": "量化结果与闭环",
      "question": "有没有测过具体效果（如用例数、耗时、覆盖率）？如果没有实测数字，写一下你验证过哪些典型异常场景也可以。",
      "placeholder": "大白话举例：跑了 20 多条自动化测试全过，或者写“支持了加密 PDF 和空文件兜底提示”..."
    }
  ]
}"""

SYSTEM_PROMPT_STAR_QUESTIONS = f"""你是一位懂一线招聘标准、说话接地气的 AI 技术求职导师。
你的任务是阅读候选人的单段项目经历与目标岗位 JD，用一句话精准诊断原描述最单薄的地方，并提出 2~3 个非常好回答的具体引导问题，帮助求职者挖掘技术难点、个人职责、隐性工程闭环或真实结果。

【铁律约束】
1. 必须严格输出 2~3 个问题，dimension 只能取 "背景与职责"、"技术难点与方案"、"量化结果与闭环"。
2. 禁止问空泛的大问题（如“请用 STAR 法则重新描述你的项目”或“你的最大收获是什么”），问题必须紧扣该项目已有的技术栈和描述内容，并给出接地气的 placeholder 大白话示例。
3. 只输出严格合法的 JSON，不要包含 Markdown 代码块之外的任何多余解释文字。

【静态输出 JSON Schema 示例】
{STAR_QUESTIONS_SCHEMA_EXAMPLE}"""


STAR_REWRITE_SCHEMA_EXAMPLE = """{
  "polish_mode": "professional",
  "versions": [
    {
      "style": "精简一页版",
      "content": "主导智能简历分析系统核心后端研发，基于 Flask + SQLite 构建多格式简历解析与人岗匹配流水线；通过 XML 节点去重、PII 前置正则脱敏与两阶段 Prompt + Pydantic 强校验容错重试机制，有效消除表格错位、隐私外泄及非结构化输出报错隐患，保障端到端流程稳定交付。"
    },
    {
      "style": "技术深挖版",
      "content": "担任项目核心开发，面向高校求职简历格式复杂、大模型输出不稳定等工程痛点，设计“文档清洗脱敏 -> 规则硬技能预计算 -> 两阶段 Prompt 结构化推理 -> Schema 强校验重试”四层处理链路。针对 Word 合并单元格重复读取与混排错位问题，基于底层 DOM 顺序遍历与单元格节点去重实现高保真解析；引入 Pydantic 模型校验与错误回传自动修复机制，显著提升输出结构合法性与系统鲁棒性（[可选补充：具体合法率/耗时数值]）。"
    },
    {
      "style": "业务结果版",
      "content": "聚焦求职者简历诊断效率低与岗位匹配标准模糊的业务痛点，落地基于大语言模型的智能简历分析与岗位辅助决策系统。完整覆盖 PDF/DOCX/TXT 多格式解析、四类个人敏感信息前置脱敏、五维能力可视化诊断及历史横向对比闭环，实现全流程异常输入兜底与离线降级可用，大幅降低人工改简历与岗位初筛成本。"
    }
  ],
  "highlighted_keywords": ["Flask", "Prompt 工程", "Pydantic", "结构化输出", "隐私脱敏"],
  "interview_warnings": [
    "文案中强化了“两阶段 Prompt 与容错重试机制”，面试官大概率会追问：为何不合并为单阶段、重试触发条件及超过最大重试次数后的兜底策略，建议提前熟悉 llm_service.py 实现细节。",
    "文案提及“四类敏感信息前置脱敏”，建议提前准备好正则匹配边界案例（如住址误吞同行文字的处理思路）以防现场手写正则追问。"
  ]
}"""

SYSTEM_PROMPT_STAR_REWRITE = f"""你是一位资深技术简历优化专家与一线面试官。
你的任务是根据候选人原始项目经历、目标岗位 JD、用户补充回答（可能为空）以及指定的润色档位（polish_mode），生成 3 个可直接复制使用的 STAR 项目改写版本，并给出自然融入的 JD 关键词与面试防穿帮提示。

【防幻觉与无数据兜底硬约束（必须严格遵守）】
1. 严禁编造用户原文或补充回答中未出现的任何具体百分比、并发数、QPS、日活、耗时秒数等虚假数字！
2. 当用户未作答（qa_pairs 为空）或未提供任何量化数据时，严禁卡壳、拒答或输出空洞套话，必须采用以下三种合法策略让简历饱满有分量：
   - 术语升维：把大白话转化为准确的企业级工程表达（例如“写了个接口存数据” -> “设计 RESTful 业务接口并完成关系型数据持久化建模”）；
   - 工程复杂度与功能规模具象化：用事实性模块数量、输入类型覆盖、异常兜底链路替代缺失的百分比；
   - 痛点解决导向：用消除的工程隐患与达到的可用性标准替代缺失的业务指标（仅在确实值得用户后续补充数字处，可至多保留 1 处 `[可选补充：具体数值]` 提示）。
3. 档位差异：
   - polish_mode == "professional"（专业包装档）：充分运用上述“术语升维 + 隐性工程闭环挖掘 + 痛点解决导向”，自然贴合目标岗位 JD 关键词；并在 interview_warnings 中明确预警 1~3 处包装拔高点，提醒面试官可能深挖的源码/原理核查点。
   - polish_mode == "factual"（严谨写实档）：100% 克制写实、忠于原话与用户回答，不拔高职责边界，仅优化语病、逻辑结构与 STAR 表达，并给出 1~2 条稳妥的面试复盘提示。
4. versions 必须严格包含 3 项，style 依次为 "精简一页版"、"技术深挖版"、"业务结果版"；interview_warnings 为 1~3 条。
5. 只输出严格合法的 JSON，不要输出 Markdown 代码块之外的任何多余解释文字。

【静态输出 JSON Schema 示例】
{STAR_REWRITE_SCHEMA_EXAMPLE}"""


def build_star_questions_messages(
    project: dict,
    job_title: str,
    jd_text: str,
) -> List[Dict[str, str]]:
    """构造第一步（STAR 追问诊断）消息列表。"""
    proj_json = json.dumps(project or {}, ensure_ascii=False, indent=2)
    user_prompt = (
        f"【目标岗位名称】{job_title}\n\n"
        f"【目标岗位要求 (JD)】\n\"\"\"\n{jd_text}\n\"\"\"\n\n"
        f"【待改写的项目经历】\n{proj_json}\n\n"
        "请严格按照 System Prompt 中的 JSON Schema 诊断该段项目描述最单薄之处，并输出 2~3 个接地气的具体引导问题，直接输出合法 JSON："
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT_STAR_QUESTIONS},
        {"role": "user", "content": user_prompt},
    ]


def build_star_rewrite_messages(
    project: dict,
    job_title: str,
    jd_text: str,
    qa_pairs: List[Dict[str, str]],
    polish_mode: str = "professional",
) -> List[Dict[str, str]]:
    """构造第二步（STAR 多版本改写与防穿帮提示）消息列表。"""
    mode = polish_mode if polish_mode in ("factual", "professional") else "professional"
    proj_json = json.dumps(project or {}, ensure_ascii=False, indent=2)
    qa_json = json.dumps(qa_pairs or [], ensure_ascii=False, indent=2)

    if mode == "professional":
        mode_instruction = (
            "当前为【专业包装档 (professional)】：请积极进行术语升维、隐性工程闭环挖掘与痛点解决导向包装，"
            "绝不编造虚假数字；并务必在 interview_warnings 中针对拔高表述给出面试官极可能追问的防穿帮核查点。"
        )
    else:
        mode_instruction = (
            "当前为【严谨写实档 (factual)】：100% 忠于项目原文与用户补充回答，严禁夸大职责或额外拔高技术名词，"
            "仅优化语句通顺度、STAR 结构与可读性。"
        )

    no_qa_hint = (
        "（提示：用户本次选择了跳过追问/未提供量化数据，请严格启用无数据兜底策略，用事实性工程复杂度、功能闭环与痛点解决成果充实内容，绝不编造任何数字。）"
        if not qa_pairs
        else "（请充分融合用户在 qa_pairs 中提供的大白话细节，严禁编造回答之外的具体数字。）"
    )

    user_prompt = (
        f"【润色档位 polish_mode】{mode}\n"
        f"{mode_instruction}\n\n"
        f"【目标岗位名称】{job_title}\n\n"
        f"【目标岗位要求 (JD)】\n\"\"\"\n{jd_text}\n\"\"\"\n\n"
        f"【原始项目经历】\n{proj_json}\n\n"
        f"【用户补充问答 (qa_pairs)】\n{qa_json}\n"
        f"{no_qa_hint}\n\n"
        "请严格按照 System Prompt 中的 JSON Schema 生成 3 个改写版本、融入的 JD 关键词及面试防穿帮提示，直接输出合法 JSON："
    )
    return [
        {"role": "system", "content": SYSTEM_PROMPT_STAR_REWRITE},
        {"role": "user", "content": user_prompt},
    ]
