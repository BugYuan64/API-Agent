"""Markdown acceptance report renderer built strictly from persisted frozen evidence."""

from __future__ import annotations

import html
import json
from typing import Any

from api_agent.acceptance.schemas import TEST_CATEGORY_META

VERDICT_LABELS = {
    "passed": "通过 (PASS)",
    "failed": "不通过 (FAIL)",
    "insufficient_evidence": "证据不足 (INSUFFICIENT EVIDENCE)",
    "pending": "待裁定",
}

CELL_LABELS = {
    "passed": "通过",
    "failed": "失败",
    "insufficient_evidence": "证据不足",
    "not_configured": "未配置",
    "not_selected": "-",
}


def _esc(value: Any) -> str:
    text = html.escape(str(value if value is not None else ""), quote=False)
    return text.replace("|", "\\|").replace("\r", "").replace("\n", " ")


def render_acceptance_markdown(run: dict[str, Any]) -> str:
    """将已落盘的验收报告、覆盖矩阵、缺失证据与失败断言渲染为可归档 Markdown。"""
    verdict = VERDICT_LABELS.get(run.get("verdict", ""), str(run.get("verdict", "")))
    metrics = run.get("summary_metrics") or {}
    stop_txt = _esc(run.get("stop_reason") or "正常完成")
    env_name = _esc(run.get("environment_name"))
    env_ver = run.get("environment_version", 1)
    p_cnt = metrics.get("passed_assertions", 0)
    f_cnt = metrics.get("failed_assertions", 0)
    u_cnt = metrics.get("unknown_assertions", 0)
    pass_rate = metrics.get("pass_rate", 0)
    lines = [
        f"# 验收报告 · {_esc(run.get('name') or run.get('id'))}",
        "",
        "## 1. 验收裁定与冻结上下文",
        "",
        "| 字段 | 内容 |",
        "| --- | --- |",
        f"| 验收结论 | **{_esc(verdict)}** |",
        f"| 运行状态 | {_esc(run.get('status'))}（停止原因：{stop_txt}） |",
        f"| 目录版本 | v{run.get('catalog_version', 1)} |",
        f"| 运行环境 | {env_name}（v{env_ver}） |",
        f"| 执行引擎 | {_esc(run.get('engine', 'native'))} |",
        f"| 断言统计 | 通过 {p_cnt} / 失败 {f_cnt} / 未知 {u_cnt}（通过率 {pass_rate}%） |",
        f"| 缺失证据项 | {metrics.get('missing_evidence_count', 0)} |",
        f"| 总耗时 | {round(float(run.get('duration_ms') or 0), 1)} ms |",
        "",
    ]

    applied_skills = list(run.get("applied_skills") or [])
    if applied_skills:
        lines.extend(["## 1.1 本轮生效测试 Skill（系统 Skill / 项目 Skill）", ""])
        lines.append("| 类型 | 名称 | 摘要指纹 | 说明 |")
        lines.append("| --- | --- | --- | --- |")
        for sk in applied_skills:
            scope_txt = "系统 Skill" if sk.get("scope") == "system" else "项目 Skill"
            lines.append(
                f"| {scope_txt} | {_esc(sk.get('name'))} | `{_esc(sk.get('sha256'))}` "
                f"| {_esc(sk.get('description') or '-')} |"
            )
        lines.append("")

    url_summaries = list(run.get("url_summaries") or [])
    if url_summaries:
        lines.extend(["## 1.2 逐目标 URL 验收汇总", ""])
        lines.append("| 服务 | 节点 | 目标 URL | 结论 | 通过 | 失败 | 跳过 | 证据不足 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
        for item in url_summaries:
            raw_v = str(item.get("verdict") or "")
            u_verdict = VERDICT_LABELS.get(raw_v, raw_v or "-")
            lines.append(
                f"| {_esc(item.get('service_name'))} | {_esc(item.get('label'))} "
                f"| `{_esc(item.get('base_url'))}` | {_esc(u_verdict)} "
                f"| {item.get('passed', 0)} | {item.get('failed', 0)} "
                f"| {item.get('skipped', 0)} | {item.get('insufficient_evidence', 0)} |"
            )
        lines.append("")

    selected_cats = list(run.get("categories") or [])
    if selected_cats and run.get("coverage_matrix"):
        lines.extend(["## 2. 覆盖矩阵（接口 / 场景 × 测试类别）", ""])
        header = ["目标", *[TEST_CATEGORY_META.get(c, {}).get("label", c) for c in selected_cats]]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("| " + " | ".join("---" for _ in header) + " |")
        for row in run["coverage_matrix"]:
            cells = row.get("cells") or {}
            cols = [_esc(f"[{row.get('target_type')}] {row.get('label')}")]
            for cat in selected_cats:
                cell = cells.get(cat) or {}
                label = CELL_LABELS.get(cell.get("status", "not_selected"), str(cell.get("status")))
                if cell.get("failed"):
                    label = f"{label} ({cell['failed']} 失败)"
                elif cell.get("passed"):
                    label = f"{label} ({cell['passed']})"
                cols.append(_esc(label))
            lines.append("| " + " | ".join(cols) + " |")
        lines.append("")

    missing = run.get("missing_evidence") or []
    if missing:
        lines.extend(["## 3. 缺失证据与未配置项", ""])
        for item in missing:
            cat_label = TEST_CATEGORY_META.get(item.get("category", ""), {}).get(
                "label", item.get("category", "")
            )
            lines.append(
                f"- **[{_esc(cat_label)}]** `{_esc(item.get('target_key'))}`："
                f"{_esc(item.get('reason'))}"
            )
        lines.append("")

    failed_ev = [ev for ev in (run.get("evidence") or []) if ev.get("passed") is False]
    if failed_ev:
        lines.extend(["## 4. 失败断言证据明细", ""])
        lines.append(
            "| 证据 ID | 目标 URL | 轮次 | 类别 | 目标 | 用例（版本） | 断言 | 期望 | 实际 | 说明 |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for ev in failed_ev[:100]:
            cat_label = TEST_CATEGORY_META.get(ev.get("category", ""), {}).get(
                "label", ev.get("category", "")
            )
            exp_txt = json.dumps(ev.get("expected"), ensure_ascii=False)[:120]
            act_txt = (
                json.dumps(ev.get("actual"), ensure_ascii=False)[:120]
                if ev.get("actual_present")
                else "(未取到)"
            )
            ev_key = _esc(ev.get("evidence_key"))
            url_txt = _esc(ev.get("target_url") or "-")
            c_name = _esc(ev.get("case_name"))
            c_ver = ev.get("case_version", 1)
            lines.append(
                f"| `{ev_key}` | `{url_txt}` | R{ev.get('round_index')} | {_esc(cat_label)} "
                f"| `{_esc(ev.get('target_key'))}` | {c_name} (v{c_ver}) "
                f"| `{_esc(ev.get('kind'))} {_esc(ev.get('pointer'))}` | `{_esc(exp_txt)}` "
                f"| `{_esc(act_txt)}` | {_esc(ev.get('message'))} |"
            )
        lines.append("")

    rounds = run.get("rounds") or []
    if rounds:
        lines.extend(["## 5. 执行轮次轨迹", ""])
        for rnd in rounds:
            dur = round(float(rnd.get("duration_ms") or 0), 1)
            lines.append(
                f"- **Round {rnd.get('round_index')} ({_esc(rnd.get('kind'))})** · "
                f"状态 `{_esc(rnd.get('status'))}` · 耗时 {dur} ms"
            )
            if rnd.get("trigger_reason"):
                lines.append(f"  - 触发原因：{_esc(rnd['trigger_reason'])}")
            if rnd.get("target_expectation"):
                lines.append(f"  - 验证目标：{_esc(rnd['target_expectation'])}")
        lines.append("")

    perf = run.get("performance_report")
    if isinstance(perf, dict) and perf.get("tiers"):
        lines.extend(["## 6. 性能压测与首访表现", ""])
        lines.append(f"- 实测最高达标并发档位：**{perf.get('highest_passing_tier') or '未达标'}**")
        lines.append("")
        lines.append(
            "| 并发档位 | 请求数 | RPS | P50 (ms) | P95 (ms) | "
            "P99 (ms) | 错误率 | 稳态漂移 | 结论 |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for tier in perf["tiers"]:
            err_pct = round(float(tier.get("error_rate") or 0) * 100, 2)
            lines.append(
                f"| {tier.get('concurrency')} | {tier.get('total_requests')} | {tier.get('rps')} "
                f"| {tier.get('p50_ms')} | {tier.get('p95_ms')} | {tier.get('p99_ms')} "
                f"| {err_pct}% | {tier.get('steady_state_drift')}x "
                f"| {'达标' if tier.get('passed') else '未达标'} |"
            )
        lines.append("")

    sec = run.get("security_report")
    if isinstance(sec, dict) and sec.get("rules"):
        lines.extend(["## 7. 安全防护回归规则清单", ""])
        for rule in sec["rules"]:
            loc = f" (`{rule['file']}:{rule['line']}`)" if rule.get("file") else ""
            lines.append(
                f"- [{_esc(rule.get('status'))}] **{_esc(rule.get('rule_name'))}**"
                f"{loc}：{_esc(rule.get('detail'))}"
            )
        lines.append("")

    commentary = run.get("commentary")
    if isinstance(commentary, dict) and commentary.get("overview"):
        lines.extend(["## 8. Agent 证据解读与建议", "", commentary["overview"], ""])
        for rec in commentary.get("recommendations") or []:
            lines.append(f"- {_esc(rec)}")
        lines.append("")

    return "\n".join(lines)
