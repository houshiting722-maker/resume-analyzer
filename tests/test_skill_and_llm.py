"""技能匹配、Pydantic Schema 校验与 DeepSeek 服务容错重试单元测试。"""

import json
import pytest
from pydantic import ValidationError

from app_pkg.schemas import (
    DimensionScores,
    InterviewPrepSchema,
    InterviewQuestionItem,
    MatchEvaluationSchema,
    ParsedResumeSchema,
    StarQuestionItem,
    StarQuestionsSchema,
    StarRewriteSchema,
    StarRewriteVersion,
    SuggestionItem,
)
from app_pkg.services.prompts import (
    EXTRACT_SCHEMA_EXAMPLE,
    MATCH_SCHEMA_EXAMPLE,
    STAR_QUESTIONS_SCHEMA_EXAMPLE,
    STAR_REWRITE_SCHEMA_EXAMPLE,
    build_extract_messages,
    build_match_messages,
    build_star_questions_messages,
    build_star_rewrite_messages,
)
from app_pkg.services.llm_service import (
    DeepSeekAnalyzerService,
    LLMServiceError,
    extract_json_object,
)
from app_pkg.services.skill_matcher import compute_skill_overlap, extract_skills_from_text


def test_extract_skills_handles_aliases_and_boundaries():
    text = "熟练使用 Python、sklearn、Spring Boot、Vue.js 与 MySQL数据库，熟悉大语言模型和提示词工程。"
    skills = extract_skills_from_text(text)
    assert "Python" in skills
    assert "Scikit-learn" in skills
    assert "SpringBoot" in skills
    assert "Vue" in skills
    assert "MySQL" in skills
    assert "大模型" in skills
    assert "Prompt" in skills


def test_compute_skill_overlap_accuracy():
    resume = "熟练掌握 Python、Flask、SQLite、Git，有 RAG 项目经验。"
    jd = "要求掌握 Python、Flask、Docker、Redis、Git。"
    res = compute_skill_overlap(resume, jd)

    assert set(res["matched_skills"]) == {"Python", "Flask", "Git"}
    assert set(res["missing_skills"]) == {"Docker", "Redis"}
    assert res["overlap_rate"] == 60.0
    assert compute_skill_overlap(resume, "负责团队协作与工作沟通")["overlap_rate"] is None


def test_extract_json_object_from_markdown_fence():
    raw = '这是分析结果：\n```json\n{"total_score": 88, "ok": true}\n```\n请查收。'
    parsed = extract_json_object(raw)
    assert parsed["total_score"] == 88
    assert parsed["ok"] is True

    with pytest.raises(ValueError):
        extract_json_object("纯文本没有任何大括号")


def test_schema_recomputes_total_score_and_coerces_numeric_strings():
    valid = dict(skill_match=95, project_relevance=0, education_fit="85.5", resume_expression=60, growth_potential=65)
    dims = DimensionScores.model_validate(valid)
    assert dims.education_fit == 85.5

    # 模型即使给出错误 total_score（90），也应按五维权重自动重算为精确值 56.8
    ev = MatchEvaluationSchema(total_score="90", dim_scores=dims)
    expected = round(95 * 0.30 + 0 * 0.30 + 85.5 * 0.15 + 60 * 0.15 + 65 * 0.10, 1)
    assert ev.total_score == expected == 56.8

    for bad_score in (150, -20, "not_a_number", float("nan")):
        with pytest.raises(ValidationError):
            DimensionScores.model_validate({**valid, "skill_match": bad_score})

    with pytest.raises(ValidationError):
        SuggestionItem.model_validate({"category": "技能补充", "priority": "紧急", "issue": "x", "action": "y"})
    with pytest.raises(ValidationError):
        MatchEvaluationSchema.model_validate({})
    with pytest.raises(ValidationError):
        ParsedResumeSchema.model_validate({})


def test_prompts_place_static_schema_in_system_message():
    ext_msgs = build_extract_messages("测试简历正文", strategy="optimized")
    assert EXTRACT_SCHEMA_EXAMPLE in ext_msgs[0]["content"]
    assert EXTRACT_SCHEMA_EXAMPLE not in ext_msgs[1]["content"]

    match_msgs = build_match_messages(
        parsed_resume={"skills": ["Python"]},
        job_title="Python 后端",
        jd_text="熟悉 Python 与 Flask",
        rule_match={"jd_skills": ["Python"], "matched_skills": ["Python"], "missing_skills": [], "overlap_rate": 100.0},
        strategy="optimized",
    )
    assert MATCH_SCHEMA_EXAMPLE in match_msgs[0]["content"]
    assert MATCH_SCHEMA_EXAMPLE not in match_msgs[1]["content"]


def test_llm_service_mode_resolution_and_mock_analysis():
    svc = DeepSeekAnalyzerService(api_key="", mode="auto")
    assert svc.resolve_effective_mode() == "mock"

    strict_svc = DeepSeekAnalyzerService(api_key="", mode="deepseek")
    with pytest.raises(LLMServiceError):
        strict_svc.resolve_effective_mode()

    result = svc.analyze_resume(
        resume_text="姓名：测试同学\n广东理工学院 人工智能 本科\n技能：Python、Flask、Prompt、RAG、Git。\n项目名称：智能简历分析系统，准确率 95%。",
        job_title="大模型应用开发实习生",
        jd_text="要求熟悉 Python、Flask、Prompt、RAG、Docker。",
        strategy="optimized",
    )
    assert result["metrics"]["llm_mode_used"] == "mock"
    assert 0 <= result["evaluation"]["total_score"] <= 100
    assert len(result["evaluation"]["suggestions"]) >= 3


def test_llm_service_retries_and_repairs_broken_json(monkeypatch):
    """验证当 DeepSeek 首次返回非法 JSON 时，重试修复机制能够自动恢复。"""
    svc = DeepSeekAnalyzerService(api_key="sk-fake-test-key", mode="deepseek", max_retries=2)

    valid_parsed = {
        "basic_info": {"name": "林明轩", "target_role": "AI实习生", "location": "广州", "years_of_experience": "应届"},
        "education": [{"school": "广东理工学院", "major": "人工智能", "degree": "本科", "period": "2024-2028", "highlights": ""}],
        "skills": ["Python", "Flask"],
        "projects": [],
        "awards_and_certs": [],
        "self_evaluation": "良好",
    }
    valid_eval = {
        "total_score": 86.0,
        "dim_scores": {
            "skill_match": 88,
            "project_relevance": 85,
            "education_fit": 90,
            "resume_expression": 80,
            "growth_potential": 85,
        },
        "matched_skills": ["Python", "Flask"],
        "missing_skills": ["Docker"],
        "strengths": ["技术栈扎实"],
        "weaknesses": ["缺少Docker经验"],
        "suggestions": [{"category": "技能补充", "priority": "高", "issue": "缺Docker", "action": "补充容器化实践"}],
        "evaluation_summary": "整体匹配度高。",
    }

    # 第一阶段修复 JSON 格式，第二阶段补齐缺失的评分。
    responses = iter(
        [
            ("{broken json without closing", 100, 20),
            (json.dumps(valid_parsed, ensure_ascii=False), 120, 80),
            ("{}", 200, 10),
            (json.dumps(valid_eval, ensure_ascii=False), 200, 150),
        ]
    )

    requests = []

    def complete(messages, temperature):
        requests.append(messages)
        return next(responses)

    monkeypatch.setattr(svc, "_chat_completion", complete)

    res = svc.analyze_resume(
        resume_text="姓名：林明轩，广东理工学院人工智能本科，Python、Flask",
        job_title="Python后端",
        jd_text="熟悉 Python、Flask、Docker",
    )
    assert res["metrics"]["llm_mode_used"] == "deepseek"
    assert res["metrics"]["retries"] == 2
    assert res["metrics"]["json_valid_first_try"] is False
    assert res["metrics"]["prompt_tokens"] == 620
    # 88*0.30 + 85*0.30 + 90*0.15 + 80*0.15 + 85*0.10 = 85.9（自动覆盖模型给出的 86.0）
    assert res["evaluation"]["total_score"] == 85.9
    # 重试消息必须包含上一轮 assistant 输出与精简 user 修复指令，避免连续两条 user 消息
    assert requests[1][:-2] == requests[0]
    assert requests[1][-2] == {"role": "assistant", "content": "{broken json without closing"}
    assert requests[1][-1]["role"] == "user"
    assert "{broken json without closing" not in requests[1][-1]["content"]
    assert requests[3][:-2] == requests[2]
    assert requests[3][-2] == {"role": "assistant", "content": "{}"}
    assert requests[3][-1]["role"] == "user"


def test_interview_prep_schema_validation():
    base_q = {
        "category": "项目深挖",
        "target_anchor": "智能简历分析系统",
        "question": "为什么拆分两阶段 Prompt？",
        "interviewer_intent": "考察架构取舍",
        "answer_framework": "先讲职责解耦，再讲校验容错。",
        "follow_up": "如何降低端到端耗时？",
    }
    valid = InterviewPrepSchema.model_validate(
        {
            "overall_strategy": "以强带弱，突出工程细节。",
            "questions": [base_q] * 5,
        }
    )
    assert len(valid.questions) == 5

    # 非法题型应报错
    with pytest.raises(ValidationError):
        InterviewQuestionItem.model_validate({**base_q, "category": "八股文背诵"})

    # 题目数量少于 4 或多于 8 应报错
    with pytest.raises(ValidationError):
        InterviewPrepSchema.model_validate({"overall_strategy": "策略", "questions": [base_q] * 3})
    with pytest.raises(ValidationError):
        InterviewPrepSchema.model_validate({"overall_strategy": "策略", "questions": [base_q] * 9})


def test_generate_interview_prep_mock_mode():
    svc = DeepSeekAnalyzerService(api_key="", mode="mock")
    res = svc.generate_interview_prep(
        parsed_resume={
            "skills": ["Python", "Flask", "SQLite"],
            "projects": [
                {
                    "name": "智能简历分析系统",
                    "tech_stack": ["Python", "Flask", "DeepSeek API"],
                    "summary": "实现 PDF 解析与两阶段人岗匹配。",
                }
            ],
        },
        job_title="大模型应用开发实习生",
        jd_text="熟悉 Python、RAG、LangChain、Docker 与大模型 API 工程化落地。",
        weaknesses=["缺少 Docker 容器化部署经验", "项目量化指标不足"],
        missing_skills=["Docker", "RAG"],
    )
    assert res["metrics"]["llm_mode_used"] == "mock"
    prep = InterviewPrepSchema.model_validate(res["interview_prep"])
    assert 4 <= len(prep.questions) <= 8
    categories = {q.category for q in prep.questions}
    assert categories == {"项目深挖", "短板防御", "岗位场景"}
    anchors = " ".join(q.target_anchor for q in prep.questions)
    assert "智能简历分析系统" in anchors
    assert "Docker" in anchors


def test_generate_interview_prep_deepseek_mode_retries(monkeypatch):
    svc = DeepSeekAnalyzerService(api_key="sk-fake-test-key", mode="deepseek", max_retries=1)
    valid_prep = svc._mock_generate_interview_prep(
        parsed_resume={"skills": ["Python"], "projects": [{"name": "检索问答平台", "tech_stack": ["Python", "FAISS"]}]},
        job_title="大模型应用开发实习生",
        jd_text="熟悉 RAG 与 Python",
        weaknesses=["缺少高并发经验"],
        missing_skills=["Redis"],
    ).model_dump()

    responses = iter(
        [
            ("{invalid json", 300, 15),
            (json.dumps(valid_prep, ensure_ascii=False), 320, 420),
        ]
    )
    monkeypatch.setattr(svc, "_chat_completion", lambda messages, temperature: next(responses))

    res = svc.generate_interview_prep(
        parsed_resume={"skills": ["Python"], "projects": [{"name": "检索问答平台"}]},
        job_title="大模型应用开发实习生",
        jd_text="熟悉 RAG 与 Python",
        weaknesses=["缺少高并发经验"],
        missing_skills=["Redis"],
    )
    assert res["metrics"]["llm_mode_used"] == "deepseek"
    assert res["metrics"]["retries"] == 1
    assert res["metrics"]["prompt_tokens"] == 620
    assert res["metrics"]["completion_tokens"] == 435
    assert len(res["interview_prep"]["questions"]) >= 4


def test_star_questions_and_rewrite_schema_validation():
    q_item = {
        "dimension": "技术难点与方案",
        "question": "当时最难解决的 Bug 是什么？",
        "placeholder": "举例：表格合并单元格重复读...",
    }
    valid_qs = StarQuestionsSchema.model_validate(
        {"project_name": "智能简历分析系统", "diagnosis": "缺少技术难点说明。", "questions": [q_item, q_item]}
    )
    assert len(valid_qs.questions) == 2

    with pytest.raises(ValidationError):
        StarQuestionItem.model_validate({**q_item, "dimension": "泛化问题"})
    with pytest.raises(ValidationError):
        StarQuestionsSchema.model_validate(
            {"project_name": "P", "diagnosis": "D", "questions": [q_item]}
        )
    with pytest.raises(ValidationError):
        StarQuestionsSchema.model_validate(
            {"project_name": "P", "diagnosis": "D", "questions": [q_item] * 4}
        )

    versions = [
        {"style": "精简一页版", "content": "文案1"},
        {"style": "技术深挖版", "content": "文案2"},
        {"style": "业务结果版", "content": "文案3"},
    ]
    valid_rw = StarRewriteSchema.model_validate(
        {
            "polish_mode": "professional",
            "versions": versions,
            "highlighted_keywords": ["Python", "Flask"],
            "interview_warnings": ["注意准备容错重试源码细节"],
        }
    )
    assert len(valid_rw.versions) == 3

    with pytest.raises(ValidationError):
        StarRewriteVersion.model_validate({"style": "随意风格", "content": "x"})
    with pytest.raises(ValidationError):
        StarRewriteSchema.model_validate(
            {
                "polish_mode": "invalid_mode",
                "versions": versions,
                "highlighted_keywords": [],
                "interview_warnings": ["提示"],
            }
        )
    with pytest.raises(ValidationError):
        StarRewriteSchema.model_validate(
            {
                "polish_mode": "factual",
                "versions": versions[:2],
                "highlighted_keywords": [],
                "interview_warnings": ["提示"],
            }
        )
    with pytest.raises(ValidationError):
        StarRewriteSchema.model_validate(
            {
                "polish_mode": "factual",
                "versions": versions,
                "highlighted_keywords": [],
                "interview_warnings": [],
            }
        )


def test_generate_star_questions_and_rewrite_mock_modes():
    svc = DeepSeekAnalyzerService(api_key="", mode="mock")
    project = {
        "name": "基于大语言模型的智能简历分析系统",
        "role": "核心开发",
        "tech_stack": ["Python", "Flask", "SQLite"],
        "summary": "实现 PDF/Word 解析与五维评分。",
    }
    jd = "熟悉 Python、Flask、Prompt 工程、RAG 与大模型应用开发。"

    # 验证静态 Schema 位于 System Prompt 以利于前缀缓存
    q_msgs = build_star_questions_messages(project, "大模型应用开发实习生", jd)
    assert STAR_QUESTIONS_SCHEMA_EXAMPLE in q_msgs[0]["content"]
    assert STAR_QUESTIONS_SCHEMA_EXAMPLE not in q_msgs[1]["content"]
    rw_msgs = build_star_rewrite_messages(project, "大模型应用开发实习生", jd, [], polish_mode="professional")
    assert STAR_REWRITE_SCHEMA_EXAMPLE in rw_msgs[0]["content"]
    assert STAR_REWRITE_SCHEMA_EXAMPLE not in rw_msgs[1]["content"]

    # 第一步：引导追问
    q_res = svc.generate_star_questions(project, "大模型应用开发实习生", jd)
    assert q_res["metrics"]["llm_mode_used"] == "mock"
    parsed_q = StarQuestionsSchema.model_validate(q_res["star_questions"])
    assert 2 <= len(parsed_q.questions) <= 3
    assert parsed_q.project_name == "基于大语言模型的智能简历分析系统"

    # 第二步 A：零回答跳过 + professional 无数据专业包装
    rw_skip = svc.generate_star_rewrite(project, "大模型应用开发实习生", jd, qa_pairs=[], polish_mode="professional")
    parsed_skip = StarRewriteSchema.model_validate(rw_skip["star_rewrite"])
    assert parsed_skip.polish_mode == "professional"
    assert {v.style for v in parsed_skip.versions} == {"精简一页版", "技术深挖版", "业务结果版"}
    assert 1 <= len(parsed_skip.interview_warnings) <= 3

    # 第二步 B：带大白话回答 + factual 严谨写实档
    rw_fact = svc.generate_star_rewrite(
        project,
        "大模型应用开发实习生",
        jd,
        qa_pairs=[{"question": "难点？", "answer": "解决了 Word 合并单元格重复读取问题"}],
        polish_mode="factual",
    )
    parsed_fact = StarRewriteSchema.model_validate(rw_fact["star_rewrite"])
    assert parsed_fact.polish_mode == "factual"
    assert any("合并单元格" in v.content for v in parsed_fact.versions)
