from contextlib import contextmanager
import os
import sqlite3
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional, Tuple

# 默认使用独立测试库，正式上线时可通过环境变量 SUBWAY_DB_PATH=subway.db 或直接改此处切换
TEST_DB_NAME = "subway_test.db"
PROD_DB_NAME = "subway.db"
DB_NAME = os.getenv("SUBWAY_DB_PATH", TEST_DB_NAME)


@contextmanager
def get_connection(db_path: str = DB_NAME) -> Iterator[sqlite3.Connection]:
    """获取 SQLite 连接，启用 Row 字典访问并在退出时自动提交与关闭连接。"""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str = DB_NAME) -> None:
    """初始化数据库、trips 表及查询/去重索引，并兼容旧表字段平滑升级。"""
    db_dir = os.path.dirname(os.path.abspath(db_path))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    with get_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_time TEXT NOT NULL,
                entry_station TEXT NOT NULL,
                exit_time TEXT DEFAULT NULL,
                exit_station TEXT DEFAULT NULL,
                amount REAL DEFAULT NULL,
                original_price REAL DEFAULT NULL,
                discount REAL DEFAULT NULL,
                transfer_stations TEXT DEFAULT NULL,
                status INTEGER NOT NULL DEFAULT 0
            )
            """
        )

        # 兼容旧版数据库：若缺少新字段则自动补齐
        existing_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(trips)").fetchall()
        }
        if "original_price" not in existing_cols:
            conn.execute("ALTER TABLE trips ADD COLUMN original_price REAL DEFAULT NULL")
        if "discount" not in existing_cols:
            conn.execute("ALTER TABLE trips ADD COLUMN discount REAL DEFAULT NULL")
        if "transfer_stations" not in existing_cols:
            conn.execute("ALTER TABLE trips ADD COLUMN transfer_stations TEXT DEFAULT NULL")
        if "status" not in existing_cols:
            conn.execute("ALTER TABLE trips ADD COLUMN status INTEGER NOT NULL DEFAULT 1")

        # 为进出站路线查询建立复合索引，保证出站界面快捷金额查询毫秒级响应
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_trips_route_status
            ON trips (entry_station, exit_station, status)
            """
        )

        # 为已完成行程建立部分唯一索引，支持 PDF 重复导入时自动去重
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_trips_unique_completed
            ON trips (entry_time, entry_station, exit_time, exit_station, amount)
            WHERE status = 1
            """
        )


def get_current_trip(db_path: str = DB_NAME) -> Optional[Dict[str, Any]]:
    """获取当前 status=0（行程中）的最新一条记录，不存在时返回 None。"""
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, entry_time, entry_station, exit_time, exit_station,
                   amount, original_price, discount, transfer_stations, status
            FROM trips
            WHERE status = 0
            ORDER BY id DESC
            LIMIT 1
            """
        ).fetchone()
        return dict(row) if row else None


def get_route_history_amounts(
    entry_station: str,
    exit_station: str,
    db_path: str = DB_NAME,
) -> List[float]:
    """
    查询历史已完成行程中，指定起点 -> 终点出现过的不同扣费金额（升序去重）。
    用于出站界面渲染一键快捷金额按钮。
    """
    if not entry_station or not exit_station:
        return []

    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT amount
            FROM trips
            WHERE status = 1
              AND entry_station = ?
              AND exit_station = ?
              AND amount IS NOT NULL
            ORDER BY amount ASC
            """,
            (entry_station, exit_station),
        ).fetchall()
        return [round(float(row["amount"]), 2) for row in rows]


def _infer_fare_and_discount(
    conn: sqlite3.Connection,
    entry_station: Optional[str],
    exit_station: Optional[str],
    amount: Optional[float],
    exclude_trip_id: Optional[int] = None,
) -> Tuple[Optional[float], Optional[float]]:
    """
    根据历史最高金额推导标准票价 (original_price) 与优惠减免 (discount)：
    - 若历史记录中存在该路线（entry_station -> exit_station）的最高金额：
      以历史最高金额作为标准票价（若本次实付更高则取本次实付，避免出现负优惠），
      discount = original_price - amount。
    - 若找不到该路线的历史记录，则均返回 None，留待后续统一清洗。
    """
    if not entry_station or not exit_station or amount is None:
        return None, None

    if exclude_trip_id is not None:
        row = conn.execute(
            """
            SELECT MAX(amount) AS max_amount
            FROM trips
            WHERE status = 1
              AND entry_station = ?
              AND exit_station = ?
              AND amount IS NOT NULL
              AND id != ?
            """,
            (entry_station, exit_station, exclude_trip_id),
        ).fetchone()
    else:
        row = conn.execute(
            """
            SELECT MAX(amount) AS max_amount
            FROM trips
            WHERE status = 1
              AND entry_station = ?
              AND exit_station = ?
              AND amount IS NOT NULL
            """,
            (entry_station, exit_station),
        ).fetchone()

    if not row or row["max_amount"] is None:
        return None, None

    hist_max = round(float(row["max_amount"]), 2)
    actual_amount = round(float(amount), 2)
    original_price = max(hist_max, actual_amount)
    discount = round(original_price - actual_amount, 2)
    return original_price, discount


def create_or_update_trip(
    trip_id: Optional[int] = None,
    entry_station: Optional[str] = None,
    entry_time: Optional[str] = None,
    exit_station: Optional[str] = None,
    exit_time: Optional[str] = None,
    amount: Optional[float] = None,
    transfer_stations: Optional[str] = None,
    status: Optional[int] = None,
    db_path: str = DB_NAME,
) -> int:
    """
    插入新进站记录或更新出站结算记录：
    - 当 trip_id 为 None 时：插入一条新的进站记录（默认 status=0）。
    - 当 trip_id 不为 None 时：更新出站信息（默认 status=1），并自动推导 original_price 与 discount。
    返回受影响记录的 id。
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with get_connection(db_path) as conn:
        cursor = conn.cursor()

        if trip_id is None:
            if not entry_station:
                raise ValueError("创建进站记录时必须提供 entry_station。")
            final_entry_time = entry_time or now_str
            final_status = 0 if status is None else status

            cursor.execute(
                """
                INSERT INTO trips (entry_time, entry_station, status)
                VALUES (?, ?, ?)
                """,
                (final_entry_time, entry_station, final_status),
            )
            return int(cursor.lastrowid)

        # 若调用方未传入 entry_station，则从数据库查出当前行程的进站站点用于票价推导
        resolved_entry_station = entry_station
        if not resolved_entry_station:
            trip_row = conn.execute(
                "SELECT entry_station FROM trips WHERE id = ?",
                (trip_id,),
            ).fetchone()
            if trip_row:
                resolved_entry_station = trip_row["entry_station"]

        final_exit_time = exit_time or now_str
        final_status = 1 if status is None else status
        clean_transfers = transfer_stations.strip() if isinstance(transfer_stations, str) else None
        if clean_transfers == "":
            clean_transfers = None

        original_price, discount = _infer_fare_and_discount(
            conn=conn,
            entry_station=resolved_entry_station,
            exit_station=exit_station,
            amount=amount,
            exclude_trip_id=trip_id,
        )

        cursor.execute(
            """
            UPDATE trips
            SET exit_time = ?,
                exit_station = ?,
                amount = ?,
                original_price = ?,
                discount = ?,
                transfer_stations = ?,
                status = ?
            WHERE id = ?
            """,
            (
                final_exit_time,
                exit_station,
                amount,
                original_price,
                discount,
                clean_transfers,
                final_status,
                trip_id,
            ),
        )
        return int(trip_id)


def get_recent_trips(limit: int = 5, db_path: str = DB_NAME) -> List[Dict[str, Any]]:
    """获取最近已完成的行程记录（用于在页面底部核对历史记录）。"""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, entry_time, entry_station, exit_time, exit_station,
                   amount, original_price, discount, transfer_stations, status
            FROM trips
            WHERE status = 1
            ORDER BY entry_time DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def recalculate_route_discounts(db_path: str = DB_NAME) -> int:
    """
    批量回填已完成行程的 original_price 与 discount：
    以每条「起点 -> 终点」历史最高实付金额作为原价，计算每趟车省下的优惠金额。
    返回更新的行数。
    """
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            UPDATE trips
            SET original_price = (
                    SELECT ROUND(MAX(t2.amount), 2)
                    FROM trips t2
                    WHERE t2.status = 1
                      AND t2.entry_station = trips.entry_station
                      AND t2.exit_station = trips.exit_station
                      AND t2.amount IS NOT NULL
                ),
                discount = ROUND(
                    (
                        SELECT MAX(t2.amount)
                        FROM trips t2
                        WHERE t2.status = 1
                          AND t2.entry_station = trips.entry_station
                          AND t2.exit_station = trips.exit_station
                          AND t2.amount IS NOT NULL
                    ) - trips.amount,
                    2
                )
            WHERE status = 1
              AND entry_station IS NOT NULL
              AND exit_station IS NOT NULL
              AND amount IS NOT NULL
            """
        )
        return cursor.rowcount


def get_known_stations(
    fallback_stations: List[str],
    db_path: str = DB_NAME,
) -> List[str]:
    """
    合并历史行程中出现过的站点（按频次降序）与默认兜底站点，
    确保冷启动导入 PDF 后，常用站点自动出现在打卡下拉列表中。
    """
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT station, COUNT(*) AS freq
            FROM (
                SELECT entry_station AS station FROM trips WHERE entry_station IS NOT NULL
                UNION ALL
                SELECT exit_station AS station FROM trips WHERE exit_station IS NOT NULL
            )
            GROUP BY station
            ORDER BY freq DESC, station ASC
            """
        ).fetchall()

    stations = [row["station"] for row in rows if row["station"]]
    seen = set(stations)
    for st_name in fallback_stations:
        if st_name not in seen:
            stations.append(st_name)
            seen.add(st_name)
    return stations


def bulk_insert_completed_trips(
    records: List[Tuple[str, str, str, str, float]],
    db_path: str = DB_NAME,
) -> Dict[str, int]:
    """
    批量写入已完成的历史行程（status=1），自动去重并回填原价与优惠。
    records 每项格式为 (entry_time, entry_station, exit_time, exit_station, amount)。
    """
    init_db(db_path)
    inserted_count = 0
    duplicate_count = 0

    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        for record in records:
            cursor.execute(
                """
                INSERT OR IGNORE INTO trips (
                    entry_time, entry_station, exit_time, exit_station,
                    amount, original_price, discount, transfer_stations, status
                )
                VALUES (?, ?, ?, ?, ?, NULL, NULL, NULL, 1)
                """,
                record,
            )
            if cursor.rowcount == 1:
                inserted_count += 1
            else:
                duplicate_count += 1

    updated_discounts = recalculate_route_discounts(db_path)
    return {
        "inserted": inserted_count,
        "duplicates": duplicate_count,
        "updated_discounts": updated_discounts,
    }


def get_basic_stats(db_path: str = DB_NAME) -> Dict[str, Any]:
    """
    汇总第 1 阶段基础统计数据（仅统计已完成行程与首尾站点，不含中间途经站）：
    - total_trips: 总乘坐次数
    - total_amount: 累计消费金额
    - total_discount: 累计优惠省钱金额
    - endpoint_stats: 各站点的进站次数、出站次数、首尾合计次数
    """
    with get_connection(db_path) as conn:
        summary = conn.execute(
            """
            SELECT
                COUNT(*) AS total_trips,
                COALESCE(ROUND(SUM(amount), 2), 0.0) AS total_amount,
                COALESCE(ROUND(SUM(COALESCE(discount, 0)), 2), 0.0) AS total_discount
            FROM trips
            WHERE status = 1
            """
        ).fetchone()

        station_rows = conn.execute(
            """
            SELECT
                station,
                SUM(is_entry) AS entry_count,
                SUM(is_exit) AS exit_count,
                COUNT(*) AS total_count
            FROM (
                SELECT entry_station AS station, 1 AS is_entry, 0 AS is_exit
                FROM trips
                WHERE status = 1 AND entry_station IS NOT NULL
                UNION ALL
                SELECT exit_station AS station, 0 AS is_entry, 1 AS is_exit
                FROM trips
                WHERE status = 1 AND exit_station IS NOT NULL
            )
            GROUP BY station
            ORDER BY total_count DESC, entry_count DESC, station ASC
            """
        ).fetchall()

    return {
        "total_trips": int(summary["total_trips"]) if summary else 0,
        "total_amount": float(summary["total_amount"]) if summary else 0.0,
        "total_discount": float(summary["total_discount"]) if summary else 0.0,
        "endpoint_stats": [dict(r) for r in station_rows],
    }
