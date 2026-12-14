import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.analytics import (
    get_build_radar_analytics,
    get_game_detail,
    get_overview_analytics,
    get_rblx_financials,
)
from app.collector import run_full_sync
from app.db import BASE_DIR, get_conn, init_db, utc_now_iso
from app.reporter import generate_weekly_report, list_weekly_reports

STATIC_DIR = BASE_DIR / "static"
DOCS_DIR = BASE_DIR / "docs"
DOCS_DATA_DIR = DOCS_DIR / "data"
DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)
scheduler = AsyncIOScheduler()
sync_lock = asyncio.Lock()


async def scheduled_sync_job() -> None:
    if sync_lock.locked():
        return
    async with sync_lock:
        await run_full_sync(include_game_history=True)


async def monday_weekly_report_job() -> None:
    async with sync_lock:
        await run_full_sync(include_game_history=True)
    generate_weekly_report(force=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    scheduler.add_job(
        scheduled_sync_job,
        IntervalTrigger(minutes=30),
        id="sync_every_30m",
        replace_existing=True,
    )
    scheduler.add_job(
        monday_weekly_report_job,
        CronTrigger(day_of_week="mon", hour=9, minute=0),
        id="monday_weekly_report",
        replace_existing=True,
    )
    scheduler.start()

    async def bootstrap():
        conn = get_conn()
        cnt = conn.execute("SELECT COUNT(*) FROM platform_ccu").fetchone()[0]
        conn.close()
        if cnt == 0:
            async with sync_lock:
                await run_full_sync(include_game_history=True)
        try:
            generate_weekly_report(force=False)
        except Exception:
            pass

    asyncio.create_task(bootstrap())
    yield
    scheduler.shutdown(wait=False)


app = FastAPI(title="Roblox User Activity Monitor", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/data", StaticFiles(directory=str(DOCS_DATA_DIR)), name="static_data")
app.mount("/share", StaticFiles(directory=str(DOCS_DIR), html=True), name="share")


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/overview")
async def api_overview(mode: str = Query("last_week", pattern="^(last_week|rolling_7d)$")):
    return get_overview_analytics(mode=mode)


@app.get("/api/games/{universe_id}")
async def api_game_detail(universe_id: int):
    res = get_game_detail(universe_id)
    if "error" in res:
        raise HTTPException(status_code=404, detail=res["error"])
    return res


@app.post("/api/games/{universe_id}/watchlist")
async def api_toggle_watchlist(universe_id: int):
    conn = get_conn()
    row = conn.execute(
        "SELECT is_watchlist FROM games WHERE universe_id = ?", (universe_id,)
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Game not found")
    new_val = 0 if row["is_watchlist"] else 1
    conn.execute(
        "UPDATE games SET is_watchlist = ? WHERE universe_id = ?", (new_val, universe_id)
    )
    conn.commit()
    conn.close()
    return {"universe_id": universe_id, "is_watchlist": bool(new_val)}


@app.get("/api/rblx")
async def api_rblx():
    return get_rblx_financials()


@app.get("/api/build-radar")
async def api_build_radar():
    return get_build_radar_analytics()


class ConsensusUpdate(BaseModel):
    actual_bookings_m: Optional[float] = None
    guidance_low_m: Optional[float] = None
    guidance_high_m: Optional[float] = None
    consensus_bookings_m: Optional[float] = None
    yoy_pct: Optional[float] = None
    dau_m: Optional[float] = None
    hours_engaged_b: Optional[float] = None
    implied_acu_m: Optional[float] = None
    notes: Optional[str] = None


@app.put("/api/rblx/consensus/{quarter}")
async def api_update_consensus(quarter: str, body: ConsensusUpdate):
    conn = get_conn()
    row = conn.execute(
        "SELECT quarter FROM bookings_consensus WHERE quarter = ?", (quarter,)
    ).fetchone()
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Quarter not found")

    conn.execute(
        """
        UPDATE bookings_consensus
        SET actual_bookings_m = ?,
            guidance_low_m = ?,
            guidance_high_m = ?,
            consensus_bookings_m = ?,
            yoy_pct = ?,
            dau_m = ?,
            hours_engaged_b = ?,
            implied_acu_m = ?,
            notes = ?,
            updated_at = ?
        WHERE quarter = ?
        """,
        (
            body.actual_bookings_m,
            body.guidance_low_m,
            body.guidance_high_m,
            body.consensus_bookings_m,
            body.yoy_pct,
            body.dau_m,
            body.hours_engaged_b,
            body.implied_acu_m,
            body.notes,
            utc_now_iso(),
            quarter,
        ),
    )
    conn.commit()
    conn.close()
    return {"status": "ok", "quarter": quarter}


class CatalystCreate(BaseModel):
    event_date: str
    title: str
    category: str = "game_update"
    impact: str = "high"
    notes: str = ""


@app.post("/api/catalysts")
async def api_add_catalyst(body: CatalystCreate):
    conn = get_conn()
    ukey = f"custom:{body.event_date}:{body.title[:40]}"
    conn.execute(
        """
        INSERT OR REPLACE INTO catalyst_calendar
        (event_date, title, category, impact, notes, is_custom, unique_key)
        VALUES (?, ?, ?, ?, ?, 1, ?)
        """,
        (body.event_date, body.title, body.category, body.impact, body.notes, ukey),
    )
    conn.commit()
    conn.close()
    return {"status": "ok"}


@app.delete("/api/catalysts/{catalyst_id}")
async def api_delete_catalyst(catalyst_id: int):
    conn = get_conn()
    conn.execute("DELETE FROM catalyst_calendar WHERE id = ?", (catalyst_id,))
    conn.commit()
    conn.close()
    return {"status": "ok"}


@app.get("/api/reports")
async def api_list_reports():
    return {"reports": list_weekly_reports()}


@app.post("/api/reports/generate")
async def api_generate_report():
    res = generate_weekly_report(force=True)
    if "error" in res:
        raise HTTPException(status_code=400, detail=res["error"])
    return res


@app.get("/api/reports/{week_start}/download")
async def api_download_report(week_start: str):
    conn = get_conn()
    row = conn.execute(
        "SELECT week_start, week_end, markdown_content FROM weekly_reports WHERE week_start = ?",
        (week_start,),
    ).fetchone()
    conn.close()
    if not row:
        raise HTTPException(status_code=404, detail="Report not found")
    filename = f"roblox_ccu_weekly_{row['week_start']}_to_{row['week_end']}.md"
    return PlainTextResponse(
        content=row["markdown_content"],
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/sync")
async def api_manual_sync():
    if sync_lock.locked():
        return {"status": "already_running"}
    async with sync_lock:
        result = await run_full_sync(include_game_history=True)
    return {"status": "ok", "result": result}


@app.get("/api/health")
async def api_health():
    jobs = [
        {"id": j.id, "next_run": str(j.next_run_time)}
        for j in scheduler.get_jobs()
    ]
    return {"status": "ok", "scheduled_jobs": jobs}
