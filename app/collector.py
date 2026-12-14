import asyncio
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from app.db import get_conn, utc_now_iso

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

EVENT_TAG_RE = re.compile(
    r"(\[[^\]]{2,30}\]|\([^\)]{2,25}\)|🎄|❄️|🎁|🔥|⚡|🔦|update\s*\d+|winter|christmas|advent|plus\s*days|event)",
    re.IGNORECASE,
)


def extract_title_tags(name: str) -> List[str]:
    if not name:
        return []
    found = []
    for m in re.findall(r"\[([^\]]{2,28})\]", name):
        found.append(m.strip())
    lower = name.lower()
    for kw, label in [
        ("christmas", "圣诞"),
        ("winter", "冬季"),
        ("advent", "签到日历"),
        ("plus days", "Plus Days"),
        ("update", "版本更新"),
        ("event", "活动"),
    ]:
        if kw in lower and not any(kw in f.lower() for f in found):
            found.append(label)
    return found[:3]


def _log_sync(task_name: str, status: str, detail: str) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO sync_log (task_name, status, detail, ran_at) VALUES (?, ?, ?, ?)",
        (task_name, status, detail[:500], utc_now_iso()),
    )
    conn.commit()
    conn.close()


async def collect_platform_ccu(client: httpx.AsyncClient, days: int = 14) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")
    ends = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    url = (
        "https://romonitorstats.com/api/v1/charts/get"
        f"?name=platform-ccus&start={start}&ends={ends}&timeslice=half-hourly"
    )
    resp = await client.get(url, headers=HEADERS, timeout=25)
    resp.raise_for_status()
    payload = resp.json()

    rows = []
    if isinstance(payload, list) and payload:
        data_map = payload[0].get("data", {})
        for ts, val in data_map.items():
            if val is not None and isinstance(val, (int, float)) and val > 0:
                rows.append((ts, int(val), "romonitor"))

    conn = get_conn()
    conn.executemany(
        "INSERT OR REPLACE INTO platform_ccu (ts, ccu, source) VALUES (?, ?, ?)",
        rows,
    )

    peak_rows = []
    try:
        peak_url = (
            "https://romonitorstats.com/api/v1/charts/get"
            f"?name=platform-peak-ccus&start={start}&ends={ends}&timeslice=day"
        )
        pr = await client.get(peak_url, headers=HEADERS, timeout=20)
        if pr.status_code == 200:
            pp = pr.json()
            if isinstance(pp, list) and pp:
                for ts, val in pp[0].get("data", {}).items():
                    if val is not None and isinstance(val, (int, float)) and val > 0:
                        day = ts[:10]
                        peak_rows.append((day, ts, int(val), "romonitor"))
        conn.executemany(
            """
            INSERT OR REPLACE INTO platform_daily_peak (day, peak_ts, peak_ccu, source)
            VALUES (?, ?, ?, ?)
            """,
            peak_rows,
        )
    except Exception:
        pass

    conn.commit()
    conn.close()
    _log_sync("platform_ccu", "ok", f"saved {len(rows)} half-hourly points, {len(peak_rows)} daily peaks")
    return {"points_saved": len(rows), "daily_peaks_saved": len(peak_rows)}


async def collect_rotrends_1y_history(client: httpx.AsyncClient, start_date: str = "2024-10-11") -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    conn = get_conn()
    row = conn.execute("SELECT COUNT(*), MIN(day) FROM platform_daily_1y").fetchone()
    existing_days = row[0] or 0
    min_day = row[1] or ""
    conn.close()

    rt_headers = {
        **HEADERS,
        "Content-Type": "application/json",
        "Origin": "https://rotrends.com",
        "Referer": "https://rotrends.com/players",
    }

    if existing_days >= 700 and min_day and min_day <= "2024-10-15":
        windows = [((now - timedelta(days=30)).strftime("%Y-%m-%dT00:00:00Z"), now.strftime("%Y-%m-%dT%H:%M:%SZ"))]
    else:
        windows = [
            ("2024-10-11T00:00:00Z", "2025-04-30T23:59:59Z"),
            ("2025-05-01T00:00:00Z", "2025-11-30T23:59:59Z"),
            ("2025-12-01T00:00:00Z", "2026-06-30T23:59:59Z"),
            ("2026-07-01T00:00:00Z", now.strftime("%Y-%m-%dT%H:%M:%SZ")),
        ]

    by_day: Dict[str, List[int]] = defaultdict(list)
    peak_meta = {}
    for w_start, w_end in windows:
        resp = await client.post(
            "https://api.rotrends.com/games/platform_stats",
            headers=rt_headers,
            json={"start_datetime": w_start, "end_datetime": w_end},
            timeout=45,
        )
        resp.raise_for_status()
        data = (resp.json() or {}).get("data") or {}
        if data.get("peak_ccu"):
            peak_meta = data
        for item in data.get("ccu_history") or []:
            ts = item.get("process_timestamp") or ""
            val = item.get("playing")
            if len(ts) >= 10 and isinstance(val, (int, float)) and val > 0:
                by_day[ts[:10]].append(int(val))

    daily_rows = []
    for day, vals in sorted(by_day.items()):
        daily_rows.append(
            (day, round(sum(vals) / len(vals)), max(vals), min(vals), len(vals), "rotrends")
        )

    conn = get_conn()
    conn.executemany(
        """
        INSERT OR REPLACE INTO platform_daily_1y (day, avg_ccu, peak_ccu, min_ccu, points, source)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        daily_rows,
    )
    if peak_meta.get("peak_ccu"):
        now_iso = utc_now_iso()
        conn.executemany(
            "INSERT OR REPLACE INTO rblx_meta (key, value, updated_at) VALUES (?, ?, ?)",
            [
                ("rotrends_ath_ccu", str(int(peak_meta["peak_ccu"])), now_iso),
                ("rotrends_ath_ts", str(peak_meta.get("peak_ccu_timestamp") or ""), now_iso),
                ("rotrends_latest_ccu", str(int(peak_meta.get("latest_ccu") or 0)), now_iso),
            ],
        )
    conn.commit()
    conn.close()
    _log_sync("rotrends_1y", "ok", f"saved {len(daily_rows)} daily rows (windows={len(windows)})")
    return {"days_saved": len(daily_rows), "windows": len(windows)}


async def collect_roblox_games(client: httpx.AsyncClient) -> Dict[str, Any]:
    sorts_to_fetch = {
        "top-playing-now": "top_playing_rank",
        "top-earning": "top_earning_rank",
        "up-and-coming": "up_coming_rank",
        "top-trending": "trending_rank",
    }
    session_id = f"panel-{int(datetime.now(timezone.utc).timestamp())}"
    rank_maps: Dict[int, Dict[str, Any]] = {}

    for sort_id, col in sorts_to_fetch.items():
        url = (
            "https://apis.roblox.com/explore-api/v1/get-sort-content"
            f"?sessionId={session_id}&sortId={sort_id}"
        )
        try:
            r = await client.get(url, headers=HEADERS, timeout=20)
            if r.status_code != 200:
                continue
            games_list = r.json().get("games", [])
            for idx, item in enumerate(games_list, start=1):
                uid = item.get("universeId")
                if not uid:
                    continue
                entry = rank_maps.setdefault(
                    int(uid),
                    {
                        "universe_id": int(uid),
                        "root_place_id": item.get("rootPlaceId"),
                        "name": item.get("name", ""),
                        "playing": int(item.get("playerCount") or 0),
                    },
                )
                entry[col] = idx
                if item.get("rootPlaceId") and not entry.get("root_place_id"):
                    entry["root_place_id"] = item.get("rootPlaceId")
                if item.get("playerCount") is not None:
                    entry["playing"] = max(entry["playing"], int(item["playerCount"]))
        except Exception:
            continue

    conn = get_conn()
    existing_rows = conn.execute(
        "SELECT universe_id, name, top_earning_rank, is_watchlist FROM games"
    ).fetchall()
    existing_by_id = {int(r["universe_id"]): dict(r) for r in existing_rows}

    anchor_universes = [
        383310974,
        10563114921,
        994732206,
        1686885941,
        3317771874,
        66654135,
        10776692342,
        7326934954,
        6035872082,
        5750914919,
        7709344486,
    ]
    for uid in list(existing_by_id.keys()) + anchor_universes:
        if uid not in rank_maps:
            if uid in anchor_universes or (existing_by_id.get(uid, {}).get("is_watchlist") == 1):
                rank_maps[uid] = {"universe_id": uid, "name": existing_by_id.get(uid, {}).get("name", ""), "playing": 0}

    all_uids = list(rank_maps.keys())
    meta_by_uid: Dict[int, Dict[str, Any]] = {}
    for i in range(0, len(all_uids), 50):
        batch = all_uids[i : i + 50]
        ids_str = ",".join(str(x) for x in batch)
        try:
            r = await client.get(
                f"https://games.roblox.com/v1/games?universeIds={ids_str}",
                headers=HEADERS,
                timeout=20,
            )
            if r.status_code == 200:
                for g in r.json().get("data", []):
                    meta_by_uid[int(g["id"])] = g
        except Exception:
            continue

    now = utc_now_iso()
    updated_count = 0
    events_to_insert = []

    conn.execute(
        "UPDATE games SET top_playing_rank=NULL, up_coming_rank=NULL, trending_rank=NULL"
    )

    for uid, info in rank_maps.items():
        meta = meta_by_uid.get(uid, {})
        name = meta.get("name") or info.get("name") or f"Experience {uid}"
        root_place_id = meta.get("rootPlaceId") or info.get("root_place_id")
        creator_name = (meta.get("creator") or {}).get("name")
        genre = meta.get("genre_l1") or meta.get("genre") or ""
        playing = int(meta.get("playing") if meta.get("playing") is not None else info.get("playing", 0))
        visits = int(meta.get("visits") or 0)
        favorited = int(meta.get("favoritedCount") or 0)
        created_at = meta.get("created") or ""
        updated_at = meta.get("updated") or ""

        top_playing_rank = info.get("top_playing_rank")
        top_earning_rank = info.get("top_earning_rank")
        up_coming_rank = info.get("up_coming_rank")
        trending_rank = info.get("trending_rank")

        prev = existing_by_id.get(uid)
        prev_name = prev["name"] if prev else None
        name_changed_at = None
        prev_earning = prev["top_earning_rank"] if prev else None

        if prev_name and prev_name != name:
            name_changed_at = now
            events_to_insert.append(
                (
                    "title_change",
                    uid,
                    name,
                    f"标题更新侦测：{name}",
                    f"原标题「{prev_name}」→ 新标题「{name}」，当前实时在线 {playing:,}",
                    now,
                    f"title:{uid}:{name}",
                )
            )

        if (
            prev_earning is not None
            and top_earning_rank is not None
            and top_earning_rank <= 30
            and (prev_earning - top_earning_rank) >= 5
        ):
            events_to_insert.append(
                (
                    "earning_jump",
                    uid,
                    name,
                    f"畅销榜飙升：{name} 升至 #{top_earning_rank}",
                    f"Top Earning 排名从 #{prev_earning} 跃升至 #{top_earning_rank}（+{prev_earning - top_earning_rank}位），实时 CCU {playing:,}",
                    now,
                    f"earn:{uid}:{now[:10]}:{top_earning_rank}",
                )
            )

        conn.execute(
            """
            INSERT INTO games (
                universe_id, root_place_id, name, prev_name, name_changed_at,
                creator_name, genre, playing, visits, favorited_count, created_at, updated_at,
                top_playing_rank, top_earning_rank, prev_top_earning_rank,
                up_coming_rank, trending_rank, last_synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(universe_id) DO UPDATE SET
                root_place_id = COALESCE(excluded.root_place_id, games.root_place_id),
                prev_name = CASE WHEN games.name != excluded.name THEN games.name ELSE games.prev_name END,
                name_changed_at = CASE WHEN games.name != excluded.name THEN excluded.name_changed_at ELSE games.name_changed_at END,
                name = excluded.name,
                creator_name = COALESCE(excluded.creator_name, games.creator_name),
                genre = CASE WHEN excluded.genre != '' THEN excluded.genre ELSE games.genre END,
                playing = excluded.playing,
                visits = CASE WHEN excluded.visits > 0 THEN excluded.visits ELSE games.visits END,
                favorited_count = CASE WHEN excluded.favorited_count > 0 THEN excluded.favorited_count ELSE games.favorited_count END,
                created_at = CASE WHEN excluded.created_at != '' THEN excluded.created_at ELSE games.created_at END,
                updated_at = CASE WHEN excluded.updated_at != '' THEN excluded.updated_at ELSE games.updated_at END,
                top_playing_rank = excluded.top_playing_rank,
                prev_top_earning_rank = CASE
                    WHEN excluded.top_earning_rank IS NOT NULL AND games.top_earning_rank IS NOT NULL
                         AND games.top_earning_rank != excluded.top_earning_rank
                    THEN games.top_earning_rank
                    ELSE games.prev_top_earning_rank
                END,
                top_earning_rank = excluded.top_earning_rank,
                up_coming_rank = excluded.up_coming_rank,
                trending_rank = excluded.trending_rank,
                last_synced_at = excluded.last_synced_at
            """,
            (
                uid,
                root_place_id,
                name,
                prev_name,
                name_changed_at,
                creator_name,
                genre,
                playing,
                visits,
                favorited,
                created_at,
                updated_at,
                top_playing_rank,
                top_earning_rank,
                prev_earning,
                up_coming_rank,
                trending_rank,
                now,
            ),
        )
        updated_count += 1

    dt_now = datetime.now(timezone.utc)
    minute_bucket = 30 if dt_now.minute >= 30 else 0
    bucket_ts = dt_now.replace(minute=minute_bucket, second=0, microsecond=0).strftime("%Y-%m-%d %H:%M:%S")
    live_rows = [
        (uid, bucket_ts, int(meta_by_uid[uid].get("playing", 0)))
        for uid in meta_by_uid
        if (meta_by_uid[uid].get("playing") or 0) > 0
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO game_ccu (universe_id, ts, ccu) VALUES (?, ?, ?)",
        live_rows,
    )

    if events_to_insert:
        conn.executemany(
            """
            INSERT OR IGNORE INTO game_events
            (event_type, universe_id, game_name, title, detail, detected_at, unique_key)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            events_to_insert,
        )

    conn.commit()
    conn.close()
    _log_sync("roblox_games", "ok", f"synced {updated_count} games across 4 sorts")
    return {"games_synced": updated_count}


async def collect_top_games_history(client: httpx.AsyncClient, top_n: int = 35, days: int = 14) -> Dict[str, Any]:
    conn = get_conn()
    rows = conn.execute(
        """
        SELECT universe_id, root_place_id, name, playing, is_watchlist
        FROM games
        ORDER BY is_watchlist DESC, playing DESC
        LIMIT ?
        """,
        (top_n,),
    ).fetchall()
    conn.close()

    now = datetime.now(timezone.utc)
    start = (now - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")
    ends = now.strftime("%Y-%m-%dT%H:%M:%SZ")

    sem = asyncio.Semaphore(5)

    async def fetch_one(row) -> List[tuple]:
        uid = int(row["universe_id"])
        async with sem:
            url = (
                "https://romonitorstats.com/api/v1/charts/get"
                f"?name=ccus&universeId={uid}&start={start}&ends={ends}&timeslice=half-hourly"
            )
            try:
                r = await client.get(url, headers=HEADERS, timeout=20)
                if r.status_code != 200:
                    return []
                payload = r.json()
                pts = []
                if isinstance(payload, list) and payload:
                    for ts, val in payload[0].get("data", {}).items():
                        if val is not None and isinstance(val, (int, float)) and val >= 0:
                            pts.append((uid, ts, int(val)))
                return pts
            except Exception:
                return []

    results = await asyncio.gather(*(fetch_one(r) for r in rows))
    all_pts = [pt for batch in results for pt in batch]
    games_ok = sum(1 for batch in results if batch)

    if all_pts:
        conn = get_conn()
        conn.executemany(
            "INSERT OR REPLACE INTO game_ccu (universe_id, ts, ccu) VALUES (?, ?, ?)",
            all_pts,
        )
        conn.commit()
        conn.close()

    _log_sync("game_history", "ok", f"fetched {len(all_pts)} pts across {games_ok}/{len(rows)} games")
    return {"games_fetched": games_ok, "points_saved": len(all_pts)}


async def collect_rblx_stock(client: httpx.AsyncClient) -> Dict[str, Any]:
    url = "https://query1.finance.yahoo.com/v8/finance/chart/RBLX?range=3y&interval=1d"
    r = await client.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    data = r.json()
    result = (data.get("chart") or {}).get("result") or []
    if not result:
        return {"prices_saved": 0}

    item = result[0]
    meta = item.get("meta") or {}
    timestamps = item.get("timestamp") or []
    quote = ((item.get("indicators") or {}).get("quote") or [{}])[0]

    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    vols = quote.get("volume") or []

    rows = []
    for i, ts in enumerate(timestamps):
        c = closes[i] if i < len(closes) else None
        if c is None:
            continue
        d = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        rows.append(
            (
                d,
                round(opens[i], 2) if i < len(opens) and opens[i] is not None else None,
                round(highs[i], 2) if i < len(highs) and highs[i] is not None else None,
                round(lows[i], 2) if i < len(lows) and lows[i] is not None else None,
                round(c, 2),
                int(vols[i]) if i < len(vols) and vols[i] is not None else 0,
            )
        )

    now = utc_now_iso()
    conn = get_conn()
    conn.executemany(
        """
        INSERT OR REPLACE INTO rblx_prices (trade_date, open, high, low, close, volume)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        rows,
    )

    price = meta.get("regularMarketPrice")
    prev_close = meta.get("chartPreviousClose")
    if len(rows) >= 2:
        last_close = rows[-1][4]
        prev_day_close = rows[-2][4]
        if price is None:
            price = last_close
        day_change_pct = round(((price - prev_day_close) / prev_day_close) * 100, 2) if prev_day_close else 0.0
    else:
        prev_day_close = prev_close or price
        day_change_pct = 0.0

    def pct_since(target_date: str) -> Optional[float]:
        for row in rows:
            if row[0] >= target_date:
                base = row[4]
                return round(((price - base) / base) * 100, 2) if base and price else None
        return None

    now_dt = datetime.now(timezone.utc)
    q_month = ((now_dt.month - 1) // 3) * 3 + 1
    qtd_start = f"{now_dt.year}-{q_month:02d}-01"
    ytd_start = f"{now_dt.year}-01-01"
    w1_start = (now_dt - timedelta(days=7)).strftime("%Y-%m-%d")
    m1_start = (now_dt - timedelta(days=30)).strftime("%Y-%m-%d")

    meta_pairs = [
        ("price", str(round(price, 2)) if price is not None else ""),
        ("prev_close", str(round(prev_day_close, 2)) if prev_day_close is not None else ""),
        ("day_change_pct", str(day_change_pct)),
        ("ret_1w", str(pct_since(w1_start) if pct_since(w1_start) is not None else "")),
        ("ret_1m", str(pct_since(m1_start) if pct_since(m1_start) is not None else "")),
        ("ret_qtd", str(pct_since(qtd_start) if pct_since(qtd_start) is not None else "")),
        ("ret_ytd", str(pct_since(ytd_start) if pct_since(ytd_start) is not None else "")),
        ("high_52w", str(round(meta.get("fiftyTwoWeekHigh", 0), 2))),
        ("low_52w", str(round(meta.get("fiftyTwoWeekLow", 0), 2))),
        ("volume", str(int(meta.get("regularMarketVolume") or 0))),
        ("currency", str(meta.get("currency") or "USD")),
        ("market_time", datetime.fromtimestamp(meta.get("regularMarketTime", 0), tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if meta.get("regularMarketTime") else now),
    ]
    conn.executemany(
        "INSERT OR REPLACE INTO rblx_meta (key, value, updated_at) VALUES (?, ?, ?)",
        [(k, v, now) for k, v in meta_pairs],
    )
    conn.commit()
    conn.close()
    _log_sync("rblx_stock", "ok", f"saved {len(rows)} daily prices, latest=${price}")
    return {"prices_saved": len(rows), "price": price}


def is_build_ai_fingerprint(g: Dict[str, Any]) -> bool:
    name = (g.get("name") or "").strip()
    desc = (g.get("description") or "").strip()
    if len(desc) < 40 or len(desc) > 320:
        return False
    low_name = name.lower()
    if (
        "'s place" in low_name
        or low_name.startswith("untitled")
        or "bez tytu" in low_name
        or "sin título" in low_name
        or "place number" in low_name
    ):
        return False
    if "this is your very own roblox creation" in desc.lower():
        return False
    if len(desc.splitlines()) > 2:
        return False
    if re.search(r"(https?://|discord|\.gg/|@[A-Za-z0-9_]+|#[A-Za-z]+)", desc, re.I):
        return False
    if not (desc[0].isupper() and desc[-1] in ".!"):
        return False
    words = desc.split()
    if len(words) < 8 or len(words) > 55:
        return False
    return True


async def _fetch_universes_throttled(client: httpx.AsyncClient, uids: List[int]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i in range(0, len(uids), 45):
        batch = uids[i : i + 45]
        url = f"https://games.roblox.com/v1/games?universeIds={','.join(str(x) for x in batch)}"
        for attempt in range(7):
            r = await client.get(url, headers=HEADERS, timeout=20)
            if r.status_code == 200:
                out.extend(r.json().get("data") or [])
                break
            if r.status_code == 429:
                await asyncio.sleep(5.0 * (attempt + 1))
            else:
                break
        await asyncio.sleep(0.75)
    return out


def _parse_iso_utc(ts_str: str) -> Optional[datetime]:
    if not ts_str:
        return None
    try:
        return datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
    except Exception:
        return None


async def collect_build_radar(client: httpx.AsyncClient, backfill_days: int = 24) -> Dict[str, Any]:
    conn = get_conn()
    max_stored = conn.execute("SELECT MAX(end_uid) FROM build_daily_velocity").fetchone()[0]
    existing_days = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT day, sampled_count FROM build_daily_velocity WHERE is_partial = 0"
        ).fetchall()
    }
    conn.close()

    low = int(max_stored or 10_787_000_000)
    step = 250_000
    high = low + step
    for _ in range(10):
        probe = await _fetch_universes_throttled(client, [high + k for k in range(5)])
        if probe:
            low = max(int(x["id"]) for x in probe)
            step *= 2
            high = low + step
        else:
            break

    lo_b, hi_b = low, high
    for _ in range(12):
        if hi_b - lo_b <= 2000:
            break
        mid = (lo_b + hi_b) // 2
        probe = await _fetch_universes_throttled(client, [mid + k * 50 for k in range(5)])
        if probe:
            lo_b = max(int(x["id"]) for x in probe)
        else:
            hi_b = mid
    frontier_uid = lo_b

    span_ids = 13_500_000
    grid_start = max(10_774_000_000, frontier_uid - span_ids)
    grid_uids = [int(grid_start + (frontier_uid - grid_start) * i / 149) for i in range(150)]
    grid_data = await _fetch_universes_throttled(client, grid_uids)

    anchors = []
    for item in grid_data:
        dt = _parse_iso_utc(item.get("created") or "")
        if dt:
            anchors.append((dt.timestamp(), int(item["id"])))
    anchors.sort(key=lambda x: x[0])
    if len(anchors) < 10:
        return {"error": "insufficient frontier anchors"}

    def interp_uid(target_epoch: float) -> int:
        if target_epoch <= anchors[0][0]:
            return anchors[0][1]
        if target_epoch >= anchors[-1][0]:
            return anchors[-1][1]
        for idx in range(1, len(anchors)):
            t0, u0 = anchors[idx - 1]
            t1, u1 = anchors[idx]
            if t0 <= target_epoch <= t1:
                frac = (target_epoch - t0) / max(1.0, (t1 - t0))
                return int(round(u0 + frac * (u1 - u0)))
        return anchors[-1][1]

    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")
    today_00 = datetime.strptime(today_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)

    days_to_sample = []
    velocity_rows = []
    for d_off in range(backfill_days, -1, -1):
        d_start_dt = today_00 - timedelta(days=d_off)
        d_str = d_start_dt.strftime("%Y-%m-%d")
        is_partial = 1 if d_str == today_str else 0
        s_uid = interp_uid(d_start_dt.timestamp())
        if is_partial:
            e_uid = frontier_uid
        else:
            d_end_dt = d_start_dt + timedelta(days=1)
            e_uid = interp_uid(d_end_dt.timestamp())
        if e_uid <= s_uid:
            continue
        new_cnt = e_uid - s_uid
        need_sample = (d_str not in existing_days) or (existing_days.get(d_str, 0) < 20) or (d_off <= 1)
        velocity_rows.append((d_str, s_uid, e_uid, new_cnt, is_partial))
        if need_sample:
            sample_uids = [int(s_uid + (e_uid - s_uid) * (k + 0.5) / 30) for k in range(30)]
            days_to_sample.append((d_str, s_uid, e_uid, new_cnt, is_partial, sample_uids))

    all_sample_uids = [u for _, _, _, _, _, su in days_to_sample for u in su]
    fetched_samples = await _fetch_universes_throttled(client, all_sample_uids) if all_sample_uids else []
    sample_by_uid = {int(x["id"]): x for x in fetched_samples}

    now_iso = utc_now_iso()
    conn = get_conn()

    for d_str, s_uid, e_uid, new_cnt, is_partial in velocity_rows:
        conn.execute(
            """
            INSERT INTO build_daily_velocity (day, start_uid, end_uid, new_universes, is_partial, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(day) DO UPDATE SET
                start_uid = excluded.start_uid,
                end_uid = excluded.end_uid,
                new_universes = excluded.new_universes,
                is_partial = excluded.is_partial,
                updated_at = excluded.updated_at
            """,
            (d_str, s_uid, e_uid, new_cnt, is_partial, now_iso),
        )

    def build_sample_tuple(g_obj: Dict[str, Any], fallback_day: str) -> tuple:
        uid = int(g_obj["id"])
        c_str = g_obj.get("created") or ""
        u_str = g_obj.get("updated") or ""
        c_dt = _parse_iso_utc(c_str)
        u_dt = _parse_iso_utc(u_str)
        diff_sec = (u_dt - c_dt).total_seconds() if (c_dt and u_dt) else 0
        it_30m = 1 if diff_sec >= 1800 else 0
        it_24h = 1 if diff_sec >= 86400 else 0
        is_ai = 1 if is_build_ai_fingerprint(g_obj) else 0
        return (
            uid,
            g_obj.get("rootPlaceId"),
            c_str[:10] if len(c_str) >= 10 else fallback_day,
            c_str,
            u_str,
            (g_obj.get("name") or "")[:120],
            (g_obj.get("description") or "")[:360],
            (g_obj.get("creator") or {}).get("name") or "",
            is_ai,
            int(g_obj.get("playing") or 0),
            int(g_obj.get("visits") or 0),
            int(g_obj.get("favoritedCount") or 0),
            it_30m,
            it_24h,
            now_iso,
        )

    sample_rows = []
    for d_str, s_uid, e_uid, new_cnt, is_partial, suids in days_to_sample:
        day_items = [sample_by_uid[u] for u in suids if u in sample_by_uid]
        if not day_items:
            continue
        ai_cnt = sum(1 for x in day_items if is_build_ai_fingerprint(x))
        share_pct = round(ai_cnt / len(day_items) * 100.0, 1)
        est_ai = int(round(new_cnt * (ai_cnt / len(day_items))))
        conn.execute(
            """
            UPDATE build_daily_velocity
            SET sampled_count = ?, build_ai_count = ?, build_ai_share_pct = ?, est_build_games = ?, updated_at = ?
            WHERE day = ?
            """,
            (len(day_items), ai_cnt, share_pct, est_ai, now_iso, d_str),
        )
        for item in day_items:
            sample_rows.append(build_sample_tuple(item, d_str))

    if sample_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO build_cohort_samples (
                universe_id, root_place_id, created_day, created_at, updated_at,
                name, description, creator_name, is_build_ai, playing, visits,
                favorited_count, iterated_30m, iterated_24h, last_checked_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            sample_rows,
        )

    cutoff_day = (today_00 - timedelta(days=2)).strftime("%Y-%m-%d")
    aged_uids = [
        int(r[0])
        for r in conn.execute(
            """
            SELECT universe_id FROM build_cohort_samples
            WHERE created_day <= ?
            ORDER BY last_checked_at ASC
            LIMIT 140
            """,
            (cutoff_day,),
        ).fetchall()
    ]
    conn.commit()
    conn.close()

    if aged_uids:
        refreshed = await _fetch_universes_throttled(client, aged_uids)
        refresh_tuples = [build_sample_tuple(x, cutoff_day) for x in refreshed]
        if refresh_tuples:
            conn = get_conn()
            conn.executemany(
                """
                INSERT OR REPLACE INTO build_cohort_samples (
                    universe_id, root_place_id, created_day, created_at, updated_at,
                    name, description, creator_name, is_build_ai, playing, visits,
                    favorited_count, iterated_30m, iterated_24h, last_checked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                refresh_tuples,
            )
            conn.commit()
            conn.close()

    _log_sync("build_radar", "ok", f"frontier={frontier_uid:,}, sampled_days={len(days_to_sample)}, new_samples={len(sample_rows)}")
    return {"frontier_uid": frontier_uid, "sampled_days": len(days_to_sample), "samples_saved": len(sample_rows)}


async def run_full_sync(include_game_history: bool = True) -> Dict[str, Any]:
    summary: Dict[str, Any] = {"started_at": utc_now_iso()}
    async with httpx.AsyncClient(follow_redirects=True) as client:
        try:
            summary["platform"] = await collect_platform_ccu(client, days=14)
        except Exception as e:
            _log_sync("platform_ccu", "error", str(e))
            summary["platform"] = {"error": str(e)}

        try:
            summary["rotrends_1y"] = await collect_rotrends_1y_history(client)
        except Exception as e:
            _log_sync("rotrends_1y", "error", str(e))
            summary["rotrends_1y"] = {"error": str(e)}

        try:
            summary["games"] = await collect_roblox_games(client)
        except Exception as e:
            _log_sync("roblox_games", "error", str(e))
            summary["games"] = {"error": str(e)}

        if include_game_history:
            try:
                summary["game_history"] = await collect_top_games_history(client, top_n=35, days=14)
            except Exception as e:
                _log_sync("game_history", "error", str(e))
                summary["game_history"] = {"error": str(e)}

        try:
            summary["rblx_stock"] = await collect_rblx_stock(client)
        except Exception as e:
            _log_sync("rblx_stock", "error", str(e))
            summary["rblx_stock"] = {"error": str(e)}

        try:
            summary["build_radar"] = await collect_build_radar(client)
        except Exception as e:
            _log_sync("build_radar", "error", str(e))
            summary["build_radar"] = {"error": str(e)}

    summary["finished_at"] = utc_now_iso()
    return summary
