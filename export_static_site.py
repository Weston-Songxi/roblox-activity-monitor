import argparse
import asyncio
import json
from pathlib import Path
from typing import Any, Dict, Set

from app.analytics import (
    get_build_radar_analytics,
    get_game_detail,
    get_overview_analytics,
    get_rblx_financials,
)
from app.collector import run_full_sync
from app.db import BASE_DIR, DATA_DIR, get_conn, init_db, utc_now_iso
from app.reporter import generate_weekly_report, list_weekly_reports

SEED_PATH = DATA_DIR / "seed_state.json"
DOCS_DIR = BASE_DIR / "docs"
DOCS_DATA_DIR = DOCS_DIR / "data"


def export_seed_state() -> Dict[str, int]:
    conn = get_conn()
    payload = {
        "exported_at": utc_now_iso(),
        "bookings_consensus": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM bookings_consensus ORDER BY sort_order ASC"
            ).fetchall()
        ],
        "quarterly_official_history": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM quarterly_official_history ORDER BY sort_order ASC"
            ).fetchall()
        ],
        "catalyst_calendar": [
            dict(r)
            for r in conn.execute(
                "SELECT event_date, title, category, impact, notes, is_custom, unique_key FROM catalyst_calendar ORDER BY event_date ASC"
            ).fetchall()
        ],
        "weekly_reports": [
            dict(r)
            for r in conn.execute(
                "SELECT week_start, week_end, generated_at, summary_json, markdown_content, file_path FROM weekly_reports ORDER BY week_start DESC"
            ).fetchall()
        ],
        "build_daily_velocity": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM build_daily_velocity ORDER BY day ASC"
            ).fetchall()
        ],
        "build_cohort_samples_compact": [
            [
                r["universe_id"],
                r["root_place_id"] if idx < 45 else None,
                r["created_day"],
                r["created_at"] if idx < 45 else "",
                r["updated_at"] if idx < 45 else "",
                r["name"] if (r["is_build_ai"] == 1 and idx < 45) else "",
                r["description"] if (r["is_build_ai"] == 1 and idx < 45) else "",
                r["creator_name"] if (r["is_build_ai"] == 1 and idx < 45) else "",
                r["is_build_ai"],
                r["playing"] if idx < 45 else 0,
                r["visits"],
                r["favorited_count"] if idx < 45 else 0,
                r["iterated_30m"],
                r["iterated_24h"],
                (r["last_checked_at"] or "")[:10],
            ]
            for idx, r in enumerate(
                conn.execute(
                    "SELECT * FROM build_cohort_samples ORDER BY is_build_ai DESC, universe_id DESC LIMIT 850"
                ).fetchall()
            )
        ],
        "game_events": [
            dict(r)
            for r in conn.execute(
                "SELECT event_type, universe_id, game_name, title, detail, detected_at, unique_key FROM game_events ORDER BY detected_at DESC LIMIT 80"
            ).fetchall()
        ],
        "watchlist_uids": [
            int(r[0])
            for r in conn.execute(
                "SELECT universe_id FROM games WHERE is_watchlist = 1"
            ).fetchall()
        ],
    }
    conn.close()

    SEED_PATH.parent.mkdir(parents=True, exist_ok=True)
    SEED_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return {k: len(v) for k, v in payload.items() if isinstance(v, list)}


def import_seed_state() -> Dict[str, int]:
    if not SEED_PATH.exists():
        return {"imported": 0}

    payload = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    conn = get_conn()
    counts: Dict[str, int] = {}

    rows = payload.get("bookings_consensus") or []
    if rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO bookings_consensus (
                quarter, sort_order, status, actual_bookings_m, guidance_low_m,
                guidance_high_m, consensus_bookings_m, yoy_pct, dau_m,
                hours_engaged_b, implied_acu_m, notes, updated_at
            ) VALUES (
                :quarter, :sort_order, :status, :actual_bookings_m, :guidance_low_m,
                :guidance_high_m, :consensus_bookings_m, :yoy_pct, :dau_m,
                :hours_engaged_b, :implied_acu_m, :notes, :updated_at
            )
            """,
            rows,
        )
        counts["bookings_consensus"] = len(rows)

    q_rows = payload.get("quarterly_official_history") or []
    if q_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO quarterly_official_history (
                quarter, sort_order, start_date, end_date, status,
                bookings_m, bookings_yoy, dau_m, hours_b, official_acu_m
            ) VALUES (
                :quarter, :sort_order, :start_date, :end_date, :status,
                :bookings_m, :bookings_yoy, :dau_m, :hours_b, :official_acu_m
            )
            """,
            q_rows,
        )
        counts["quarterly_official_history"] = len(q_rows)

    c_rows = payload.get("catalyst_calendar") or []
    if c_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO catalyst_calendar (
                event_date, title, category, impact, notes, is_custom, unique_key
            ) VALUES (
                :event_date, :title, :category, :impact, :notes, :is_custom, :unique_key
            )
            """,
            c_rows,
        )
        counts["catalyst_calendar"] = len(c_rows)

    w_rows = payload.get("weekly_reports") or []
    if w_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO weekly_reports (
                week_start, week_end, generated_at, summary_json, markdown_content, file_path
            ) VALUES (
                :week_start, :week_end, :generated_at, :summary_json, :markdown_content, :file_path
            )
            """,
            w_rows,
        )
        counts["weekly_reports"] = len(w_rows)

    v_rows = payload.get("build_daily_velocity") or []
    if v_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO build_daily_velocity (
                day, start_uid, end_uid, new_universes, is_partial,
                sampled_count, build_ai_count, build_ai_share_pct, est_build_games, updated_at
            ) VALUES (
                :day, :start_uid, :end_uid, :new_universes, :is_partial,
                :sampled_count, :build_ai_count, :build_ai_share_pct, :est_build_games, :updated_at
            )
            """,
            v_rows,
        )
        counts["build_daily_velocity"] = len(v_rows)

    sc_rows = payload.get("build_cohort_samples_compact") or []
    if sc_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO build_cohort_samples (
                universe_id, root_place_id, created_day, created_at, updated_at,
                name, description, creator_name, is_build_ai, playing, visits,
                favorited_count, iterated_30m, iterated_24h, last_checked_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            sc_rows,
        )
        counts["build_cohort_samples"] = len(sc_rows)

    e_rows = payload.get("game_events") or []
    if e_rows:
        conn.executemany(
            """
            INSERT OR IGNORE INTO game_events (
                event_type, universe_id, game_name, title, detail, detected_at, unique_key
            ) VALUES (
                :event_type, :universe_id, :game_name, :title, :detail, :detected_at, :unique_key
            )
            """,
            e_rows,
        )
        counts["game_events"] = len(e_rows)

    conn.commit()
    conn.close()
    return counts


def apply_seed_watchlist() -> None:
    if not SEED_PATH.exists():
        return
    payload = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    uids = payload.get("watchlist_uids") or []
    if not uids:
        return
    conn = get_conn()
    conn.executemany(
        "UPDATE games SET is_watchlist = 1 WHERE universe_id = ?",
        [(int(u),) for u in uids],
    )
    conn.commit()
    conn.close()


def _write_json(path: Path, obj: Any) -> int:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    path.write_text(raw, encoding="utf-8")
    return len(raw.encode("utf-8"))


def build_static_docs() -> Dict[str, Any]:
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")

    src_html = (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")
    inject_tag = "  <script>window.STATIC_READONLY = true;</script>\n</head>"
    if "window.STATIC_READONLY = true" not in src_html:
        out_html = src_html.replace("</head>", inject_tag, 1)
    else:
        out_html = src_html
    (DOCS_DIR / "index.html").write_text(out_html, encoding="utf-8")

    ov_last = get_overview_analytics(mode="last_week")
    ov_roll = get_overview_analytics(mode="rolling_7d")
    rblx = get_rblx_financials()
    build_radar = get_build_radar_analytics()
    reports = {"reports": list_weekly_reports()}

    uids: Set[int] = set()
    for g in ov_last.get("games") or []:
        uids.add(int(g["universe_id"]))
    for g in ov_roll.get("games") or []:
        uids.add(int(g["universe_id"]))
    for g in build_radar.get("new_breakouts") or []:
        uids.add(int(g["universe_id"]))
    for a in ov_last.get("alerts") or []:
        if a.get("universe_id"):
            uids.add(int(a["universe_id"]))

    games_detail: Dict[str, Any] = {}
    for uid in sorted(uids):
        detail = get_game_detail(uid)
        if "error" not in detail:
            detail["series"] = (detail.get("series") or [])[-336:]
            games_detail[str(uid)] = detail

    sizes = {
        "overview_last_week.json": _write_json(DOCS_DATA_DIR / "overview_last_week.json", ov_last),
        "overview_rolling_7d.json": _write_json(DOCS_DATA_DIR / "overview_rolling_7d.json", ov_roll),
        "rblx.json": _write_json(DOCS_DATA_DIR / "rblx.json", rblx),
        "build_radar.json": _write_json(DOCS_DATA_DIR / "build_radar.json", build_radar),
        "reports.json": _write_json(DOCS_DATA_DIR / "reports.json", reports),
        "games_detail.json": _write_json(DOCS_DATA_DIR / "games_detail.json", games_detail),
    }
    _write_json(
        DOCS_DATA_DIR / "meta.json",
        {"exported_at": utc_now_iso(), "mode": "readonly_static", "files": sizes},
    )
    return sizes


async def main_async(args: argparse.Namespace) -> None:
    init_db()
    if args.import_seed:
        imp = import_seed_state()
        print("Imported seed state:", imp)

    if args.sync:
        res = await run_full_sync(include_game_history=True)
        print("Full sync completed:", res)
        apply_seed_watchlist()
        try:
            rep = generate_weekly_report(force=args.force_report)
            print("Weekly report check:", rep.get("week_start"), rep.get("generated_at"))
        except Exception as e:
            print("Weekly report warning:", e)

    if args.export_seed:
        exp = export_seed_state()
        print("Exported seed state:", exp)

    if not args.skip_docs:
        sizes = build_static_docs()
        print("Built static docs/data (bytes):", sizes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Roblox Monitor static read-only exporter")
    parser.add_argument("--import-seed", action="store_true", help="Import data/seed_state.json into SQLite")
    parser.add_argument("--sync", action="store_true", help="Run full live collector sync before exporting")
    parser.add_argument("--force-report", action="store_true", help="Force regenerate last completed week report")
    parser.add_argument("--export-seed", action="store_true", help="Export persistent tables to data/seed_state.json")
    parser.add_argument("--skip-docs", action="store_true", help="Skip generating docs/ static files")
    asyncio.run(main_async(parser.parse_args()))
