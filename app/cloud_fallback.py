"""Cloud fallback for platform CCU on GitHub Actions runners.

RoMonitor can return 403 to datacenter IPs. In that case:
  Tier 2: RoTrends platform_stats, calibrated to the RoMonitor scale.
  Tier 3: Roblox official top-25 concurrent sum x historical ratio.
Run: python -m app.cloud_fallback
"""
import asyncio
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import httpx

from app.db import get_conn, init_db, utc_now_iso

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Origin": "https://rotrends.com",
    "Referer": "https://rotrends.com/players",
}
DEFAULT_RM_RT_RATIO = 0.660   # RoMonitor CCU / RoTrends CCU (measured locally)
DEFAULT_TOP25_RATIO = 2.908   # platform CCU / top-25 games CCU sum (measured locally)


def _log(task: str, status: str, detail: str) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO sync_log (task_name, status, detail, ran_at) VALUES (?, ?, ?, ?)",
        (task, status, detail[:500], utc_now_iso()),
    )
    conn.commit()
    conn.close()


def _has_recent_platform(hours: float = 2.0) -> bool:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
    conn = get_conn()
    row = conn.execute("SELECT 1 FROM platform_ccu WHERE ts >= ? LIMIT 1", (cutoff,)).fetchone()
    conn.close()
    return bool(row)


async def tier2_rotrends(days: int = 14) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")
    ends = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    async with httpx.AsyncClient(follow_redirects=True) as client:
        r = await client.post(
            "https://api.rotrends.com/games/platform_stats",
            headers=HEADERS,
            json={"start_datetime": start, "end_datetime": ends},
            timeout=40,
        )
        r.raise_for_status()
        data = (r.json() or {}).get("data") or {}

    buckets: Dict[str, int] = {}
    for item in data.get("ccu_history") or []:
        raw = item.get("process_timestamp") or ""
        val = item.get("playing")
        if len(raw) >= 19 and isinstance(val, (int, float)) and val > 0:
            dt = datetime.strptime(raw[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
            slot = round(dt.timestamp() / 1800.0) * 1800
            buckets[datetime.fromtimestamp(slot, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")] = int(val)

    conn = get_conn()
    existing = {
        r[0]: int(r[1])
        for r in conn.execute("SELECT ts, ccu FROM platform_ccu WHERE source = 'romonitor'").fetchall()
    }
    overlap = [existing[t] / v for t, v in buckets.items() if t in existing and v > 0]
    ratio = statistics.median(overlap) if len(overlap) >= 10 else DEFAULT_RM_RT_RATIO
    rows = [
        (t, int(round(v * ratio)), "rotrends_calibrated")
        for t, v in sorted(buckets.items())
        if t not in existing
    ]
    if rows:
        conn.executemany("INSERT OR REPLACE INTO platform_ccu (ts, ccu, source) VALUES (?, ?, ?)", rows)
    conn.commit()
    conn.close()
    _log("platform_ccu_tier2", "ok", f"rotrends calibrated {len(rows)} pts (ratio={ratio:.4f})")
    return {"points_saved": len(rows), "ratio": round(ratio, 4)}


def tier3_official_top25() -> Optional[Dict[str, Any]]:
    conn = get_conn()
    latest = conn.execute("SELECT MAX(ts) FROM game_ccu").fetchone()[0]
    if not latest or conn.execute("SELECT 1 FROM platform_ccu WHERE ts >= ?", (latest,)).fetchone():
        conn.close()
        return None
    top = conn.execute(
        "SELECT SUM(ccu), COUNT(*) FROM (SELECT ccu FROM game_ccu WHERE ts = ? ORDER BY ccu DESC LIMIT 25)",
        (latest,),
    ).fetchone()
    if not top or not top[0] or (top[1] or 0) < 15:
        conn.close()
        return None
    hist = conn.execute(
        """
        SELECT p.ccu, g.top_sum FROM platform_ccu p
        JOIN (
            SELECT ts, SUM(ccu) AS top_sum, COUNT(*) AS cnt FROM (
                SELECT ts, ccu, ROW_NUMBER() OVER (PARTITION BY ts ORDER BY ccu DESC) AS rn FROM game_ccu
            ) WHERE rn <= 25 GROUP BY ts
        ) g ON p.ts = g.ts
        WHERE g.cnt >= 20 AND g.top_sum > 0
        ORDER BY p.ts DESC LIMIT 144
        """
    ).fetchall()
    ratios = [a / b for a, b in hist if b]
    ratio = statistics.median(ratios) if len(ratios) >= 10 else DEFAULT_TOP25_RATIO
    est = int(round(top[0] * ratio))
    conn.execute(
        "INSERT OR IGNORE INTO platform_ccu (ts, ccu, source) VALUES (?, ?, 'roblox_official_calibrated')",
        (latest, est),
    )
    conn.commit()
    conn.close()
    _log("platform_ccu_tier3", "ok", f"{latest} -> {est:,} (ratio={ratio:.3f})")
    return {"ts": latest, "est_ccu": est, "ratio": round(ratio, 4)}


async def main() -> None:
    init_db()
    out: Dict[str, Any] = {}
    if not _has_recent_platform():
        try:
            out["tier2"] = await tier2_rotrends()
        except Exception as e:
            _log("platform_ccu_tier2", "error", str(e))
            out["tier2_error"] = str(e)
    try:
        out["tier3"] = tier3_official_top25()
    except Exception as e:
        _log("platform_ccu_tier3", "error", str(e))
    print("Cloud fallback:", out)


if __name__ == "__main__":
    asyncio.run(main())
