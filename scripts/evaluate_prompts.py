"""Prompt 对比实验与系统性能评估脚本。

用途（直接支撑实训报告第 4/8 章实验结果与性能评估）：
1. 读取 sample_data/sample_resumes.json 中的评测简历集；
2. 分别使用 `baseline`（简单 Zero-shot）与 `optimized`（Few-shot + Schema + 规则先验）策略运行分析；
3. 统计核心指标：
   - 标注技能提取精确率与召回率
   - 标注字段准确率（包含正确留空）
   - JSON 首次解析合法率（First-Try JSON Valid Rate）
   - 平均响应耗时（Latency ms）与 Token 消耗
4. 将逐条实验结果保存为 sample_data/eval_results.csv，并在终端打印汇总对比表。

用法：
    python scripts/evaluate_prompts.py              # 按 .env 中 LLM_MODE 运行（无 Key 自动走 mock）
    python scripts/evaluate_prompts.py --mode mock  # 强制本地离线演示
    python scripts/evaluate_prompts.py --mode deepseek  # 强制调用真实 DeepSeek API
"""

import argparse
import csv
import json
import sys
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app_pkg import DEFAULT_JOB_POSITIONS  # noqa: E402
from app_pkg.services.llm_service import DeepSeekAnalyzerService, LLMServiceError  # noqa: E402
from app_pkg.services.privacy_masker import mask_resume_privacy  # noqa: E402
from app_pkg.services.skill_matcher import compute_skill_overlap  # noqa: E402
from config import Config  # noqa: E402


def calc_field_accuracy(parsed: dict, expected: dict) -> float:
    """检查姓名、学校、项目名称和自我评价是否与人工标注对应。"""
    fields = {
        "name": [parsed["basic_info"]["name"]],
        "school": [item["school"] for item in parsed["education"]],
        "project_name": [item["name"] for item in parsed["projects"]],
        "self_evaluation": [parsed["self_evaluation"]],
    }
    checks = []
    for field, expected_value in expected.items():
        values = {value.strip().casefold() for value in fields[field]}
        if expected_value is None:
            checks.append(values <= {"", "未提供", "无"})
        else:
            checks.append(expected_value.casefold() in values)
    return round(100 * mean(checks), 1)


def calc_skill_metrics(extracted_skills: list, ground_truth: list) -> tuple:
    """按去重后的技能标签计算精确率、召回率，分母为零时标记为不适用。"""
    extracted = {skill.strip().casefold() for skill in extracted_skills if skill.strip()}
    expected = {skill.strip().casefold() for skill in ground_truth if skill.strip()}
    hits = len(extracted & expected)
    precision = round(100 * hits / len(extracted), 1) if extracted else None
    recall = round(100 * hits / len(expected), 1) if expected else None
    return precision, recall


def format_average(values: list) -> str:
    applicable = [value for value in values if value is not None]
    return f"{mean(applicable):.1f}%" if applicable else "不适用"


def score_to_level(score: float) -> str:
    """将综合得分映射为匹配等级（高 >=75、中 60~74.9、低 <60）。"""
    if score >= 75.0:
        return "高"
    if score >= 60.0:
        return "中"
    return "低"


def main():
    parser = argparse.ArgumentParser(description="智能简历分析系统 Prompt 评测脚本")
    parser.add_argument("--mode", choices=["auto", "mock", "deepseek"], default=Config.LLM_MODE)
    parser.add_argument("--strategies", nargs="+", choices=["baseline", "optimized"], default=["baseline", "optimized"])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    samples_path = ROOT / "sample_data" / "sample_resumes.json"
    samples = json.loads(samples_path.read_text(encoding="utf-8"))
    job_map = {j["title"]: j for j in DEFAULT_JOB_POSITIONS}

    service = DeepSeekAnalyzerService(
        api_key=Config.DEEPSEEK_API_KEY,
        base_url=Config.DEEPSEEK_BASE_URL,
        model=Config.DEEPSEEK_MODEL,
        mode=args.mode,
        timeout=Config.DEEPSEEK_TIMEOUT,
        max_retries=Config.DEEPSEEK_MAX_RETRIES,
    )
    effective_mode = service.resolve_effective_mode()
    print(f"评测运行模式：{effective_mode} | 模型：{service.model} | 样本数：{len(samples)}")
    if effective_mode == "mock":
        print("Mock 模式用于检查评测流程，两种策略使用同一套离线规则。")
    compute_skill_overlap("Python", "Python")  # 在计时前完成分词器初始化

    rows = []
    for strategy in args.strategies:
        latencies = []
        recalls = []
        precisions = []
        field_accuracies = []
        valid_first_try = 0
        level_hits = 0
        succeeded = 0
        failed = 0
        total_tokens = 0

        for sample in samples:
            job = job_map[sample["target_job_title"]]
            masked_text, mask_stats = mask_resume_privacy(sample["resume_text"])

            try:
                res = service.analyze_resume(
                    resume_text=masked_text,
                    job_title=job["title"],
                    jd_text=job["jd_text"],
                    preset_required_skills=job["required_skills"],
                    strategy=strategy,
                )
            except LLMServiceError as exc:
                failed += 1
                print(f"[WARN] 策略={strategy} 样本={sample['sample_id']} 执行失败：{exc}")
                rows.append(
                    {
                        "strategy": strategy,
                        "mode": effective_mode,
                        "model": service.model,
                        "sample_id": sample["sample_id"],
                        "job_title": job["title"],
                        "status": "failed",
                        "expected_level": sample["expected_level"],
                        "predicted_level": "",
                        "level_match": False,
                        "total_score": "",
                        "rule_overlap_rate": "",
                        "skill_recall_pct": "",
                        "skill_precision_pct": "",
                        "field_accuracy_pct": "",
                        "privacy_masked_count": mask_stats["total"],
                        "json_valid_first_try": False,
                        "latency_ms": "",
                        "tokens": 0,
                        "error": str(exc),
                    }
                )
                continue

            succeeded += 1
            parsed = res["parsed_resume"]
            ev = res["evaluation"]
            m = res["metrics"]

            field_accuracy = calc_field_accuracy(parsed, sample["ground_truth_fields"])
            precision, recall = calc_skill_metrics(parsed["skills"], sample["ground_truth_skills"])
            predicted_level = score_to_level(float(ev["total_score"]))
            level_match = predicted_level == sample["expected_level"]

            latencies.append(m["latency_ms"])
            recalls.append(recall)
            precisions.append(precision)
            field_accuracies.append(field_accuracy)
            if m["json_valid_first_try"]:
                valid_first_try += 1
            if level_match:
                level_hits += 1
            total_tokens += m["prompt_tokens"] + m["completion_tokens"]

            rows.append(
                {
                    "strategy": strategy,
                    "mode": m["llm_mode_used"],
                    "model": m["model_name"],
                    "sample_id": sample["sample_id"],
                    "job_title": job["title"],
                    "status": "ok",
                    "expected_level": sample["expected_level"],
                    "predicted_level": predicted_level,
                    "level_match": level_match,
                    "total_score": ev["total_score"],
                    "rule_overlap_rate": res["rule_match"]["overlap_rate"],
                    "skill_recall_pct": recall,
                    "skill_precision_pct": precision,
                    "field_accuracy_pct": field_accuracy,
                    "privacy_masked_count": mask_stats["total"],
                    "json_valid_first_try": m["json_valid_first_try"],
                    "latency_ms": m["latency_ms"],
                    "tokens": m["prompt_tokens"] + m["completion_tokens"],
                    "error": "",
                }
            )

        n = len(samples)
        avg_latency = f"{sum(latencies)/succeeded:.1f} ms" if succeeded else "不适用"
        level_hit_rate = f"{level_hits/n*100:.1f}% ({level_hits}/{n})" if n else "不适用"
        print(f"\n--- 策略 [{strategy}] 汇总指标 ---")
        print(f"  样本执行成功  ：{succeeded}/{n}（失败 {failed}）")
        print(f"  标注字段准确率：{format_average(field_accuracies)}")
        print(f"  技能提取精确率：{format_average(precisions)}")
        print(f"  技能提取召回率：{format_average(recalls)}")
        print(f"  等级命中率    ：{level_hit_rate}")
        print(f"  JSON首次合法率：{valid_first_try/n*100:.1f}%")
        print(f"  平均响应耗时  ：{avg_latency}")
        print(f"  总 Token 消耗 ：{total_tokens}")

    filename = "eval_results.csv" if effective_mode == "mock" else "eval_results_deepseek.csv"
    out_csv = args.output or ROOT / "sample_data" / filename
    with out_csv.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\n详细评测结果已导出至：{out_csv}")


if __name__ == "__main__":
    main()
