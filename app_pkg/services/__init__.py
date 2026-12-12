"""核心业务服务子包。

包含：
- document_parser : PDF / Word / TXT 简历文本提取与清洗
- privacy_masker  : 个人隐私信息（PII）正则脱敏与统计
- skill_matcher   : 基于词典与分词的硬技能匹配度计算
- prompts         : 两阶段 Prompt 工程模板（支持 optimized / baseline 对比）
- llm_service     : DeepSeek API 调用、JSON 校验、容错重试与离线 Mock
"""
