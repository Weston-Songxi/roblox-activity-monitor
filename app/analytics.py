from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.collector import extract_title_tags
from app.db import get_conn


def _parse_ts(ts: str) -> datetime:
    return datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)


def get_last_complete_week_bounds(ref_utc: Optional[datetime] = None) -> Tuple[str, str, str, str]:
    now = ref_utc or datetime.now(timezone.utc)
    days_since_monday = now.weekday()
    this_monday = (now - timedelta(days=days_since_monday)).replace(hour=0, minute=0, second=0, microsecond=0)
    curr_start_dt = this_monday - timedelta(days=7)
    curr_end_dt = this_monday - timedelta(days=1)
    prev_start_dt = curr_start_dt - timedelta(days=7)
    prev_end_dt = curr_start_dt - timedelta(days=1)
    return (
        curr_start_dt.strftime("%Y-%m-%d"),
        curr_end_dt.strftime("%Y-%m-%d"),
        prev_start_dt.strftime("%Y-%m-%d"),
        prev_end_dt.strftime("%Y-%m-%d"),
    )


def _safe_pct(curr: Optional[float], prev: Optional[float]) -> Optional[float]:
    if curr is None or prev is None or prev == 0:
        return None
    return round(((curr - prev) / prev) * 100.0, 2)


def _summarize_platform_window(rows: List[Dict[str, Any]], start_date: str, end_date: str) -> Dict[str, Any]:
    s_ts = f"{start_date} 00:00:00"
    e_ts = f"{end_date} 23:59:59"
    pts = [r for r in rows if s_ts <= r["ts"] <= e_ts and r["ccu"] > 0]
    if not pts:
        return {
            "start_date": start_date,
            "end_date": end_date,
            "points": 0,
            "avg_ccu": None,
            "peak_ccu": None,
            "peak_ts": None,
            "weekday_avg": None,
            "weekend_avg": None,
            "sat_avg": None,
            "sun_avg": None,
            "sat_peak": None,
            "sun_peak": None,
            "sun_sat_ratio": None,
            "daily": [],
        }

    avg_ccu = round(sum(p["ccu"] for p in pts) / len(pts))
    peak_pt = max(pts, key=lambda x: x["ccu"])

    by_day: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for p in pts:
        by_day[p["ts"][:10]].append(p)

    daily = []
    weekday_vals = []
    weekend_vals = []
    sat_vals = []
    sun_vals = []

    d_cur = datetime.strptime(start_date, "%Y-%m-%d")
    d_end = datetime.strptime(end_date, "%Y-%m-%d")
    weekday_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

    while d_cur <= d_end:
        ds = d_cur.strftime("%Y-%m-%d")
        wd = d_cur.weekday()
        dpts = by_day.get(ds, [])
        if dpts:
            d_avg = round(sum(x["ccu"] for x in dpts) / len(dpts))
            d_peak_pt = max(dpts, key=lambda x: x["ccu"])
            d_min_pt = min(dpts, key=lambda x: x["ccu"])
            vals = [x["ccu"] for x in dpts]
            if wd < 5:
                weekday_vals.extend(vals)
            else:
                weekend_vals.extend(vals)
            if wd == 5:
                sat_vals.extend(vals)
            elif wd == 6:
                sun_vals.extend(vals)
            daily.append(
                {
                    "date": ds,
                    "weekday": weekday_names[wd],
                    "weekday_idx": wd,
                    "avg_ccu": d_avg,
                    "peak_ccu": d_peak_pt["ccu"],
                    "peak_ts": d_peak_pt["ts"],
                    "min_ccu": d_min_pt["ccu"],
                    "points": len(dpts),
                }
            )
        else:
            daily.append(
                {
                    "date": ds,
                    "weekday": weekday_names[wd],
                    "weekday_idx": wd,
                    "avg_ccu": None,
                    "peak_ccu": None,
                    "peak_ts": None,
                    "min_ccu": None,
                    "points": 0,
                }
            )
        d_cur += timedelta(days=1)

    sat_avg = round(sum(sat_vals) / len(sat_vals)) if sat_vals else None
    sun_avg = round(sum(sun_vals) / len(sun_vals)) if sun_vals else None
    sat_peak = max(sat_vals) if sat_vals else None
    sun_peak = max(sun_vals) if sun_vals else None

    return {
        "start_date": start_date,
        "end_date": end_date,
        "points": len(pts),
        "avg_ccu": avg_ccu,
        "peak_ccu": peak_pt["ccu"],
        "peak_ts": peak_pt["ts"],
        "weekday_avg": round(sum(weekday_vals) / len(weekday_vals)) if weekday_vals else None,
        "weekend_avg": round(sum(weekend_vals) / len(weekend_vals)) if weekend_vals else None,
        "sat_avg": sat_avg,
        "sun_avg": sun_avg,
        "sat_peak": sat_peak,
        "sun_peak": sun_peak,
        "sun_sat_ratio": round((sun_avg / sat_avg) * 100.0, 1) if sat_avg and sun_avg else None,
        "daily": daily,
    }


def get_overview_analytics(mode: str = "last_week") -> Dict[str, Any]:
    conn = get_conn()
    all_plat = [
        dict(r)
        for r in conn.execute("SELECT ts, ccu FROM platform_ccu ORDER BY ts ASC").fetchall()
    ]
    games_rows = [dict(r) for r in conn.execute("SELECT * FROM games").fetchall()]
    catalysts = [
        dict(r)
        for r in conn.execute("SELECT * FROM catalyst_calendar ORDER BY event_date ASC").fetchall()
    ]
    raw_events = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM game_events ORDER BY detected_at DESC LIMIT 30"
        ).fetchall()
    ]
    sync_logs = [
        dict(r)
        for r in conn.execute("SELECT * FROM sync_log ORDER BY id DESC LIMIT 10").fetchall()
    ]
    yearly_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT day, avg_ccu, peak_ccu, min_ccu, points, source FROM platform_daily_1y ORDER BY day ASC"
        ).fetchall()
    ]
    quarterly_3y = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM quarterly_official_history ORDER BY sort_order ASC"
        ).fetchall()
    ]
    rt_meta = {
        r["key"]: r["value"]
        for r in conn.execute(
            "SELECT key, value FROM rblx_meta WHERE key IN ('rotrends_ath_ccu', 'rotrends_ath_ts', 'rotrends_latest_ccu')"
        ).fetchall()
    }

    if not all_plat:
        conn.close()
        return {"empty": True, "message": "暂无数据，请先点击同步数据。"}

    latest_pt = all_plat[-1]
    latest_dt = _parse_ts(latest_pt["ts"])

    if mode == "rolling_7d":
        curr_end_dt = latest_dt
        curr_start_dt = latest_dt - timedelta(days=6)
        prev_end_dt = curr_start_dt - timedelta(days=1)
        prev_start_dt = prev_end_dt - timedelta(days=6)
        c_start = curr_start_dt.strftime("%Y-%m-%d")
        c_end = curr_end_dt.strftime("%Y-%m-%d")
        p_start = prev_start_dt.strftime("%Y-%m-%d")
        p_end = prev_end_dt.strftime("%Y-%m-%d")
    else:
        c_start, c_end, p_start, p_end = get_last_complete_week_bounds(latest_dt)

    curr_sum = _summarize_platform_window(all_plat, c_start, c_end)
    prev_sum = _summarize_platform_window(all_plat, p_start, p_end)

    q_month = ((latest_dt.month - 1) // 3) * 3 + 1
    qtd_start = f"{latest_dt.year}-{q_month:02d}-01 00:00:00"
    qtd_pts = [p for p in all_plat if p["ts"] >= qtd_start and p["ccu"] > 0]
    qtd_avg = round(sum(p["ccu"] for p in qtd_pts) / len(qtd_pts)) if qtd_pts else None
    qtd_days = len({p["ts"][:10] for p in qtd_pts})

    spark_cutoff = (latest_dt - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    spark_24h = [p["ccu"] for p in all_plat if p["ts"] >= spark_cutoff]

    def build_slot_map(start_d: str, end_d: str) -> Dict[int, int]:
        base = datetime.strptime(start_d, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        s_ts = f"{start_d} 00:00:00"
        e_ts = f"{end_d} 23:59:59"
        out = {}
        for p in all_plat:
            if s_ts <= p["ts"] <= e_ts:
                dt = _parse_ts(p["ts"])
                slot = int((dt - base).total_seconds() // 1800)
                if 0 <= slot < 336:
                    out[slot] = p["ccu"]
        return out

    curr_slots = build_slot_map(c_start, c_end)
    prev_slots = build_slot_map(p_start, p_end)
    weekday_short = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    base_curr_dt = datetime.strptime(c_start, "%Y-%m-%d")

    overlay_labels = []
    overlay_curr = []
    overlay_prev = []
    for slot in range(336):
        day_off = slot // 48
        half_hr = slot % 48
        hh = half_hr // 2
        mm = 30 if (half_hr % 2) else 0
        d_obj = base_curr_dt + timedelta(days=day_off)
        label = f"{weekday_short[d_obj.weekday()]} {hh:02d}:{mm:02d}"
        overlay_labels.append(label)
        overlay_curr.append(curr_slots.get(slot))
        overlay_prev.append(prev_slots.get(slot))

    timeline_cutoff = (latest_dt - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
    timeline_pts = [p for p in all_plat if p["ts"] >= timeline_cutoff]

    daily_all_map: Dict[str, List[int]] = defaultdict(list)
    for p in all_plat:
        daily_all_map[p["ts"][:10]].append(p["ccu"])
    daily_history = [
        {
            "date": d,
            "avg_ccu": round(sum(vs) / len(vs)),
            "peak_ccu": max(vs),
            "points": len(vs),
        }
        for d, vs in sorted(daily_all_map.items())
    ]

    c_start_ts, c_end_ts = f"{c_start} 00:00:00", f"{c_end} 23:59:59"
    p_start_ts, p_end_ts = f"{p_start} 00:00:00", f"{p_end} 23:59:59"

    game_hist_rows = conn.execute(
        """
        SELECT universe_id, ts, ccu FROM game_ccu
        WHERE ts >= ? AND ts <= ?
        ORDER BY universe_id, ts ASC
        """,
        (p_start_ts, max(c_end_ts, latest_pt["ts"])),
    ).fetchall()
    conn.close()

    curr_game_pts: Dict[int, List[Tuple[str, int]]] = defaultdict(list)
    prev_game_pts: Dict[int, List[Tuple[str, int]]] = defaultdict(list)
    for r in game_hist_rows:
        uid = int(r["universe_id"])
        ts = r["ts"]
        val = int(r["ccu"])
        if c_start_ts <= ts <= c_end_ts:
            curr_game_pts[uid].append((ts, val))
        elif p_start_ts <= ts <= p_end_ts:
            prev_game_pts[uid].append((ts, val))

    sat_dates = {d["date"] for d in curr_sum["daily"] if d["weekday_idx"] == 5}
    sun_dates = {d["date"] for d in curr_sum["daily"] if d["weekday_idx"] == 6}

    enriched_games: List[Dict[str, Any]] = []
    for g in games_rows:
        uid = int(g["universe_id"])
        cpts = curr_game_pts.get(uid, [])
        ppts = prev_game_pts.get(uid, [])

        avg_curr = round(sum(v for _, v in cpts) / len(cpts)) if cpts else None
        avg_prev = round(sum(v for _, v in ppts) / len(ppts)) if ppts else None
        peak_curr_pair = max(cpts, key=lambda x: x[1]) if cpts else None
        peak_curr = peak_curr_pair[1] if peak_curr_pair else None
        peak_curr_ts = peak_curr_pair[0] if peak_curr_pair else None

        peak_ratio = round(peak_curr / avg_curr, 2) if (peak_curr and avg_curr and avg_curr > 0) else None
        wow_pct = _safe_pct(avg_curr, avg_prev) if (avg_curr is not None and avg_prev and avg_prev >= 1000) else None
        wow_delta = (avg_curr - avg_prev) if (avg_curr is not None and avg_prev is not None) else None

        sat_v = [v for ts, v in cpts if ts[:10] in sat_dates]
        sun_v = [v for ts, v in cpts if ts[:10] in sun_dates]
        sat_a = round(sum(sat_v) / len(sat_v)) if sat_v else None
        sun_a = round(sum(sun_v) / len(sun_v)) if sun_v else None
        sun_sat = round((sun_a / sat_a) * 100.0, 1) if (sat_a and sun_a and sat_a > 0) else None

        archetype = "steady"
        archetype_label = "稳健型"
        if peak_ratio is not None and peak_ratio >= 6.0 and (peak_curr or 0) >= 150000:
            archetype = "spike"
            archetype_label = "脉冲型"
        elif (wow_pct is not None and wow_pct >= 45.0 and (avg_curr or 0) >= 20000) or (
            g["up_coming_rank"] is not None and g["up_coming_rank"] <= 15 and (g["playing"] or 0) >= 30000
        ):
            archetype = "breakout"
            archetype_label = "黑马飙升"
        elif (avg_curr or 0) >= 100000 and (peak_ratio is None or peak_ratio < 4.5):
            archetype = "evergreen"
            archetype_label = "长青核心"

        earn_delta = None
        if g["top_earning_rank"] is not None and g["prev_top_earning_rank"] is not None:
            earn_delta = g["prev_top_earning_rank"] - g["top_earning_rank"]

        enriched_games.append(
            {
                "universe_id": uid,
                "root_place_id": g["root_place_id"],
                "name": g["name"],
                "prev_name": g["prev_name"],
                "creator_name": g["creator_name"] or "",
                "genre": g["genre"] or "",
                "playing": int(g["playing"] or 0),
                "visits": int(g["visits"] or 0),
                "updated_at": g["updated_at"] or "",
                "top_playing_rank": g["top_playing_rank"],
                "top_earning_rank": g["top_earning_rank"],
                "earning_rank_delta": earn_delta,
                "up_coming_rank": g["up_coming_rank"],
                "trending_rank": g["trending_rank"],
                "is_watchlist": bool(g["is_watchlist"]),
                "avg_curr": avg_curr,
                "avg_prev": avg_prev,
                "wow_pct": wow_pct,
                "wow_delta": wow_delta,
                "peak_curr": peak_curr,
                "peak_curr_ts": peak_curr_ts,
                "peak_to_avg": peak_ratio,
                "sun_sat_ratio": sun_sat,
                "archetype": archetype,
                "archetype_label": archetype_label,
                "title_tags": extract_title_tags(g["name"]),
            }
        )

    enriched_games.sort(
        key=lambda x: (x["avg_curr"] if x["avg_curr"] is not None else -1, x["playing"]),
        reverse=True,
    )

    games_with_avg = [g for g in enriched_games if g["avg_curr"] is not None and g["avg_curr"] > 0]
    plat_avg = curr_sum["avg_ccu"] or 1
    top1_sum = sum(g["avg_curr"] for g in games_with_avg[:1])
    top2_10_sum = sum(g["avg_curr"] for g in games_with_avg[1:10])
    top11_35_sum = sum(g["avg_curr"] for g in games_with_avg[10:35])
    tracked_top35 = top1_sum + top2_10_sum + top11_35_sum
    long_tail = max(0, plat_avg - tracked_top35)

    concentration = {
        "platform_avg": plat_avg,
        "buckets": [
            {"label": f"Top 1 ({games_with_avg[0]['name'][:18]})" if games_with_avg else "Top 1", "ccu": top1_sum, "share_pct": round(top1_sum / plat_avg * 100, 2)},
            {"label": "Top 2–10", "ccu": top2_10_sum, "share_pct": round(top2_10_sum / plat_avg * 100, 2)},
            {"label": "Top 11–35", "ccu": top11_35_sum, "share_pct": round(top11_35_sum / plat_avg * 100, 2)},
            {"label": "其他长尾体验", "ccu": long_tail, "share_pct": round(long_tail / plat_avg * 100, 2)},
        ],
        "top10_share_pct": round((top1_sum + top2_10_sum) / plat_avg * 100, 2),
    }

    delta_games = [g for g in enriched_games if g["wow_delta"] is not None]
    pos_contrib = sorted([g for g in delta_games if g["wow_delta"] > 0], key=lambda x: x["wow_delta"], reverse=True)[:5]
    neg_contrib = sorted([g for g in delta_games if g["wow_delta"] < 0], key=lambda x: x["wow_delta"])[:4]
    total_plat_delta = (curr_sum["avg_ccu"] - prev_sum["avg_ccu"]) if (curr_sum["avg_ccu"] and prev_sum["avg_ccu"]) else 0
    explained_delta = sum(g["wow_delta"] for g in pos_contrib) + sum(g["wow_delta"] for g in neg_contrib)
    other_delta = total_plat_delta - explained_delta

    waterfall = {
        "platform_delta": total_plat_delta,
        "positive": [{"name": g["name"], "universe_id": g["universe_id"], "delta": g["wow_delta"], "wow_pct": g["wow_pct"]} for g in pos_contrib],
        "negative": [{"name": g["name"], "universe_id": g["universe_id"], "delta": g["wow_delta"], "wow_pct": g["wow_pct"]} for g in neg_contrib],
        "other_delta": other_delta,
    }

    computed_alerts: List[Dict[str, Any]] = []
    for g in enriched_games[:35]:
        if (g["peak_curr"] or 0) >= 1_000_000:
            computed_alerts.append(
                {
                    "type": "mega_peak",
                    "badge": "百万峰值",
                    "universe_id": g["universe_id"],
                    "title": f"{g['name']} 峰值突破 {g['peak_curr']/10000:.1f} 万",
                    "detail": f"7日均量 {((g['avg_curr'] or 0)/10000):.1f} 万 | 峰均比 {g['peak_to_avg']}x | 畅销榜 #{g['top_earning_rank'] or '-'}",
                    "ts": g["peak_curr_ts"] or latest_pt["ts"],
                }
            )
        elif g["archetype"] == "breakout":
            wow_txt = f"+{g['wow_pct']}%" if g["wow_pct"] is not None else "新上榜"
            computed_alerts.append(
                {
                    "type": "breakout",
                    "badge": "黑马飙升",
                    "universe_id": g["universe_id"],
                    "title": f"{g['name']} 强势崛起",
                    "detail": f"实时 {g['playing']/10000:.1f} 万 | 7日峰值 {((g['peak_curr'] or 0)/10000):.1f} 万 | WoW {wow_txt} | Up-and-Coming #{g['up_coming_rank'] or '-'}",
                    "ts": g["peak_curr_ts"] or latest_pt["ts"],
                }
            )
        if g["title_tags"] and (g["avg_curr"] or 0) >= 60000:
            computed_alerts.append(
                {
                    "type": "title_tag",
                    "badge": "版本/活动标签",
                    "universe_id": g["universe_id"],
                    "title": f"{g['name']}",
                    "detail": f"侦测到活动标签 {' / '.join(g['title_tags'])} | 7日均 {g['avg_curr']/10000:.1f} 万 | 实时 {g['playing']/10000:.1f} 万",
                    "ts": g["updated_at"][:19].replace("T", " ") if g["updated_at"] else latest_pt["ts"],
                }
            )

    for ev in raw_events[:10]:
        computed_alerts.insert(
            0,
            {
                "type": ev["event_type"],
                "badge": "标题变动" if ev["event_type"] == "title_change" else "畅销飙升",
                "universe_id": ev["universe_id"],
                "title": ev["title"],
                "detail": ev["detail"],
                "ts": ev["detected_at"],
            },
        )

    def lookup_official_acu(day_str: str) -> Optional[int]:
        for q in quarterly_3y:
            if q["start_date"] <= day_str <= q["end_date"] and q["official_acu_m"] is not None:
                return int(round(q["official_acu_m"] * 1_000_000))
        return None

    rt_by_day: Dict[str, Dict[str, Any]] = {}
    avgs_buf: List[int] = []
    for r in yearly_rows:
        avg_v = int(r["avg_ccu"])
        avgs_buf.append(avg_v)
        w7 = avgs_buf[-7:]
        w28 = avgs_buf[-28:]
        rt_by_day[r["day"]] = {
            "avg_ccu": avg_v,
            "peak_ccu": int(r["peak_ccu"]),
            "min_ccu": int(r["min_ccu"]),
            "ma7": round(sum(w7) / len(w7)),
            "ma28": round(sum(w28) / len(w28)) if len(w28) >= 7 else None,
        }

    end_day_dt = datetime.strptime(yearly_rows[-1]["day"], "%Y-%m-%d") if yearly_rows else latest_dt.replace(tzinfo=None)
    start_3y_dt = (end_day_dt - timedelta(days=365 * 3)).replace(day=1)
    yearly_series: List[Dict[str, Any]] = []
    cur_d = start_3y_dt
    while cur_d <= end_day_dt:
        ds = cur_d.strftime("%Y-%m-%d")
        rt_item = rt_by_day.get(ds)
        yearly_series.append(
            {
                "date": ds,
                "avg_ccu": rt_item["avg_ccu"] if rt_item else None,
                "peak_ccu": rt_item["peak_ccu"] if rt_item else None,
                "min_ccu": rt_item["min_ccu"] if rt_item else None,
                "ma7": rt_item["ma7"] if rt_item else None,
                "ma28": rt_item["ma28"] if rt_item else None,
                "official_acu": lookup_official_acu(ds),
            }
        )
        cur_d += timedelta(days=1)

    rt_only_series = [x for x in yearly_series if x["avg_ccu"] is not None]
    last_365 = rt_only_series[-365:] if rt_only_series else []
    avg_1y = round(sum(x["avg_ccu"] for x in last_365) / len(last_365)) if last_365 else None
    peak_1y_item = max(last_365, key=lambda x: x["peak_ccu"]) if last_365 else None
    low_1y_item = min(last_365, key=lambda x: x["avg_ccu"]) if last_365 else None
    latest_ma7 = rt_only_series[-1]["ma7"] if rt_only_series else None

    qtd_prefix_day = f"{latest_dt.year}-{q_month:02d}-01"
    qtd_1y_items = [x for x in rt_only_series if x["date"] >= qtd_prefix_day]
    qtd_full_avg = round(sum(x["avg_ccu"] for x in qtd_1y_items) / len(qtd_1y_items)) if qtd_1y_items else None

    q_first = quarterly_3y[0] if quarterly_3y else None
    q_latest_act = next((q for q in reversed(quarterly_3y) if q["status"] == "actual"), None)
    acu_3y_growth_pct = (
        _safe_pct(q_latest_act["official_acu_m"], q_first["official_acu_m"])
        if (q_first and q_latest_act)
        else None
    )

    yearly_payload = {
        "source": "RoTrends 日度 (2024.10起) + Roblox SEC 财报季度隐含 ACU (2023 Q4起)",
        "series": yearly_series,
        "quarterly_3y": quarterly_3y,
        "summary": {
            "days_total": len(yearly_series),
            "daily_days_total": len(rt_only_series),
            "daily_first_day": rt_only_series[0]["date"] if rt_only_series else None,
            "first_day": yearly_series[0]["date"] if yearly_series else None,
            "last_day": yearly_series[-1]["date"] if yearly_series else None,
            "avg_1y": avg_1y,
            "peak_1y": peak_1y_item["peak_ccu"] if peak_1y_item else None,
            "peak_1y_day": peak_1y_item["date"] if peak_1y_item else None,
            "low_1y": low_1y_item["avg_ccu"] if low_1y_item else None,
            "low_1y_day": low_1y_item["date"] if low_1y_item else None,
            "latest_ma7": latest_ma7,
            "vs_1y_avg_pct": _safe_pct(latest_ma7, avg_1y),
            "qtd_full_avg": qtd_full_avg,
            "qtd_full_days": len(qtd_1y_items),
            "ath_ccu": int(rt_meta["rotrends_ath_ccu"]) if rt_meta.get("rotrends_ath_ccu") else None,
            "ath_ts": rt_meta.get("rotrends_ath_ts", "")[:10],
            "acu_3y_from": q_first["official_acu_m"] if q_first else None,
            "acu_3y_to": q_latest_act["official_acu_m"] if q_latest_act else None,
            "acu_3y_growth_pct": acu_3y_growth_pct,
        },
    }

    return {
        "empty": False,
        "mode": mode,
        "latest_ts": latest_pt["ts"],
        "latest_ccu": latest_pt["ccu"],
        "spark_24h": spark_24h,
        "kpis": {
            "live_ccu": latest_pt["ccu"],
            "curr_avg": curr_sum["avg_ccu"],
            "prev_avg": prev_sum["avg_ccu"],
            "wow_avg_pct": _safe_pct(curr_sum["avg_ccu"], prev_sum["avg_ccu"]),
            "curr_peak": curr_sum["peak_ccu"],
            "curr_peak_ts": curr_sum["peak_ts"],
            "prev_peak": prev_sum["peak_ccu"],
            "wow_peak_pct": _safe_pct(curr_sum["peak_ccu"], prev_sum["peak_ccu"]),
            "curr_weekday_avg": curr_sum["weekday_avg"],
            "prev_weekday_avg": prev_sum["weekday_avg"],
            "wow_weekday_pct": _safe_pct(curr_sum["weekday_avg"], prev_sum["weekday_avg"]),
            "curr_weekend_avg": curr_sum["weekend_avg"],
            "prev_weekend_avg": prev_sum["weekend_avg"],
            "wow_weekend_pct": _safe_pct(curr_sum["weekend_avg"], prev_sum["weekend_avg"]),
            "curr_sun_peak": curr_sum["sun_peak"],
            "prev_sun_peak": prev_sum["sun_peak"],
            "wow_sun_peak_pct": _safe_pct(curr_sum["sun_peak"], prev_sum["sun_peak"]),
            "sun_sat_ratio": curr_sum["sun_sat_ratio"],
            "qtd_avg": qtd_avg,
            "qtd_days_tracked": qtd_days,
        },
        "current_window": curr_sum,
        "prior_window": prev_sum,
        "overlay": {
            "labels": overlay_labels,
            "curr": overlay_curr,
            "prev": overlay_prev,
            "curr_range": f"{c_start} ~ {c_end}",
            "prev_range": f"{p_start} ~ {p_end}",
        },
        "timeline": timeline_pts,
        "daily_history": daily_history,
        "yearly": yearly_payload,
        "concentration": concentration,
        "waterfall": waterfall,
        "games": enriched_games[:60],
        "alerts": computed_alerts[:18],
        "catalysts": catalysts,
        "sync_logs": sync_logs[:5],
    }


def get_game_detail(universe_id: int) -> Dict[str, Any]:
    conn = get_conn()
    game = conn.execute("SELECT * FROM games WHERE universe_id = ?", (universe_id,)).fetchone()
    if not game:
        conn.close()
        return {"error": "Game not found"}
    pts = [
        dict(r)
        for r in conn.execute(
            "SELECT ts, ccu FROM game_ccu WHERE universe_id = ? ORDER BY ts ASC",
            (universe_id,),
        ).fetchall()
    ]
    conn.close()

    g = dict(game)
    c_start, c_end, p_start, p_end = get_last_complete_week_bounds()
    c_vals = [p["ccu"] for p in pts if f"{c_start} 00:00:00" <= p["ts"] <= f"{c_end} 23:59:59"]
    p_vals = [p["ccu"] for p in pts if f"{p_start} 00:00:00" <= p["ts"] <= f"{p_end} 23:59:59"]
    all_peak = max(pts, key=lambda x: x["ccu"]) if pts else None

    avg_c = round(sum(c_vals) / len(c_vals)) if c_vals else None
    avg_p = round(sum(p_vals) / len(p_vals)) if p_vals else None
    peak_c = max(c_vals) if c_vals else None

    return {
        "game": g,
        "title_tags": extract_title_tags(g["name"]),
        "metrics": {
            "curr_week_avg": avg_c,
            "prev_week_avg": avg_p,
            "wow_pct": _safe_pct(avg_c, avg_p),
            "curr_week_peak": peak_c,
            "peak_to_avg": round(peak_c / avg_c, 2) if (peak_c and avg_c and avg_c > 0) else None,
            "tracked_max_ccu": all_peak["ccu"] if all_peak else None,
            "tracked_max_ts": all_peak["ts"] if all_peak else None,
            "points_count": len(pts),
        },
        "series": pts[-672:],
    }


def get_rblx_financials() -> Dict[str, Any]:
    conn = get_conn()
    meta_rows = conn.execute("SELECT key, value, updated_at FROM rblx_meta").fetchall()
    prices = [
        dict(r)
        for r in conn.execute("SELECT * FROM rblx_prices ORDER BY trade_date ASC").fetchall()
    ]
    consensus = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM bookings_consensus ORDER BY sort_order ASC"
        ).fetchall()
    ]
    quarterly_3y = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM quarterly_official_history ORDER BY sort_order ASC"
        ).fetchall()
    ]
    plat_daily = conn.execute(
        """
        SELECT day, avg_ccu, peak_ccu
        FROM platform_daily_1y
        ORDER BY day ASC
        """
    ).fetchall()
    if not plat_daily:
        plat_daily = conn.execute(
            """
            SELECT substr(ts, 1, 10) AS day, ROUND(AVG(ccu)) AS avg_ccu, MAX(ccu) AS peak_ccu
            FROM platform_ccu
            GROUP BY substr(ts, 1, 10)
            ORDER BY day ASC
            """
        ).fetchall()
    conn.close()

    meta = {r["key"]: r["value"] for r in meta_rows}
    ccu_by_day: Dict[str, Dict[str, Any]] = {}
    buf: List[int] = []
    for r in plat_daily:
        avg_v = int(r["avg_ccu"])
        buf.append(avg_v)
        ma7_v = round(sum(buf[-7:]) / len(buf[-7:]))
        ccu_by_day[r["day"]] = {
            "avg_ccu": avg_v,
            "peak_ccu": int(r["peak_ccu"]),
            "ma7": ma7_v,
        }

    def lookup_q_acu(day_str: str) -> Optional[float]:
        for q in quarterly_3y:
            if q["start_date"] <= day_str <= q["end_date"] and q["official_acu_m"] is not None:
                return float(q["official_acu_m"])
        return None

    price_map = {p["trade_date"]: p for p in prices}
    cutoff_3y = (datetime.now(timezone.utc) - timedelta(days=365 * 3 + 5)).strftime("%Y-%m-%d")
    all_dates = sorted(d for d in (set(price_map.keys()) | set(ccu_by_day.keys())) if d >= cutoff_3y)
    aligned = []
    last_close = None
    for d in all_dates:
        if d in price_map:
            last_close = price_map[d]["close"]
        if last_close is None and d not in ccu_by_day:
            continue
        aligned.append(
            {
                "date": d,
                "close": price_map[d]["close"] if d in price_map else last_close,
                "volume": price_map[d]["volume"] if d in price_map else None,
                "avg_ccu": ccu_by_day[d]["avg_ccu"] if d in ccu_by_day else None,
                "ma7_ccu": ccu_by_day[d]["ma7"] if d in ccu_by_day else None,
                "peak_ccu": ccu_by_day[d]["peak_ccu"] if d in ccu_by_day else None,
                "official_acu_m": lookup_q_acu(d),
            }
        )

    now_dt = datetime.now(timezone.utc)
    q_month = ((now_dt.month - 1) // 3) * 3 + 1
    qtd_prefix = f"{now_dt.year}-{q_month:02d}-01"
    qtd_days = [v["avg_ccu"] for d, v in ccu_by_day.items() if d >= qtd_prefix]
    qtd_tracked_acu_m = round((sum(qtd_days) / len(qtd_days)) / 1_000_000, 2) if qtd_days else None

    q4_row = next((c for c in consensus if "Q4 2026" in c["quarter"]), None)
    q3_row = next((c for c in consensus if "Q3 2026" in c["quarter"]), None)

    return {
        "quote": {
            "symbol": "RBLX",
            "exchange": "NYSE",
            "price": float(meta["price"]) if meta.get("price") else None,
            "prev_close": float(meta["prev_close"]) if meta.get("prev_close") else None,
            "day_change_pct": float(meta["day_change_pct"]) if meta.get("day_change_pct") else None,
            "ret_1w": float(meta["ret_1w"]) if meta.get("ret_1w") else None,
            "ret_1m": float(meta["ret_1m"]) if meta.get("ret_1m") else None,
            "ret_qtd": float(meta["ret_qtd"]) if meta.get("ret_qtd") else None,
            "ret_ytd": float(meta["ret_ytd"]) if meta.get("ret_ytd") else None,
            "high_52w": float(meta["high_52w"]) if meta.get("high_52w") else None,
            "low_52w": float(meta["low_52w"]) if meta.get("low_52w") else None,
            "volume": int(meta["volume"]) if meta.get("volume") else None,
            "market_time": meta.get("market_time", ""),
        },
        "aligned_series": aligned,
        "consensus": consensus,
        "quarterly_3y": quarterly_3y,
        "qtd_bridge": {
            "qtd_tracked_acu_m": qtd_tracked_acu_m,
            "qtd_days_count": len(qtd_days),
            "q3_actual_bookings_m": q3_row["actual_bookings_m"] if q3_row else None,
            "q3_implied_acu_m": q3_row["implied_acu_m"] if q3_row else None,
            "q4_guidance_low_m": q4_row["guidance_low_m"] if q4_row else None,
            "q4_guidance_high_m": q4_row["guidance_high_m"] if q4_row else None,
            "q4_consensus_m": q4_row["consensus_bookings_m"] if q4_row else None,
            "q4_implied_acu_m": q4_row["implied_acu_m"] if q4_row else None,
        },
    }


def get_build_radar_analytics() -> Dict[str, Any]:
    conn = get_conn()
    vel_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM build_daily_velocity ORDER BY day ASC"
        ).fetchall()
    ]
    sample_rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM build_cohort_samples ORDER BY universe_id DESC"
        ).fetchall()
    ]
    games_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT universe_id, root_place_id, name, creator_name, genre, playing, visits,
                   created_at, top_playing_rank, top_earning_rank, up_coming_rank, trending_rank
            FROM games
            """
        ).fetchall()
    ]
    conn.close()

    if not vel_rows:
        return {"empty": True, "message": "暂无 Roblox Build 监测数据，请点击同步数据"}

    full_days = [r for r in vel_rows if r["is_partial"] == 0]
    latest_full = full_days[-1] if full_days else vel_rows[-1]
    sampled_full = [r for r in full_days if (r["sampled_count"] or 0) > 0]
    latest_sampled = sampled_full[-1] if sampled_full else latest_full
    frontier_uid = max(r["end_uid"] for r in vel_rows)

    nov_days = [r["new_universes"] for r in full_days if r["day"] <= "2026-11-30"]
    nov_baseline = round(sum(nov_days) / len(nov_days)) if nov_days else 205_000
    post_us_days = [r for r in full_days if r["day"] >= "2026-12-09"]
    post_us_sampled = [r for r in post_us_days if (r["sampled_count"] or 0) > 0]
    post_us_avg = round(sum(r["new_universes"] for r in post_us_days) / len(post_us_days)) if post_us_days else latest_full["new_universes"]
    post_us_ai_avg = round(sum(r["est_build_games"] for r in post_us_sampled) / len(post_us_sampled)) if post_us_sampled else latest_sampled["est_build_games"]

    daily_series = []
    for r in full_days:
        tot = int(r["new_universes"] or 0)
        ai_est = int(r["est_build_games"] or 0)
        daily_series.append(
            {
                "day": r["day"],
                "new_universes": tot,
                "est_build_games": ai_est,
                "est_studio_games": max(0, tot - ai_est),
                "build_ai_share_pct": float(r["build_ai_share_pct"] or 0.0),
                "sampled_count": int(r["sampled_count"] or 0),
            }
        )

    now_dt = datetime.now(timezone.utc)
    aged_cutoff = (now_dt - timedelta(days=2)).strftime("%Y-%m-%d")
    aged_ai = [s for s in sample_rows if s["is_build_ai"] == 1 and s["created_day"] <= aged_cutoff]
    aged_st = [s for s in sample_rows if s["is_build_ai"] == 0 and s["created_day"] <= aged_cutoff]

    def summarize_cohort(label: str, items: List[Dict[str, Any]]) -> Dict[str, Any]:
        n = len(items)
        if n == 0:
            return {
                "label": label,
                "count": 0,
                "iter_30m_pct": 0.0,
                "iter_24h_pct": 0.0,
                "visits_1_pct": 0.0,
                "visits_5_pct": 0.0,
                "visits_50_pct": 0.0,
            }
        return {
            "label": label,
            "count": n,
            "iter_30m_pct": round(sum(1 for x in items if x["iterated_30m"]) / n * 100, 1),
            "iter_24h_pct": round(sum(1 for x in items if x["iterated_24h"]) / n * 100, 1),
            "visits_1_pct": round(sum(1 for x in items if (x["visits"] or 0) >= 1) / n * 100, 1),
            "visits_5_pct": round(sum(1 for x in items if (x["visits"] or 0) >= 5) / n * 100, 1),
            "visits_50_pct": round(sum(1 for x in items if (x["visits"] or 0) >= 50) / n * 100, 1),
        }

    cohort_ai = summarize_cohort("Roblox Build AI 项目", aged_ai)
    cohort_st = summarize_cohort("传统 Studio / 手工新建", aged_st)

    c30 = (now_dt - timedelta(days=30)).strftime("%Y-%m-%d")
    c90 = (now_dt - timedelta(days=90)).strftime("%Y-%m-%d")
    c60 = (now_dt - timedelta(days=60)).strftime("%Y-%m-%d")

    def chart_vintage_stats(col_name: str, label: str) -> Dict[str, Any]:
        ranked = [g for g in games_rows if g.get(col_name) is not None and g.get("created_at")]
        n = len(ranked)
        if n == 0:
            return {"chart": label, "total": 0, "share_30d_pct": 0.0, "share_90d_pct": 0.0, "count_30d": 0, "count_90d": 0}
        n30 = sum(1 for g in ranked if g["created_at"][:10] >= c30)
        n90 = sum(1 for g in ranked if g["created_at"][:10] >= c90)
        return {
            "chart": label,
            "total": n,
            "count_30d": n30,
            "count_90d": n90,
            "share_30d_pct": round(n30 / n * 100, 1),
            "share_90d_pct": round(n90 / n * 100, 1),
        }

    chart_vintages = [
        chart_vintage_stats("up_coming_rank", "Up-and-Coming 新锐榜"),
        chart_vintage_stats("trending_rank", "Top Trending 热搜榜"),
        chart_vintage_stats("top_playing_rank", "Top Playing 实时在线榜"),
        chart_vintage_stats("top_earning_rank", "Top Earning 畅销变现榜"),
    ]

    recent_ai_samples = [
        {
            "universe_id": s["universe_id"],
            "root_place_id": s["root_place_id"],
            "name": s["name"],
            "description": s["description"],
            "creator_name": s["creator_name"],
            "created_day": s["created_day"],
            "created_at": (s["created_at"] or "")[:19].replace("T", " "),
            "visits": s["visits"],
            "iterated_30m": bool(s["iterated_30m"]),
            "iterated_24h": bool(s["iterated_24h"]),
        }
        for s in sample_rows
        if s["is_build_ai"] == 1 and s.get("name")
    ][:30]

    new_breakouts = []
    for g in games_rows:
        cdt = (g.get("created_at") or "")[:10]
        if cdt and cdt >= c60:
            try:
                age_days = max(0, (now_dt.date() - datetime.strptime(cdt, "%Y-%m-%d").date()).days)
            except Exception:
                age_days = 0
            new_breakouts.append(
                {
                    "universe_id": g["universe_id"],
                    "root_place_id": g["root_place_id"],
                    "name": g["name"],
                    "creator_name": g["creator_name"],
                    "created_date": cdt,
                    "age_days": age_days,
                    "playing": int(g["playing"] or 0),
                    "visits": int(g["visits"] or 0),
                    "up_coming_rank": g["up_coming_rank"],
                    "trending_rank": g["trending_rank"],
                    "top_playing_rank": g["top_playing_rank"],
                    "top_earning_rank": g["top_earning_rank"],
                }
            )
    new_breakouts.sort(key=lambda x: x["playing"], reverse=True)

    return {
        "empty": False,
        "kpis": {
            "frontier_uid": frontier_uid,
            "latest_day": latest_full["day"],
            "latest_new_universes": latest_full["new_universes"],
            "nov_baseline": nov_baseline,
            "vs_baseline_mult": round(latest_full["new_universes"] / max(1, nov_baseline), 2),
            "post_us_avg_universes": post_us_avg,
            "post_us_avg_build": post_us_ai_avg,
            "latest_build_share_pct": latest_sampled["build_ai_share_pct"],
            "latest_est_build": latest_sampled["est_build_games"],
            "ai_iter_30m_pct": cohort_ai["iter_30m_pct"],
            "ai_visits_5_pct": cohort_ai["visits_5_pct"],
            "upcoming_30d_pct": chart_vintages[0]["share_30d_pct"],
            "upcoming_90d_pct": chart_vintages[0]["share_90d_pct"],
            "earning_90d_pct": chart_vintages[3]["share_90d_pct"],
        },
        "daily_series": daily_series,
        "cohorts": [cohort_ai, cohort_st],
        "chart_vintages": chart_vintages,
        "recent_ai_samples": recent_ai_samples,
        "new_breakouts": new_breakouts[:25],
    }
