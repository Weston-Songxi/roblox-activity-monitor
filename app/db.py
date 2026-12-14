import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
REPORTS_DIR = BASE_DIR / "reports"
DB_PATH = DATA_DIR / "roblox_monitor.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_db() -> None:
    conn = get_conn()
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS platform_ccu (
            ts TEXT PRIMARY KEY,
            ccu INTEGER NOT NULL,
            source TEXT DEFAULT 'romonitor'
        );

        CREATE TABLE IF NOT EXISTS platform_daily_peak (
            day TEXT PRIMARY KEY,
            peak_ts TEXT,
            peak_ccu INTEGER NOT NULL,
            top_game_name TEXT,
            source TEXT DEFAULT 'romonitor'
        );

        CREATE TABLE IF NOT EXISTS platform_daily_1y (
            day TEXT PRIMARY KEY,
            avg_ccu INTEGER NOT NULL,
            peak_ccu INTEGER NOT NULL,
            min_ccu INTEGER NOT NULL,
            points INTEGER DEFAULT 0,
            source TEXT DEFAULT 'rotrends'
        );

        CREATE TABLE IF NOT EXISTS quarterly_official_history (
            quarter TEXT PRIMARY KEY,
            sort_order INTEGER NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            status TEXT NOT NULL,
            bookings_m REAL,
            bookings_yoy REAL,
            dau_m REAL,
            hours_b REAL,
            official_acu_m REAL
        );

        CREATE TABLE IF NOT EXISTS games (
            universe_id INTEGER PRIMARY KEY,
            root_place_id INTEGER,
            name TEXT NOT NULL,
            prev_name TEXT,
            name_changed_at TEXT,
            creator_name TEXT,
            genre TEXT,
            playing INTEGER DEFAULT 0,
            visits INTEGER DEFAULT 0,
            favorited_count INTEGER DEFAULT 0,
            updated_at TEXT,
            top_playing_rank INTEGER,
            top_earning_rank INTEGER,
            prev_top_earning_rank INTEGER,
            up_coming_rank INTEGER,
            trending_rank INTEGER,
            is_watchlist INTEGER DEFAULT 0,
            created_at TEXT,
            last_synced_at TEXT
        );

        CREATE TABLE IF NOT EXISTS game_ccu (
            universe_id INTEGER NOT NULL,
            ts TEXT NOT NULL,
            ccu INTEGER NOT NULL,
            PRIMARY KEY (universe_id, ts)
        );
        CREATE INDEX IF NOT EXISTS idx_game_ccu_ts ON game_ccu(ts);
        CREATE INDEX IF NOT EXISTS idx_game_ccu_uid_ts ON game_ccu(universe_id, ts);

        CREATE TABLE IF NOT EXISTS game_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            universe_id INTEGER,
            game_name TEXT,
            title TEXT NOT NULL,
            detail TEXT,
            detected_at TEXT NOT NULL,
            unique_key TEXT UNIQUE
        );

        CREATE TABLE IF NOT EXISTS catalyst_calendar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_date TEXT NOT NULL,
            title TEXT NOT NULL,
            category TEXT DEFAULT 'game_update',
            impact TEXT DEFAULT 'high',
            notes TEXT,
            is_custom INTEGER DEFAULT 0,
            unique_key TEXT UNIQUE
        );

        CREATE TABLE IF NOT EXISTS rblx_prices (
            trade_date TEXT PRIMARY KEY,
            open REAL,
            high REAL,
            low REAL,
            close REAL NOT NULL,
            volume INTEGER
        );

        CREATE TABLE IF NOT EXISTS rblx_meta (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS bookings_consensus (
            quarter TEXT PRIMARY KEY,
            sort_order INTEGER NOT NULL,
            status TEXT NOT NULL,
            actual_bookings_m REAL,
            guidance_low_m REAL,
            guidance_high_m REAL,
            consensus_bookings_m REAL,
            yoy_pct REAL,
            dau_m REAL,
            hours_engaged_b REAL,
            implied_acu_m REAL,
            notes TEXT,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS weekly_reports (
            week_start TEXT PRIMARY KEY,
            week_end TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            summary_json TEXT NOT NULL,
            markdown_content TEXT NOT NULL,
            file_path TEXT
        );

        CREATE TABLE IF NOT EXISTS sync_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_name TEXT NOT NULL,
            status TEXT NOT NULL,
            detail TEXT,
            ran_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS build_daily_velocity (
            day TEXT PRIMARY KEY,
            start_uid INTEGER NOT NULL,
            end_uid INTEGER NOT NULL,
            new_universes INTEGER NOT NULL,
            is_partial INTEGER DEFAULT 0,
            sampled_count INTEGER DEFAULT 0,
            build_ai_count INTEGER DEFAULT 0,
            build_ai_share_pct REAL DEFAULT 0,
            est_build_games INTEGER DEFAULT 0,
            updated_at TEXT
        );

        CREATE TABLE IF NOT EXISTS build_cohort_samples (
            universe_id INTEGER PRIMARY KEY,
            root_place_id INTEGER,
            created_day TEXT NOT NULL,
            created_at TEXT,
            updated_at TEXT,
            name TEXT,
            description TEXT,
            creator_name TEXT,
            is_build_ai INTEGER DEFAULT 0,
            playing INTEGER DEFAULT 0,
            visits INTEGER DEFAULT 0,
            favorited_count INTEGER DEFAULT 0,
            iterated_30m INTEGER DEFAULT 0,
            iterated_24h INTEGER DEFAULT 0,
            last_checked_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_build_samples_day ON build_cohort_samples(created_day);
        """
    )

    try:
        cur.execute("ALTER TABLE games ADD COLUMN created_at TEXT;")
    except Exception:
        pass

    now = utc_now_iso()

    seed_consensus = [
        (
            "Q1 2026",
            1,
            "actual",
            1700.0,
            None,
            None,
            1680.0,
            43.0,
            132.0,
            31.0,
            14.35,
            "实际业绩：Bookings +43% YoY，DAU 132M (+35%)，Hours 31B (+43%)",
            now,
        ),
        (
            "Q2 2026",
            2,
            "actual",
            1600.0,
            1600.0,
            1650.0,
            1635.0,
            8.0,
            123.0,
            29.0,
            13.28,
            "实际业绩：落于指引下沿，受发现算法调整及高基数切换影响",
            now,
        ),
        (
            "Q3 2026",
            3,
            "actual",
            1697.0,
            1580.0,
            1650.0,
            1630.0,
            -12.0,
            138.0,
            33.9,
            15.35,
            "实际业绩：超指引上限（$1.58B-$1.65B），环比 Q2 DAU +12%、时长 +17%",
            now,
        ),
        (
            "Q4 2026E",
            4,
            "consensus",
            None,
            1890.0,
            2000.0,
            2010.0,
            -12.5,
            142.0,
            35.5,
            16.08,
            "公司指引 $1.89B-$2.00B (-10%~-15% YoY)，市场一致预期约 $2.01B（可自行校准）",
            now,
        ),
        (
            "FY 2026E",
            5,
            "consensus",
            None,
            6887.0,
            6997.0,
            7007.0,
            None,
            134.0,
            129.4,
            14.77,
            "全年隐含 Bookings 预期（Q1-Q3 实际 + Q4 一致预期；营收一致预期约 $7.48B）",
            now,
        ),
        (
            "FY 2027E",
            6,
            "consensus",
            None,
            None,
            None,
            7918.0,
            13.0,
            148.0,
            144.0,
            16.44,
            "华尔街一致预期重回约 +13% 增长（偏保守买方/Jefferies 约 +5%，可按需编辑）",
            now,
        ),
    ]
    cur.executemany(
        """
        INSERT OR IGNORE INTO bookings_consensus (
            quarter, sort_order, status, actual_bookings_m, guidance_low_m,
            guidance_high_m, consensus_bookings_m, yoy_pct, dau_m,
            hours_engaged_b, implied_acu_m, notes, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        seed_consensus,
    )

    seed_catalysts = [
        ("2026-11-26", "美国感恩节假期周 (Thanksgiving)", "holiday", "high", "欧美学区放假，工作日基数显著抬升", "seed-thanksgiving-2026"),
        ("2026-12-02", "Roblox Web Play (Chrome 网页直玩公测)", "platform", "medium", "Windows/macOS/Android 浏览器免安装直玩公测上线", "seed-webplay-2026"),
        ("2026-12-03", "Roblox 首次 'Plus Days' 全员福利 (12/3–12/7)", "platform", "high", "全员限时免费体验 Roblox Plus：Robux 消费9折 + 每款游戏1个免费私服", "seed-plusdays-2026"),
        ("2026-12-05", "12月首波冬季大更潮 (Adopt Me! / Steal An Egg / Snipe)", "game_update", "high", "Adopt Me! 圣诞大更创207万历史新高；Steal An Egg Update 16 冲628万；Snipe For Animals 破86万", "seed-dec5-wave-2026"),
        ("2026-12-12", "99 Nights in the Forest 圣诞周更启动", "game_update", "high", "感恩节挑战收官后开启圣诞系列大更，关注周六脉冲弹性", "seed-99nights-xmas-2026"),
        ("2026-12-15", "Blox Fruits 圣诞冬季大版本（预计12月中旬）", "game_update", "high", "常青RPG大作冬季岛屿/Boss/抽卡更新，高变现驱动", "seed-bloxfruits-xmas-2026"),
        ("2026-12-19", "欧美圣诞寒假高峰窗口 (Winter Break)", "holiday", "high", "12/19–1/3 欧美学生全面放假，全年最高活跃与 Bookings 冲刺期", "seed-winterbreak-2026"),
    ]
    cur.executemany(
        """
        INSERT OR IGNORE INTO catalyst_calendar (
            event_date, title, category, impact, notes, unique_key
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        seed_catalysts,
    )

    seed_quarterly_3y = [
        ("Q4 2023", 1, "2023-10-01", "2023-12-31", "actual", 1126.8, 25.0, 71.5, 15.5, 7.02),
        ("Q1 2024", 2, "2024-01-01", "2024-03-31", "actual", 923.8, 19.0, 77.7, 16.7, 7.65),
        ("Q2 2024", 3, "2024-04-01", "2024-06-30", "actual", 955.2, 22.0, 79.5, 17.4, 7.97),
        ("Q3 2024", 4, "2024-07-01", "2024-09-30", "actual", 1128.5, 34.0, 88.9, 20.7, 9.38),
        ("Q4 2024", 5, "2024-10-01", "2024-12-31", "actual", 1361.6, 21.0, 85.3, 18.7, 8.47),
        ("Q1 2025", 6, "2025-01-01", "2025-03-31", "actual", 1207.0, 31.0, 97.8, 21.7, 10.05),
        ("Q2 2025", 7, "2025-04-01", "2025-06-30", "actual", 1438.0, 51.0, 111.8, 27.4, 12.55),
        ("Q3 2025", 8, "2025-07-01", "2025-09-30", "actual", 1922.0, 70.0, 151.5, 39.6, 17.93),
        ("Q4 2025", 9, "2025-10-01", "2025-12-31", "actual", 2220.0, 63.0, 144.0, 35.0, 15.85),
        ("Q1 2026", 10, "2026-01-01", "2026-03-31", "actual", 1700.0, 43.0, 132.0, 31.0, 14.35),
        ("Q2 2026", 11, "2026-04-01", "2026-06-30", "actual", 1600.0, 8.0, 123.0, 29.0, 13.28),
        ("Q3 2026", 12, "2026-07-01", "2026-09-30", "actual", 1697.0, -12.0, 138.0, 33.9, 15.35),
        ("Q4 2026E", 13, "2026-10-01", "2026-12-31", "consensus", 2010.0, -12.5, 142.0, 35.5, 16.08),
    ]
    cur.executemany(
        """
        INSERT OR IGNORE INTO quarterly_official_history (
            quarter, sort_order, start_date, end_date, status,
            bookings_m, bookings_yoy, dau_m, hours_b, official_acu_m
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        seed_quarterly_3y,
    )

    conn.commit()
    conn.close()
