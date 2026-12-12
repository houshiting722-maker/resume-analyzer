"""Pydantic 结构化数据校验模型。

用于强制校验 DeepSeek 大语言模型返回的 JSON 输出格式，
保证字段类型、评分范围（0~100）合法，提升系统稳定性。
"""

from typing import List, Literal
from pydantic import BaseModel, Field, model_validator


class BasicInfo(BaseModel):
    """求职者基础信息（已脱敏）。"""

    name: str = Field(default="未提供", description="姓名或匿名标识")
    target_role: str = Field(default="未明确", description="求职意向")
    location: str = Field(default="未提供", description="意向城市或所在地区")
    years_of_experience: str = Field(default="应届/未提供", description="工作/实习年限")


class EducationItem(BaseModel):
    """单条教育经历。"""

    school: str = Field(default="未知院校", description="学校名称")
    major: str = Field(default="未知专业", description="专业名称")
    degree: str = Field(default="未知学历", description="学历层次")
    period: str = Field(default="", description="就读时间段")
    highlights: str = Field(default="", description="GPA、主修课程或荣誉")


class ProjectItem(BaseModel):
    """单条项目或实习经历。"""

    name: str = Field(default="未命名项目", description="项目/实习名称")
    role: str = Field(default="", description="担任角色")
    period: str = Field(default="", description="起止时间")
    tech_stack: List[str] = Field(default_factory=list, description="使用的技术栈")
    summary: str = Field(default="", description="核心职责与量化成果")


class ParsedResumeSchema(BaseModel):
    """第一阶段：大模型提取的结构化简历信息。"""

    basic_info: BasicInfo
    education: List[EducationItem]
    skills: List[str] = Field(description="专业技能关键词列表")
    projects: List[ProjectItem] = Field(description="项目与实习经历")
    awards_and_certs: List[str] = Field(description="获奖与证书")
    self_evaluation: str = Field(description="自我评价摘要")


class DimensionScores(BaseModel):
    """五维人岗匹配评分（0~100）。"""

    skill_match: float = Field(ge=0, le=100, description="专业技能匹配度")
    project_relevance: float = Field(ge=0, le=100, description="项目/实践契合度")
    education_fit: float = Field(ge=0, le=100, description="学历与专业匹配度")
    resume_expression: float = Field(ge=0, le=100, description="简历结构与量化表达")
    growth_potential: float = Field(ge=0, le=100, description="岗位胜任与成长潜力")


class SuggestionItem(BaseModel):
    """单条可执行优化建议。"""

    category: str = Field(default="综合优化", description="建议类别：技能补充/项目改写/排版表达等")
    priority: Literal["高", "中", "低"] = Field(default="中", description="优先级：高/中/低")
    issue: str = Field(default="", description="发现的问题")
    action: str = Field(default="", description="具体修改方案（建议遵循 STAR 法则）")


class MatchEvaluationSchema(BaseModel):
    """第二阶段：大模型生成的人岗匹配评价与建议。"""

    total_score: float = Field(ge=0, le=100, description="综合匹配得分")
    dim_scores: DimensionScores
    matched_skills: List[str] = Field(default_factory=list, description="已命中的岗位关键技能")
    missing_skills: List[str] = Field(default_factory=list, description="缺失或薄弱的岗位技能")
    strengths: List[str] = Field(default_factory=list, description="核心竞争优势")
    weaknesses: List[str] = Field(default_factory=list, description="主要短板与风险点")
    suggestions: List[SuggestionItem] = Field(default_factory=list, description="分优先级优化建议")
    evaluation_summary: str = Field(default="", description="总体匹配结论与求职策略建议")

    @model_validator(mode="after")
    def recompute_total_score(self) -> "MatchEvaluationSchema":
        """按五维权重强制重算综合得分，消除大模型算术幻觉。"""
        d = self.dim_scores
        self.total_score = round(
            d.skill_match * 0.30
            + d.project_relevance * 0.30
            + d.education_fit * 0.15
            + d.resume_expression * 0.15
            + d.growth_potential * 0.10,
            1,
        )
        return self


class InterviewQuestionItem(BaseModel):
    """单道定向面试押题。"""

    category: Literal["项目深挖", "短板防御", "岗位场景"] = Field(description="押题类型")
    target_anchor: str = Field(min_length=1, description="绑定简历中的具体项目名或缺失技能/短板")
    question: str = Field(min_length=1, description="面试官主问题")
    interviewer_intent: str = Field(min_length=1, description="面试官考察意图")
    answer_framework: str = Field(min_length=1, description="高情商/结构化答题框架")
    follow_up: str = Field(min_length=1, description="面试官可能的二次追问")


class InterviewPrepSchema(BaseModel):
    """基于简历短板的定向面试押题输出结构。"""

    overall_strategy: str = Field(min_length=1, description="针对这份简历的整体面试应对策略")
    questions: List[InterviewQuestionItem] = Field(
        min_length=4,
        max_length=8,
        description="4~8 道定向面试押题列表",
    )


class StarQuestionItem(BaseModel):
    """单条追问式 STAR 引导问题。"""

    dimension: Literal["背景与职责", "技术难点与方案", "量化结果与闭环"] = Field(description="追问维度")
    question: str = Field(min_length=1, description="接地气的具体引导问题")
    placeholder: str = Field(min_length=1, description="输入框示例提示，引导用户用大白话回答")


class StarQuestionsSchema(BaseModel):
    """第一步：AI 导师针对单段项目经历的诊断与引导追问。"""

    project_name: str = Field(min_length=1, description="项目名称")
    diagnosis: str = Field(min_length=1, description="一句话指出原项目描述最单薄的地方")
    questions: List[StarQuestionItem] = Field(
        min_length=2,
        max_length=3,
        description="2~3 个具体引导问题",
    )


class StarRewriteVersion(BaseModel):
    """单种风格的 STAR 改写版本。"""

    style: Literal["精简一页版", "技术深挖版", "业务结果版"] = Field(description="改写版本风格")
    content: str = Field(min_length=1, description="改写后的完整项目描述文案")


class StarRewriteSchema(BaseModel):
    """第二步：多版本 STAR 项目改写与面试防穿帮提示。"""

    polish_mode: Literal["factual", "professional"] = Field(description="润色档位")
    versions: List[StarRewriteVersion] = Field(
        min_length=3,
        max_length=3,
        description="固定 3 个改写版本（精简一页版/技术深挖版/业务结果版）",
    )
    highlighted_keywords: List[str] = Field(
        default_factory=list,
        description="本次改写自然融入的 JD 核心关键词",
    )
    interview_warnings: List[str] = Field(
        min_length=1,
        max_length=3,
        description="1~3 条面试防穿帮提示",
    )

