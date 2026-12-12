"""DeepSeek 大语言模型调用与容错校验服务模块。

核心职责：
1. 通过 OpenAI 兼容协议接入 DeepSeek API（https://api.deepseek.com，默认 deepseek-chat）。
2. 执行两阶段推理：Stage 1 简历结构化信息抽取 + Stage 2 人岗匹配评分与优化建议生成。
3. 使用 Pydantic 强制校验 JSON 输出；若格式不合规，自动触发 JSON 提取与纠错重试机制。
4. 内置本地离线 Mock 模式：当未配置有效 DEEPSEEK_API_KEY 或处于测试环境时，
   可基于规则解析与启发式算法生成高度仿真的结构化分析结果，确保离线演示与自动化测试零障碍。
5. 如实记录调用模式、模型名称、响应耗时（ms）与 Token 消耗，用于系统性能评估与成本分析。
"""

import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple, Type

from pydantic import BaseModel, ValidationError

from app_pkg.schemas import (
    InterviewPrepSchema,
    MatchEvaluationSchema,
    ParsedResumeSchema,
    StarQuestionsSchema,
    StarRewriteSchema,
)
from app_pkg.services.prompts import (
    build_extract_messages,
    build_interview_prep_messages,
    build_json_repair_message,
    build_match_messages,
    build_star_questions_messages,
    build_star_rewrite_messages,
)
from app_pkg.services.skill_matcher import compute_skill_overlap, extract_skills_from_text

logger = logging.getLogger(__name__)


class LLMServiceError(RuntimeError):
    """大语言模型调用失败异常。"""


def extract_json_object(raw_text: str) -> dict:
    """从大语言模型回复中健壮地提取 JSON 对象。

    兼容模型在 JSON 外包裹 ```json ... ``` 代码块或附带少量前后说明文字的情况。
    """
    if not raw_text or not raw_text.strip():
        raise ValueError("模型返回内容为空")

    text = raw_text.strip()
    # 1. 直接尝试解析
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass

    # 2. 尝试匹配 Markdown ```json ... ``` 代码块
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        return json.loads(fence_match.group(1))

    # 3. 尝试截取最外层 { ... }
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start : end + 1])

    raise ValueError("未在模型回复中找到合法 JSON 对象")


class DeepSeekAnalyzerService:
    """封装 DeepSeek API 与本地 Mock 降级逻辑的核心分析引擎。"""

    def __init__(
        self,
        api_key: str = "",
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-chat",
        mode: str = "auto",
        timeout: int = 60,
        max_retries: int = 2,
    ):
        self.api_key = (api_key or "").strip()
        self.base_url = base_url.strip()
        self.model = model.strip()
        self.mode = (mode or "auto").lower()
        self.timeout = timeout
        self.max_retries = max(0, int(max_retries))
        self._client = None

    def resolve_effective_mode(self) -> str:
        """确定本次实际生效的运行模式（deepseek 或 mock）。"""
        has_valid_key = bool(self.api_key) and self.api_key != "your_deepseek_api_key_here"
        if self.mode == "mock":
            return "mock"
        if self.mode == "deepseek":
            if not has_valid_key:
                raise LLMServiceError(
                    "当前配置为 LLM_MODE=deepseek，但未检测到有效的 DEEPSEEK_API_KEY，请在 .env 中配置。"
                )
            return "deepseek"
        # auto 模式：有真实 Key 则走 DeepSeek，否则自动降级为 mock
        return "deepseek" if has_valid_key else "mock"

    def _create_openai_client(self):
        """延迟初始化并复用 OpenAI 兼容客户端，避免单次分析重复创建连接池。"""
        if self._client is not None:
            return self._client
        try:
            from openai import OpenAI  # type: ignore
        except ImportError as exc:
            raise LLMServiceError("未安装 openai SDK，请执行 pip install -r requirements.txt") from exc
        self._client = OpenAI(api_key=self.api_key, base_url=self.base_url, timeout=self.timeout)
        return self._client

    def _chat_completion(self, messages: List[Dict[str, str]], temperature: float = 0.2) -> Tuple[str, int, int]:
        """调用 DeepSeek Chat Completions 接口并返回 (文本内容, prompt_tokens, completion_tokens)。"""
        client = self._create_openai_client()
        try:
            resp = client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=temperature,
                response_format={"type": "json_object"},
            )
        except Exception as exc:
            logger.exception("调用 DeepSeek API 失败（model=%s, base_url=%s）", self.model, self.base_url)
            raise LLMServiceError("调用 DeepSeek API 失败，请检查服务配置后重试。") from exc

        if not resp.choices:
            raise LLMServiceError("DeepSeek 未返回分析结果，请重试。")
        content = (resp.choices[0].message.content or "").strip()
        usage = getattr(resp, "usage", None)
        p_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        c_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        return content, p_tokens, c_tokens

    def _call_with_validation(
        self,
        messages: List[Dict[str, str]],
        schema_cls: Type[BaseModel],
        temperature: float = 0.2,
    ) -> Tuple[BaseModel, int, int, int]:
        """调用大模型并使用 Pydantic 校验输出；失败时自动发起 JSON 修复重试。

        Returns:
            (validated_model, total_prompt_tokens, total_completion_tokens, retry_count)
        """
        total_pt = 0
        total_ct = 0
        last_err = ""
        last_raw = ""

        for attempt in range(self.max_retries + 1):
            if attempt == 0:
                req_messages = messages
            else:
                req_messages = [
                    *messages,
                    {"role": "assistant", "content": last_raw},
                    build_json_repair_message(last_err),
                ]

            raw_text, pt, ct = self._chat_completion(req_messages, temperature=temperature)
            total_pt += pt
            total_ct += ct
            last_raw = raw_text

            try:
                data = extract_json_object(raw_text)
                validated = schema_cls.model_validate(data)
                return validated, total_pt, total_ct, attempt
            except ValidationError as exc:
                last_err = exc.json(include_input=False, include_url=False, include_context=False)
            except ValueError as exc:
                last_err = str(exc)

        raise LLMServiceError("模型输出多次未通过结构化 JSON 校验，请重试。")

    def analyze_resume(
        self,
        resume_text: str,
        job_title: str,
        jd_text: str,
        preset_required_skills: Optional[List[str]] = None,
        strategy: str = "optimized",
    ) -> Dict[str, Any]:
        """执行端到端简历分析：规则匹配 + Stage 1 抽取 + Stage 2 评价。"""
        start_ts = time.perf_counter()
        effective_mode = self.resolve_effective_mode()

        # 先由规则引擎计算客观硬技能重合情况
        rule_match = compute_skill_overlap(
            resume_text=resume_text,
            jd_text=jd_text,
            preset_required_skills=preset_required_skills,
        )

        if effective_mode == "mock":
            parsed_schema = self._mock_extract_resume(resume_text)
            eval_schema = self._mock_evaluate_match(parsed_schema, job_title, jd_text, rule_match)
            latency_ms = int((time.perf_counter() - start_ts) * 1000)
            return {
                "parsed_resume": parsed_schema.model_dump(),
                "evaluation": eval_schema.model_dump(),
                "rule_match": rule_match,
                "metrics": {
                    "model_name": f"{self.model} (mock)",
                    "llm_mode_used": "mock",
                    "prompt_strategy": strategy,
                    "latency_ms": latency_ms,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "retries": 0,
                    "json_valid_first_try": True,
                },
            }

        # 真实调用 DeepSeek API：两阶段结构化推理
        stage1_msgs = build_extract_messages(resume_text, strategy=strategy)
        parsed_schema, pt1, ct1, r1 = self._call_with_validation(
            stage1_msgs, ParsedResumeSchema, temperature=0.1
        )

        stage2_msgs = build_match_messages(
            parsed_resume=parsed_schema.model_dump(),
            job_title=job_title,
            jd_text=jd_text,
            rule_match=rule_match,
            strategy=strategy,
        )
        eval_schema, pt2, ct2, r2 = self._call_with_validation(
            stage2_msgs, MatchEvaluationSchema, temperature=0.3
        )

        latency_ms = int((time.perf_counter() - start_ts) * 1000)
        return {
            "parsed_resume": parsed_schema.model_dump(),
            "evaluation": eval_schema.model_dump(),
            "rule_match": rule_match,
            "metrics": {
                "model_name": self.model,
                "llm_mode_used": "deepseek",
                "prompt_strategy": strategy,
                "latency_ms": latency_ms,
                "prompt_tokens": pt1 + pt2,
                "completion_tokens": ct1 + ct2,
                "retries": r1 + r2,
                "json_valid_first_try": (r1 == 0 and r2 == 0),
            },
        }

    def analyze_resume_stream(
        self,
        resume_text: str,
        job_title: str,
        jd_text: str,
        preset_required_skills: Optional[List[str]] = None,
        strategy: str = "optimized",
    ):
        """分阶段流式执行简历分析：依次产出 rule_match、parsed_resume、result 事件。"""
        start_ts = time.perf_counter()
        effective_mode = self.resolve_effective_mode()

        # 阶段 1：规则引擎硬技能匹配
        rule_match = compute_skill_overlap(
            resume_text=resume_text,
            jd_text=jd_text,
            preset_required_skills=preset_required_skills,
        )
        yield ("rule_match", {"rule_match": rule_match})

        # 阶段 2：Stage 1 简历结构化抽取
        if effective_mode == "mock":
            parsed_schema = self._mock_extract_resume(resume_text)
            pt1 = ct1 = r1 = 0
        else:
            stage1_msgs = build_extract_messages(resume_text, strategy=strategy)
            parsed_schema, pt1, ct1, r1 = self._call_with_validation(
                stage1_msgs, ParsedResumeSchema, temperature=0.1
            )
        parsed_dump = parsed_schema.model_dump()
        yield ("parsed_resume", {"parsed_resume": parsed_dump})

        # 阶段 3：Stage 2 五维人岗匹配评估
        if effective_mode == "mock":
            eval_schema = self._mock_evaluate_match(parsed_schema, job_title, jd_text, rule_match)
            pt2 = ct2 = r2 = 0
            model_label = f"{self.model} (mock)"
        else:
            stage2_msgs = build_match_messages(
                parsed_resume=parsed_dump,
                job_title=job_title,
                jd_text=jd_text,
                rule_match=rule_match,
                strategy=strategy,
            )
            eval_schema, pt2, ct2, r2 = self._call_with_validation(
                stage2_msgs, MatchEvaluationSchema, temperature=0.3
            )
            model_label = self.model

        latency_ms = int((time.perf_counter() - start_ts) * 1000)
        yield (
            "result",
            {
                "parsed_resume": parsed_dump,
                "evaluation": eval_schema.model_dump(),
                "rule_match": rule_match,
                "metrics": {
                    "model_name": model_label,
                    "llm_mode_used": effective_mode,
                    "prompt_strategy": strategy,
                    "latency_ms": latency_ms,
                    "prompt_tokens": pt1 + pt2,
                    "completion_tokens": ct1 + ct2,
                    "retries": r1 + r2,
                    "json_valid_first_try": (r1 == 0 and r2 == 0),
                },
            },
        )

    def generate_interview_prep(
        self,
        parsed_resume: dict,
        job_title: str,
        jd_text: str,
        weaknesses: Optional[List[str]] = None,
        missing_skills: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """基于简历项目与短板生成 5~6 道定向面试押题（支持 DeepSeek 与离线 Mock）。"""
        start_ts = time.perf_counter()
        effective_mode = self.resolve_effective_mode()
        weak_list = list(weaknesses or [])
        missing_list = list(missing_skills or [])

        if effective_mode == "mock":
            prep_schema = self._mock_generate_interview_prep(
                parsed_resume=parsed_resume or {},
                job_title=job_title,
                jd_text=jd_text,
                weaknesses=weak_list,
                missing_skills=missing_list,
            )
            latency_ms = int((time.perf_counter() - start_ts) * 1000)
            return {
                "interview_prep": prep_schema.model_dump(),
                "metrics": {
                    "model_name": f"{self.model} (mock)",
                    "llm_mode_used": "mock",
                    "latency_ms": latency_ms,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "retries": 0,
                    "json_valid_first_try": True,
                },
            }

        msgs = build_interview_prep_messages(
            parsed_resume=parsed_resume or {},
            job_title=job_title,
            jd_text=jd_text,
            weaknesses=weak_list,
            missing_skills=missing_list,
        )
        prep_schema, pt, ct, retries = self._call_with_validation(
            msgs, InterviewPrepSchema, temperature=0.3
        )
        latency_ms = int((time.perf_counter() - start_ts) * 1000)
        return {
            "interview_prep": prep_schema.model_dump(),
            "metrics": {
                "model_name": self.model,
                "llm_mode_used": "deepseek",
                "latency_ms": latency_ms,
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "retries": retries,
                "json_valid_first_try": (retries == 0),
            },
        }

    def generate_star_questions(
        self,
        project: dict,
        job_title: str,
        jd_text: str,
    ) -> Dict[str, Any]:
        """追问式 STAR 第一步：诊断项目描述短板并生成 2~3 个接地气引导问题。"""
        start_ts = time.perf_counter()
        effective_mode = self.resolve_effective_mode()

        if effective_mode == "mock":
            q_schema = self._mock_generate_star_questions(project or {}, job_title, jd_text)
            latency_ms = int((time.perf_counter() - start_ts) * 1000)
            return {
                "star_questions": q_schema.model_dump(),
                "metrics": {
                    "model_name": f"{self.model} (mock)",
                    "llm_mode_used": "mock",
                    "latency_ms": latency_ms,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "retries": 0,
                    "json_valid_first_try": True,
                },
            }

        msgs = build_star_questions_messages(project or {}, job_title, jd_text)
        q_schema, pt, ct, retries = self._call_with_validation(
            msgs, StarQuestionsSchema, temperature=0.3
        )
        latency_ms = int((time.perf_counter() - start_ts) * 1000)
        return {
            "star_questions": q_schema.model_dump(),
            "metrics": {
                "model_name": self.model,
                "llm_mode_used": "deepseek",
                "latency_ms": latency_ms,
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "retries": retries,
                "json_valid_first_try": (retries == 0),
            },
        }

    def generate_star_rewrite(
        self,
        project: dict,
        job_title: str,
        jd_text: str,
        qa_pairs: Optional[List[Dict[str, str]]] = None,
        polish_mode: str = "professional",
    ) -> Dict[str, Any]:
        """追问式 STAR 第二步：生成 3 种改写版本、JD 关键词及面试防穿帮提示。"""
        start_ts = time.perf_counter()
        effective_mode = self.resolve_effective_mode()
        mode = polish_mode if polish_mode in ("factual", "professional") else "professional"
        clean_qa = [
            {"question": str(item.get("question", "")).strip(), "answer": str(item.get("answer", "")).strip()}
            for item in (qa_pairs or [])
            if isinstance(item, dict) and str(item.get("answer", "")).strip()
        ]

        if effective_mode == "mock":
            rw_schema = self._mock_generate_star_rewrite(
                project=project or {},
                job_title=job_title,
                jd_text=jd_text,
                qa_pairs=clean_qa,
                polish_mode=mode,
            )
            latency_ms = int((time.perf_counter() - start_ts) * 1000)
            return {
                "star_rewrite": rw_schema.model_dump(),
                "metrics": {
                    "model_name": f"{self.model} (mock)",
                    "llm_mode_used": "mock",
                    "latency_ms": latency_ms,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "retries": 0,
                    "json_valid_first_try": True,
                },
            }

        msgs = build_star_rewrite_messages(
            project=project or {},
            job_title=job_title,
            jd_text=jd_text,
            qa_pairs=clean_qa,
            polish_mode=mode,
        )
        rw_schema, pt, ct, retries = self._call_with_validation(
            msgs, StarRewriteSchema, temperature=0.4
        )
        latency_ms = int((time.perf_counter() - start_ts) * 1000)
        return {
            "star_rewrite": rw_schema.model_dump(),
            "metrics": {
                "model_name": self.model,
                "llm_mode_used": "deepseek",
                "latency_ms": latency_ms,
                "prompt_tokens": pt,
                "completion_tokens": ct,
                "retries": retries,
                "json_valid_first_try": (retries == 0),
            },
        }

    # ------------------------------------------------------------------
    # 本地离线 Mock 实现（启发式解析 + 规则评分，用于无 Key 演示与自动化测试）
    # ------------------------------------------------------------------

    def _mock_extract_resume(self, text: str) -> ParsedResumeSchema:
        """基于正则与关键词的本地模拟结构化简历抽取。"""
        name_m = re.search(r"(?:姓\s*名|Name)\s*[：:]\s*([^\s|，,\n]{2,10})", text)
        role_m = re.search(r"(?:求职意向|意向岗位|目标岗位)\s*[：:]\s*([^\n|]{2,25})", text)
        school_m = re.search(r"([\u4e00-\u9fa5]{2,15}(?:大学|学院))", text)
        major_m = re.search(
            r"(?:专业\s*[：:]\s*)?((?:人工智能|计算机科学与技术|软件工程|数据科学与大数据技术|电子信息|网络工程|自动化)[\u4e00-\u9fa5]{0,6})",
            text,
        )
        degree_m = re.search(r"(博士|硕士|研究生|本科|大专)", text)
        period_m = re.search(r"(20\d{2}[.\-/年]\d{1,2}\s*[-~至—]+\s*(?:20\d{2}[.\-/年]\d{1,2}|至今))", text)
        self_eval_m = re.search(r"自我评价\s*[：:]\s*([^\n|]+)", text)

        skills = extract_skills_from_text(text)

        # 提取项目条目（按常见标题行匹配）
        projects = []
        for m in re.finditer(
            r"(?:项目名称|项目\s*\d+|实习项目)\s*[：:.\-、]\s*([^\n]{3,40})",
            text,
        ):
            proj_name = m.group(1).strip()
            snippet = text[m.end() : m.end() + 180].strip().replace("\n", " ")
            proj_skills = extract_skills_from_text(proj_name + " " + snippet)[:5]
            projects.append(
                {
                    "name": proj_name,
                    "tech_stack": proj_skills,
                    "summary": snippet[:120],
                }
            )
        awards = re.findall(r"([^\n，,；;]{2,24}(?:奖学金|一等奖|二等奖|三等奖|CET-4|CET-6|软考|竞赛[^\n，,；;]{0,10}))", text)
        awards = list(dict.fromkeys([a.strip() for a in awards]))[:6]

        education = []
        if school_m or major_m or degree_m:
            education.append(
                {
                    "school": school_m.group(1) if school_m else "",
                    "major": major_m.group(1) if major_m else "",
                    "degree": degree_m.group(1) if degree_m else "",
                    "period": period_m.group(1) if period_m else "",
                }
            )

        return ParsedResumeSchema.model_validate(
            {
                "basic_info": {
                    "name": name_m.group(1) if name_m else "",
                    "target_role": role_m.group(1).strip() if role_m else "",
                },
                "education": education,
                "skills": skills,
                "projects": projects[:4],
                "awards_and_certs": awards,
                "self_evaluation": self_eval_m.group(1).strip() if self_eval_m else "",
            }
        )

    def _mock_evaluate_match(
        self,
        parsed: ParsedResumeSchema,
        job_title: str,
        jd_text: str,
        rule_match: dict,
    ) -> MatchEvaluationSchema:
        """结合规则引擎结果生成可复现的模拟五维评分与优化建议。"""
        overlap = rule_match["overlap_rate"]
        sim = float(rule_match.get("keyword_similarity", 40.0))
        matched = list(rule_match.get("matched_skills", []))
        missing = list(rule_match.get("missing_skills", []))

        skill_signal = sim if overlap is None else overlap
        skill_score = round(min(98.0, max(35.0, skill_signal * 0.8 + sim * 0.25 + 10.0)), 1)
        proj_score = round(min(95.0, 58.0 + len(parsed.projects) * 10.0 + min(15.0, (overlap or 0.0) * 0.15)), 1)
        edu_score = 84.0 if parsed.education else 65.0
        has_numbers = bool(re.search(r"\d+%|\d+\.\d+|\d+ms|\d+倍", json.dumps(parsed.model_dump(), ensure_ascii=False)))
        expr_score = 82.0 if has_numbers else 68.0
        growth_score = round(min(95.0, 65.0 + len(parsed.awards_and_certs) * 5.0 + len(parsed.skills) * 1.2), 1)

        total_score = round(
            skill_score * 0.30
            + proj_score * 0.30
            + edu_score * 0.15
            + expr_score * 0.15
            + growth_score * 0.10,
            1,
        )

        strengths = []
        if matched:
            strengths.append(f"已覆盖岗位要求的关键技术栈：{', '.join(matched[:6])}。")
        if parsed.projects:
            strengths.append(f"具备 {len(parsed.projects)} 段项目/实践经历，具有一定工程落地基础。")
        if parsed.awards_and_certs:
            strengths.append(f"拥有相关荣誉或证书背书（{', '.join(parsed.awards_and_certs[:3])}）。")
        if not strengths:
            strengths.append("简历结构完整，具备基础专业学习背景。")

        weaknesses = []
        if missing:
            weaknesses.append(f"对照【{job_title}】岗位要求，缺少以下核心技能体现：{', '.join(missing[:6])}。")
        if not has_numbers:
            weaknesses.append("项目经历中缺少准确率、耗时、并发量等量化数据支撑，说服力偏弱。")
        if not weaknesses:
            weaknesses.append("整体覆盖面较好，可进一步突出核心难点与个人主导贡献。")

        suggestions = [
            {
                "category": "技能对齐",
                "priority": "高",
                "issue": f"目标岗位提及的技能未在简历中充分体现：{', '.join(missing[:5]) if missing else '部分进阶技能'}",
                "action": "建议结合自身学习情况补充对应技能标签，并通过小型实战项目验证掌握程度，避免仅罗列名词。",
            },
            {
                "category": "项目改写(STAR)",
                "priority": "高",
                "issue": "项目描述偏重功能罗列，缺少技术难点与量化成果",
                "action": "按 STAR 法则重写核心项目：明确背景(S)、个人职责(T)、关键算法/架构选型(A)及可量化效果指标(R，如准确率提升 X%、延迟降低 Y%)。",
            },
            {
                "category": "岗位针对性优化",
                "priority": "中",
                "issue": f"简历亮点与【{job_title}】高频关键词的突出度还可加强",
                "action": "将与目标岗位最相关的 1~2 个项目前置到第一页核心区域，并把命中的技术栈加粗展示。",
            },
        ]

        overlap_label = "未识别到岗位技能" if overlap is None else f"规则硬技能重合率 {overlap}%"
        summary = (
            f"【离线 Mock 评估】针对「{job_title}」岗位，系统综合匹配得分为 {total_score} 分"
            f"（{overlap_label}）。"
            + ("整体匹配度良好，具备冲击该岗位的竞争力。" if total_score >= 75 else "当前存在一定技能或项目缺口，建议先按高优先级建议完成简历迭代后再投递。")
        )

        return MatchEvaluationSchema.model_validate(
            {
                "total_score": total_score,
                "dim_scores": {
                    "skill_match": skill_score,
                    "project_relevance": proj_score,
                    "education_fit": edu_score,
                    "resume_expression": expr_score,
                    "growth_potential": growth_score,
                },
                "matched_skills": matched,
                "missing_skills": missing,
                "strengths": strengths,
                "weaknesses": weaknesses,
                "suggestions": suggestions,
                "evaluation_summary": summary,
            }
        )

    def _mock_generate_interview_prep(
        self,
        parsed_resume: dict,
        job_title: str,
        jd_text: str,
        weaknesses: List[str],
        missing_skills: List[str],
    ) -> InterviewPrepSchema:
        """离线 Mock 模式：结合项目、缺失技能与岗位名称动态拼装定向面试押题。"""
        projects = parsed_resume.get("projects") if isinstance(parsed_resume, dict) else []
        projects = projects if isinstance(projects, list) else []
        skills = parsed_resume.get("skills") if isinstance(parsed_resume, dict) else []
        skills = skills if isinstance(skills, list) else []

        primary_proj = projects[0] if len(projects) > 0 and isinstance(projects[0], dict) else {}
        secondary_proj = projects[1] if len(projects) > 1 and isinstance(projects[1], dict) else {}
        proj1_name = (primary_proj.get("name") or f"{job_title}核心实践项目").strip()
        proj1_stack = ", ".join(primary_proj.get("tech_stack") or skills[:3] or ["Python"])
        proj2_name = (secondary_proj.get("name") or f"{proj1_name}（异常与性能模块）").strip()

        miss1 = missing_skills[0] if len(missing_skills) > 0 else "高并发与生产级工程部署"
        miss2 = missing_skills[1] if len(missing_skills) > 1 else (
            weaknesses[0][:28] if weaknesses else "项目量化评测指标不足"
        )
        strong_skill = skills[0] if skills else "Python 工程实现"

        questions = [
            {
                "category": "项目深挖",
                "target_anchor": proj1_name,
                "question": f"在「{proj1_name}」项目中，你选用了 {proj1_stack} 技术方案，当时对比过哪些备选方案？最终这样架构取舍的核心原因是什么？",
                "interviewer_intent": "验证项目真实主导程度，考察候选人是否具备技术选型权衡意识，而非机械堆砌工具。",
                "answer_framework": (
                    f"1. 业务约束：先交代「{proj1_name}」的输入规模、交付周期与核心瓶颈；"
                    f"2. 方案对比：说明选用 {proj1_stack} 相比重型方案在开发效率与稳定性上的优势；"
                    "3. 量化复盘：补充上线或测试阶段的耗时、准确率或覆盖率指标。"
                ),
                "follow_up": f"如果「{proj1_name}」的并发请求量放大 10 倍，最先出现瓶颈的是哪个模块？你会如何改造？",
            },
            {
                "category": "项目深挖",
                "target_anchor": proj2_name,
                "question": f"回顾「{proj2_name}」的落地过程，遇到过最棘手的一次线上/联调异常是什么？你是如何定位根因并设计兜底机制的？",
                "interviewer_intent": "考察工程排障能力、边界条件思维以及从踩坑中沉淀规范的复盘习惯。",
                "answer_framework": (
                    "1. 现象与定位：用 STAR 法则还原触发条件、日志/抓包排查路径；"
                    "2. 修复与兜底：说明根治方案及防回归措施（如自动化单测、输入校验或降级策略）；"
                    "3. 复盘收获：总结可复用的工程经验。"
                ),
                "follow_up": "你在修复后如何通过自动化测试证明该边界问题不会在后续迭代中再次回归？",
            },
            {
                "category": "短板防御",
                "target_anchor": f"缺失技能：{miss1}",
                "question": f"「{job_title}」岗位比较看重 {miss1}，但你的简历中暂时没有相关实践体现，如果入职后需要立刻承接涉及 {miss1} 的任务，你怎么应对？",
                "interviewer_intent": "考察候选人对自身短板的客观认知、知识迁移能力以及高情商沟通表现。",
                "answer_framework": (
                    f"1. 坦诚边界：明确说明目前尚未在大型项目中深度使用 {miss1}，不虚构经历；"
                    f"2. 迁移关联：结合自己在 {strong_skill} 上的底层实践，说明核心原理与工程思路可快速迁移；"
                    f"3. 落地计划：给出 1~2 周内通过官方 Demo 与现有项目集成补齐 {miss1} 的具体路径，再自然引回已验证的强项。"
                ),
                "follow_up": f"在尚未完全掌握 {miss1} 最佳实践前，你会通过哪些手段降低线上变更风险？",
            },
            {
                "category": "短板防御",
                "target_anchor": f"薄弱项：{miss2}",
                "question": f"从简历诊断来看，你在「{miss2}」方面存在明显短板，这可能会让面试官担心你的工程深度，你如何证明自己能够胜任该岗位？",
                "interviewer_intent": "通过压力追问检验候选人的抗压能力、自我反思深度与可验证的成长潜力。",
                "answer_framework": (
                    f"1. 正向接球：认可「{miss2}」确实是目前需要补强的环节；"
                    f"2. 证据支撑：展示自己在「{proj1_name}」中已经落地的核心难点与可复现成果，证明具备端到端解决问题的能力；"
                    "3. 迭代闭环：说明已经制定的针对性补齐计划与阶段性验证标准。"
                ),
                "follow_up": "如果给你两周时间针对这一短板升级现有项目，你会优先完成哪两项可量化改造？",
            },
            {
                "category": "岗位场景",
                "target_anchor": f"{job_title} · 核心业务场景",
                "question": f"结合「{job_title}」的岗位职责，如果业务需要把你简历中的核心能力接入真实生产环境，在准确性、响应延迟与数据安全三者之间你会如何设计架构与权衡？",
                "interviewer_intent": "考察候选人将个人项目思维升级为岗位生产级系统设计思维的能力。",
                "answer_framework": (
                    "1. 指标拆解：先明确业务可接受的延迟上限、准确率底线与敏感数据合规要求；"
                    "2. 分层设计：前置校验与脱敏、核心链路异步/缓存优化、失败重试与降级兜底；"
                    "3. 可观测性：埋点记录耗时、错误率与关键业务指标，持续迭代调优。"
                ),
                "follow_up": "当外部依赖接口偶发超时或返回异常结构时，如何保证用户体验和核心数据一致性？",
            },
        ]

        overall_strategy = (
            f"【离线 Mock 押题策略】针对「{job_title}」岗位，建议围绕「{proj1_name}」突出技术选型与量化成果，"
            f"面对「{miss1}」等短板坚持“承认边界 + 迁移关联 + 可落地补齐方案”的高情商应答策略，将对话节奏稳定引导至你的核心工程优势。"
        )
        return InterviewPrepSchema.model_validate(
            {
                "overall_strategy": overall_strategy,
                "questions": questions,
            }
        )

    def _mock_generate_star_questions(
        self,
        project: dict,
        job_title: str,
        jd_text: str,
    ) -> StarQuestionsSchema:
        """离线 Mock：针对单段项目生成诊断与 3 个接地气引导问题。"""
        proj_name = (project.get("name") or "核心实践项目").strip()
        tech_stack = project.get("tech_stack") or []
        stack_str = "、".join(tech_stack[:3]) if tech_stack else "核心技术栈"
        jd_skills = extract_skills_from_text(jd_text)
        jd_hint = jd_skills[0] if jd_skills else job_title

        return StarQuestionsSchema.model_validate(
            {
                "project_name": proj_name,
                "diagnosis": f"「{proj_name}」目前偏重功能概述，缺少个人独立攻坚的技术难点与面向「{job_title}」岗位的工程闭环体现。",
                "questions": [
                    {
                        "dimension": "背景与职责",
                        "question": f"在「{proj_name}」中，使用 {stack_str} 落地时哪一块核心功能是你亲手写完并主导设计的？",
                        "placeholder": "大白话举例：后端接口和数据清洗是我自己写的，还负责把结果展示在页面上...",
                    },
                    {
                        "dimension": "技术难点与方案",
                        "question": f"开发过程中遇到过最容易出错的边界情况或性能卡点是什么？当时是怎么一步步解决的？",
                        "placeholder": "大白话举例：遇到过格式不规范报错/接口超时，后来加了校验重试和异常兜底...",
                    },
                    {
                        "dimension": "量化结果与闭环",
                        "question": f"有没有实测指标（如用例数、耗时、准确率）？如果没有具体数字，说说它贴合「{jd_hint}」解决了什么实际痛点即可。",
                        "placeholder": "选填：可以写“跑通了全部核心测试用例”，或留空直接点击下方按钮专业润色...",
                    },
                ],
            }
        )

    def _mock_generate_star_rewrite(
        self,
        project: dict,
        job_title: str,
        jd_text: str,
        qa_pairs: List[Dict[str, str]],
        polish_mode: str = "professional",
    ) -> StarRewriteSchema:
        """离线 Mock：兼容有回答与零回答跳过，输出 3 个改写版本与面试防穿帮提示。"""
        mode = polish_mode if polish_mode in ("factual", "professional") else "professional"
        proj_name = (project.get("name") or "核心实践项目").strip()
        role = (project.get("role") or "核心开发").strip()
        raw_summary = (project.get("summary") or f"负责「{proj_name}」核心模块设计与实现。").strip()
        tech_stack = list(project.get("tech_stack") or [])

        jd_skills = extract_skills_from_text(jd_text)
        proj_skills = extract_skills_from_text(f"{proj_name} {' '.join(tech_stack)} {raw_summary}")
        merged_keywords = list(dict.fromkeys([*(s for s in jd_skills if s in proj_skills), *tech_stack, *jd_skills[:3]]))[:6]
        if not merged_keywords:
            merged_keywords = [job_title]
        stack_phrase = "、".join(tech_stack[:4]) if tech_stack else "、".join(merged_keywords[:3])

        user_answers = [item["answer"] for item in qa_pairs if item.get("answer")]
        answer_snippet = "；".join(user_answers[:2])

        if mode == "factual":
            extra = f"补充实践细节：{answer_snippet}。" if answer_snippet else ""
            versions = [
                {
                    "style": "精简一页版",
                    "content": f"在「{proj_name}」中担任{role}，基于 {stack_phrase} 完成核心功能开发与联调，{raw_summary}{extra}",
                },
                {
                    "style": "技术深挖版",
                    "content": (
                        f"围绕「{proj_name}」项目需求，担任{role}，依托 {stack_phrase} 搭建业务处理流程。"
                        f"工作内容包括：{raw_summary}{extra}并完成关键边界输入校验与异常提示处理，保障基本功能稳定运行。"
                    ),
                },
                {
                    "style": "业务结果版",
                    "content": (
                        f"面向「{job_title}」相关应用场景，参与完成「{proj_name}」的原型开发与功能验证。"
                        f"{raw_summary}{extra}交付可运行的完整工程代码与文档说明。"
                    ),
                },
            ]
            warnings = [
                f"严谨写实档忠实保留了「{proj_name}」原有表述，面试前请梳理你亲手编写的核心模块调用链路，做到脱稿讲清输入与输出。",
                f"针对简历中列出的 {stack_phrase}，建议准备 1 个真实踩坑与调试案例作为面试追问支撑。",
            ]
        else:
            # professional 专业包装档：区分有补充回答 vs 零回答无数据兜底
            if answer_snippet:
                detail_clause = f"结合实践攻坚细节（{answer_snippet}），构建可复用的模块化处理链路与容错兜底机制"
            else:
                detail_clause = (
                    "聚焦真实工程痛点，构建“输入预处理 -> 核心业务推理/计算 -> 异常兜底与结果校验”完整工程闭环，"
                    "以全流程可用性标准与多场景边界覆盖消除潜在运行隐患（[可选补充：具体数值]）"
                )

            versions = [
                {
                    "style": "精简一页版",
                    "content": (
                        f"担任「{proj_name}」{role}，基于 {stack_phrase} 打造面向「{job_title}」场景的端到端应用；"
                        f"{detail_clause}，显著提升系统交付稳定性与工程可维护性。"
                    ),
                },
                {
                    "style": "技术深挖版",
                    "content": (
                        f"作为「{proj_name}」{role}，针对原有流程耦合度高、异常输入易中断等工程痛点，采用 {stack_phrase} "
                        f"设计分层解耦架构。在原有功能（{raw_summary}）基础上，{detail_clause}，"
                        "实现核心逻辑模块化封装、清晰接口契约与可追踪异常日志，确保复杂输入场景下系统鲁棒运行。"
                    ),
                },
                {
                    "style": "业务结果版",
                    "content": (
                        f"瞄准「{job_title}」业务落地诉求，主导推进「{proj_name}」从需求梳理到可运行交付的完整闭环。"
                        f"依托 {stack_phrase} 落地核心能力（{raw_summary}），并{detail_clause}，"
                        "有效降低人工重复操作成本，形成具备演示与二次扩展价值的工程原型。"
                    ),
                },
            ]
            warnings = [
                f"专业包装档强化了“分层解耦架构”与“完整工程闭环”等工程术语，面试官可能顺着「{proj_name}」追问具体目录划分与核心函数调用顺序，建议提前复盘源码结构。",
                f"文案重点突出了“异常兜底与边界处理”，建议提前准备 1~2 个你实际处理过的报错场景（如非法输入、空数据或外部接口失败）及对应代码位置。",
                f"若文案中包含 `[可选补充：具体数值]`，投递前可按真实自测结果替换，切勿在面试中临场口头编造未经验证的百分比。",
            ]

        return StarRewriteSchema.model_validate(
            {
                "polish_mode": mode,
                "versions": versions,
                "highlighted_keywords": merged_keywords,
                "interview_warnings": warnings,
            }
        )
