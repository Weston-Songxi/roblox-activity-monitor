import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.analytics import get_build_radar_analytics, get_overview_analytics, get_rblx_financials
from app.db import REPORTS_DIR, get_conn, utc_now_iso


def _fmt_wan(val: Optional[float]) -> str:
    if val is None:
        return "—"
    return f"{val / 10000:,.1f} 万"


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "—"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.2f}%"


def generate_weekly_report(force: bool = True) -> Dict[str, Any]:
    overview = get_overview_analytics(mode="last_week")
    if overview.get("empty"):
        return {"error": "暂无平台 CCU 数据，无法生成周报"}

    fin = get_rblx_financials()
    cw = overview["current_window"]
    pw = overview["prior_window"]
    k = overview["kpis"]
    conc = overview["concentration"]
    wf = overview["waterfall"]
    games = overview["games"]
    quote = fin["quote"]
    bridge = fin["qtd_bridge"]

    week_start = cw["start_date"]
    week_end = cw["end_date"]

    conn = get_conn()
    if not force:
        existing = conn.execute(
            "SELECT * FROM weekly_reports WHERE week_start = ?", (week_start,)
        ).fetchone()
        if existing:
            conn.close()
            return dict(existing)

    wow_avg = k.get("wow_avg_pct")
    wow_peak = k.get("wow_peak_pct")
    wow_wknd = k.get("wow_weekend_pct")
    sun_sat = k.get("sun_sat_ratio")

    if wow_avg is not None and wow_avg >= 3:
        tone = "显著走强"
    elif wow_avg is not None and wow_avg >= -1.5:
        tone = "高位韧性企稳"
    elif wow_avg is not None:
        tone = "环比季节性回落"
    else:
        tone = "正常运行"

    top_pos = wf["positive"][:3]
    top_pos_str = "、".join(
        f"*{g['name']}*（{_fmt_wan(g['delta'])}）" for g in top_pos
    ) or "暂无显著正向归因"

    top_peak_game = max(games[:20], key=lambda x: x.get("peak_curr") or 0) if games else None
    top_avg_game = games[0] if games else None

    md_lines: List[str] = [
        f"# Roblox 用户活跃度周报（{week_start} ~ {week_end}）",
        "",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}（UTC/云端时间） | 数据来源：RoMonitor Stats、Roblox 官方 API、Yahoo Finance",
        "",
        "## 一、核心结论（Executive Summary）",
        "",
        f"- **大盘定调（{tone}）**：上周（{week_start} 至 {week_end}，UTC）全平台周平均 CCU 为 **{_fmt_wan(k['curr_avg'])}**（环比 {_fmt_pct(wow_avg)}），周末峰值达 **{_fmt_wan(k['curr_peak'])}**（环比 {_fmt_pct(wow_peak)}）。",
        f"- **节奏与留存**：工作日日均 **{_fmt_wan(k['curr_weekday_avg'])}**（{_fmt_pct(k['wow_weekday_pct'])}），周末两日均量 **{_fmt_wan(k['curr_weekend_avg'])}**（{_fmt_pct(wow_wknd)}），周日/周六留存比 **{sun_sat if sun_sat is not None else '—'}%**（周日峰值 {_fmt_wan(k['curr_sun_peak'])}，环比 {_fmt_pct(k['wow_sun_peak_pct'])}）。",
        f"- **核心增量 Driver**：上周正向增量主要由 {top_pos_str} 拉动；全平台均值榜首为 **{top_avg_game['name'] if top_avg_game else '—'}**（7日均 {_fmt_wan(top_avg_game['avg_curr']) if top_avg_game else '—'}），单品峰值王为 **{top_peak_game['name'] if top_peak_game else '—'}**（峰值 {_fmt_wan(top_peak_game['peak_curr']) if top_peak_game else '—'}）。",
        f"- **二级市场与预期对照**：RBLX 最新收盘价 **${quote['price'] if quote['price'] else '—'}**（1周 {_fmt_pct(quote['ret_1w'])} / 1月 {_fmt_pct(quote['ret_1m'])} / QTD {_fmt_pct(quote['ret_qtd'])}）；Q4 2026 公司 Bookings 指引为 **${bridge['q4_guidance_low_m']/1000:.2f}B–${bridge['q4_guidance_high_m']/1000:.2f}B**，市场一致预期 **${bridge['q4_consensus_m']/1000:.2f}B**。" if bridge.get("q4_consensus_m") and bridge.get("q4_guidance_low_m") else f"- **二级市场对照**：RBLX 最新价 **${quote['price'] if quote['price'] else '—'}**。",
        "",
        "---",
        "",
        "## 二、平台级 CCU 核心指标（上周 vs 前一周）",
        "",
        "| 核心指标 | 上周 (" + f"{week_start}~{week_end}" + ") | 前一周 (" + f"{pw['start_date']}~{pw['end_date']}" + ") | 环比变化 (WoW) |",
        "| :--- | :---: | :---: | :---: |",
        f"| **周平均 CCU** | **{_fmt_wan(k['curr_avg'])}** | {_fmt_wan(k['prev_avg'])} | **{_fmt_pct(k['wow_avg_pct'])}** |",
        f"| **周末峰值 CCU** | **{_fmt_wan(k['curr_peak'])}** | {_fmt_wan(k['prev_peak'])} | **{_fmt_pct(k['wow_peak_pct'])}** |",
        f"| **工作日均值 (周一–周五)** | {_fmt_wan(k['curr_weekday_avg'])} | {_fmt_wan(k['prev_weekday_avg'])} | {_fmt_pct(k['wow_weekday_pct'])} |",
        f"| **周末两日均值 (周六–周日)** | **{_fmt_wan(k['curr_weekend_avg'])}** | {_fmt_wan(k['prev_weekend_avg'])} | **{_fmt_pct(k['wow_weekend_pct'])}** |",
        f"| **周日峰值 CCU** | {_fmt_wan(k['curr_sun_peak'])} | {_fmt_wan(k['prev_sun_peak'])} | {_fmt_pct(k['wow_sun_peak_pct'])} |",
        f"| **周日/周六均值留存比** | **{sun_sat}%** | {pw.get('sun_sat_ratio') or '—'}% | — |" if sun_sat is not None else "| **周日/周六均值留存比** | — | — | — |",
        "",
        "### 周内每日明细（UTC）",
        "",
        "| 日期 | 星期 | 日均 CCU | 日峰值 CCU | 前一周同日均值 |",
        "| :--- | :---: | :---: | :---: | :---: |",
    ]

    for idx, d in enumerate(cw["daily"]):
        prev_d = pw["daily"][idx] if idx < len(pw["daily"]) else {}
        md_lines.append(
            f"| {d['date']} | {d['weekday']} | {_fmt_wan(d['avg_ccu'])} | {_fmt_wan(d['peak_ccu'])} | {_fmt_wan(prev_d.get('avg_ccu'))} |"
        )

    md_lines.extend(
        [
            "",
            "---",
            "",
            "## 三、流量结构健康度与增量归因",
            "",
            f"- **头部集中度**：Top 10 体验合计占全平台均量 **{conc['top10_share_pct']}%**。",
        ]
    )
    for b in conc["buckets"]:
        md_lines.append(f"  - {b['label']}：{_fmt_wan(b['ccu'])}（占比 {b['share_pct']}%）")

    md_lines.extend(
        [
            "",
            "### Top 增量拉动 & 拖累体验（周均 CCU 变动）",
            "",
            "| 方向 | 体验名称 | 周均 CCU 变动 | 环比变化 |",
            "| :---: | :--- | :---: | :---: |",
        ]
    )
    for g in wf["positive"]:
        md_lines.append(f"| ▲ 拉动 | {g['name']} | +{_fmt_wan(g['delta'])} | {_fmt_pct(g['wow_pct'])} |")
    for g in wf["negative"]:
        md_lines.append(f"| ▼ 拖累 | {g['name']} | -{_fmt_wan(abs(g['delta']))} | {_fmt_pct(g['wow_pct'])} |")

    md_lines.extend(
        [
            "",
            "---",
            "",
            "## 四、头部体验龙虎榜（Top 15）",
            "",
            "| 排名 | 体验名称 | 类型 | 7日均 CCU | 环比 | 7日峰值 | 峰均比 | 畅销榜 | 标题活动标签 |",
            "| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        ]
    )
    for idx, g in enumerate(games[:15], start=1):
        tags = " / ".join(g["title_tags"]) if g["title_tags"] else "—"
        earn = f"#{g['top_earning_rank']}" if g["top_earning_rank"] else "—"
        p2a = f"{g['peak_to_avg']}x" if g["peak_to_avg"] else "—"
        md_lines.append(
            f"| #{idx} | {g['name']} | {g['archetype_label']} | {_fmt_wan(g['avg_curr'])} | {_fmt_pct(g['wow_pct'])} | {_fmt_wan(g['peak_curr'])} | {p2a} | {earn} | {tags} |"
        )

    md_lines.extend(
        [
            "",
            "---",
            "",
            "## 五、RBLX 股价与 Bookings 市场一致预期对照",
            "",
            f"- **NYSE: RBLX 最新价**：**${quote['price'] or '—'}**（日变动 {_fmt_pct(quote['day_change_pct'])} | 1周 {_fmt_pct(quote['ret_1w'])} | 1月 {_fmt_pct(quote['ret_1m'])} | QTD {_fmt_pct(quote['ret_qtd'])} | 52周区间 ${quote['low_52w'] or '—'}–${quote['high_52w'] or '—'}）",
            f"- **本地追踪 QTD 日均 CCU**：**{bridge['qtd_tracked_acu_m'] or '—'}M**（已入库 {bridge['qtd_days_count']} 天，持续自动沉淀）",
            "",
            "| 季度/财年 | 状态 | 实际 Bookings | 公司指引区间 | 市场一致预期 | YoY | DAU (M) | 备注 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        ]
    )
    for c in fin["consensus"]:
        act = f"${c['actual_bookings_m']:,.0f}M" if c["actual_bookings_m"] else "—"
        guid = (
            f"${c['guidance_low_m']:,.0f}–${c['guidance_high_m']:,.0f}M"
            if c["guidance_low_m"] and c["guidance_high_m"]
            else "—"
        )
        cons = f"${c['consensus_bookings_m']:,.0f}M" if c["consensus_bookings_m"] else "—"
        yoy = _fmt_pct(c["yoy_pct"])
        dau = f"{c['dau_m']:.0f}M" if c["dau_m"] else "—"
        md_lines.append(
            f"| {c['quarter']} | {c['status']} | {act} | {guid} | {cons} | {yoy} | {dau} | {c['notes'] or ''} |"
        )

    upcoming = [c for c in overview["catalysts"] if c["event_date"] >= week_end][:6]
    if upcoming:
        md_lines.extend(["", "---", "", "## 六、下周及近期催化日历", ""])
        for c in upcoming:
            md_lines.append(f"- **{c['event_date']} | {c['title']}**：{c['notes'] or ''}")

    br = get_build_radar_analytics()
    if not br.get("empty"):
        bk = br["kpis"]
        md_lines.extend(
            [
                "",
                "---",
                "",
                "## 七、Roblox Build 供给与转化漏斗高频监测",
                "",
                f"- **L1 全平台新建游戏速率**：最新完整日（{bk['latest_day']}）新建 **{bk['latest_new_universes']:,}** 款体验（较 11 月常态基准 {bk['nov_baseline']:,}/天 放大 **{bk['vs_baseline_mult']}x**；美国上线后均值 **{bk['post_us_avg_universes']:,}/天**）。",
                f"- **Build AI 指纹渗透率**：抽样识别占比 **{bk['latest_build_share_pct']}%**，估算单日由 Build 生成约 **{bk['latest_est_build']:,}** 款游戏。",
                f"- **L2/L3 留存与榜单新血**：Build 样本二次迭代率（>30m）为 **{bk['ai_iter_30m_pct']}%**，≥5 次访问破冰率为 **{bk['ai_visits_5_pct']}%**；官方 `Up-and-Coming` 新锐榜中近 30 天 / 90 天新游占比分别为 **{bk['upcoming_30d_pct']}% / {bk['upcoming_90d_pct']}%**，`Top Earning` 畅销榜近 90 天新游占比为 **{bk['earning_90d_pct']}%**。",
            ]
        )

    markdown_content = "\n".join(md_lines)
    file_name = f"{week_start}_to_{week_end}_roblox_ccu_weekly.md"
    file_path = REPORTS_DIR / file_name
    file_path.write_text(markdown_content, encoding="utf-8")

    summary_obj = {
        "week_start": week_start,
        "week_end": week_end,
        "tone": tone,
        "curr_avg": k["curr_avg"],
        "wow_avg_pct": k["wow_avg_pct"],
        "curr_peak": k["curr_peak"],
        "wow_peak_pct": k["wow_peak_pct"],
        "sun_sat_ratio": k["sun_sat_ratio"],
        "rblx_price": quote["price"],
    }

    now = utc_now_iso()
    conn.execute(
        """
        INSERT OR REPLACE INTO weekly_reports
        (week_start, week_end, generated_at, summary_json, markdown_content, file_path)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            week_start,
            week_end,
            now,
            json.dumps(summary_obj, ensure_ascii=False),
            markdown_content,
            str(file_path),
        ),
    )
    conn.commit()
    conn.close()

    return {
        "week_start": week_start,
        "week_end": week_end,
        "generated_at": now,
        "summary": summary_obj,
        "markdown_content": markdown_content,
        "file_path": str(file_path),
    }


def list_weekly_reports() -> List[Dict[str, Any]]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT week_start, week_end, generated_at, summary_json, markdown_content, file_path FROM weekly_reports ORDER BY week_start DESC"
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["summary"] = json.loads(d.pop("summary_json"))
        except Exception:
            d["summary"] = {}
        out.append(d)
    return out
