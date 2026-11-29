from contextlib import contextmanager
import json
import os
import sqlite3
from datetime import datetime
from typing import Any, Dict, Iterator, List, Optional, Tuple

from fare import analyze_trips_fares, predict_exit_fare
from metro_graph import (
    compute_station_pass_stats,
    find_fastest_route,
    parse_transfer_text,
)

# 默认使用独立测试库，正式上线时可通过环境变量 SUBWAY_DB_PATH=subway.db 或直接改此处切换
TEST_DB_NAME = "subway_test.db"
PROD_DB_NAME = "subway.db"
DB_NAME = os.getenv("SUBWAY_DB_PATH", TEST_DB_NAME)


def _resolve_db_path(db_path: Optional[str] = None) -> str:
    """动态解析数据库路径：显式传参优先，其次读取环境变量 SUBWAY_DB_PATH，最后回退 DB_NAME。"""
    if db_path is not None:
        return db_path
    return os.getenv("SUBWAY_DB_PATH", DB_NAME)


@contextmanager
def get_connection(db_path: Optional[str] = None) -> Iterator[sqlite3.Connection]:
    """获取 SQLite 连接，启用 Row 字典访问并在退出时自动提交与关闭连接。"""
    conn = sqlite3.connect(_resolve_db_path(db_path))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[str] = None) -> None:
    """初始化数据库、trips 表及查询/去重索引，并兼容旧表字段平滑升级。"""
    resolved = _resolve_db_path(db_path)
    db_dir = os.path.dirname(os.path.abspath(resolved))
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    with get_connection(resolved) as conn:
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
                passed_stations TEXT DEFAULT NULL,
                route_lines TEXT DEFAULT NULL,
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
        if "passed_stations" not in existing_cols:
            conn.execute("ALTER TABLE trips ADD COLUMN passed_stations TEXT DEFAULT NULL")
        if "route_lines" not in existing_cols:
            conn.execute("ALTER TABLE trips ADD COLUMN route_lines TEXT DEFAULT NULL")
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


def get_current_trip(db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """获取当前 status=0（行程中）的最新一条记录，不存在时返回 None。"""
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, entry_time, entry_station, exit_time, exit_station,
                   amount, original_price, discount, transfer_stations,
                   passed_stations, route_lines, status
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
    db_path: Optional[str] = None,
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
    db_path: Optional[str] = None,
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

        passed_stations_json: Optional[str] = None
        route_lines_json: Optional[str] = None
        if final_status == 1 and resolved_entry_station and exit_station:
            via_list = parse_transfer_text(clean_transfers)
            route = find_fastest_route(resolved_entry_station, exit_station, via_transfers=via_list)
            if route["found"]:
                passed_stations_json = json.dumps(route["stations"], ensure_ascii=False)
                route_lines_json = json.dumps(route["lines"], ensure_ascii=False)
                if clean_transfers is None and route["transfers"]:
                    clean_transfers = "、".join(route["transfers"])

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
                passed_stations = ?,
                route_lines = ?,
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
                passed_stations_json,
                route_lines_json,
                final_status,
                trip_id,
            ),
        )

    # 出站完成后，按广佛地铁月度累计优惠规则统一重算原价与优惠（同时避免异常输入误标省钱）
    if final_status == 1:
        recalculate_route_discounts(db_path)

    return int(trip_id)


def get_recent_trips(limit: int = 5, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """获取最近已完成的行程记录（用于在页面底部核对历史记录）。"""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, entry_time, entry_station, exit_time, exit_station,
                   amount, original_price, discount, transfer_stations,
                   passed_stations, route_lines, status
            FROM trips
            WHERE status = 1
            ORDER BY entry_time DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_all_completed_trips(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    """按时间正序获取全部已完成行程，供路线推演与月度优惠计算使用。"""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, entry_time, entry_station, exit_time, exit_station,
                   amount, original_price, discount, transfer_stations,
                   passed_stations, route_lines, status
            FROM trips
            WHERE status = 1
            ORDER BY entry_time ASC, id ASC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def backfill_trip_routes(db_path: Optional[str] = None, force: bool = False) -> int:
    """
    为历史已完成行程批量推演并回填 passed_stations、route_lines（及原为空的 transfer_stations）。
    - force=False 时仅处理 passed_stations 为空的记录；
    - force=True 时全量重算；
    - 若行程已有手动填写的 transfer_stations，严格尊重原换乘站做切片推演。
    返回成功回填的行数。
    """
    init_db(db_path)
    condition = "" if force else "AND (passed_stations IS NULL OR passed_stations = '')"

    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT id, entry_station, exit_station, transfer_stations
            FROM trips
            WHERE status = 1
              AND entry_station IS NOT NULL
              AND exit_station IS NOT NULL
              {condition}
            ORDER BY id ASC
            """
        ).fetchall()

        updated = 0
        cursor = conn.cursor()
        for row in rows:
            existing_transfers = (row["transfer_stations"] or "").strip()
            via_list = parse_transfer_text(existing_transfers)
            route = find_fastest_route(
                row["entry_station"],
                row["exit_station"],
                via_transfers=via_list,
            )
            if not route["found"]:
                continue

            passed_json = json.dumps(route["stations"], ensure_ascii=False)
            lines_json = json.dumps(route["lines"], ensure_ascii=False)
            final_transfers = (
                existing_transfers
                if existing_transfers
                else ("、".join(route["transfers"]) if route["transfers"] else None)
            )

            cursor.execute(
                """
                UPDATE trips
                SET passed_stations = ?,
                    route_lines = ?,
                    transfer_stations = ?
                WHERE id = ?
                """,
                (passed_json, lines_json, final_transfers, row["id"]),
            )
            updated += cursor.rowcount

    return updated


def recalculate_route_discounts(db_path: Optional[str] = None) -> int:
    """
    基于广佛地铁「自然月满80打8折、满200打5折」官方规则，
    统一重算全部已完成行程的 original_price 与 discount：
    - 能识别单次新路线在8折/5折档下实际省下的金额；
    - 对不符合规则的异常低价/错填金额，不误标为优惠（discount 置 NULL）。
    """
    trips = get_all_completed_trips(db_path)
    if not trips:
        return 0

    analysis = analyze_trips_fares(trips)
    per_trip = analysis["per_trip"]

    updated = 0
    with get_connection(db_path) as conn:
        cursor = conn.cursor()
        for trip_id, info in per_trip.items():
            cursor.execute(
                """
                UPDATE trips
                SET original_price = ?, discount = ?
                WHERE id = ?
                """,
                (info["original_price"], info["discount"], trip_id),
            )
            updated += cursor.rowcount
    return updated


def get_fare_prediction(
    entry_station: str,
    exit_station: str,
    db_path: Optional[str] = None,
    target_month: Optional[str] = None,
) -> Dict[str, Any]:
    """结合历史路线标准票价与本月累计实付金额，预测本次出站的精确扣费。"""
    trips = get_all_completed_trips(db_path)
    return predict_exit_fare(entry_station, exit_station, trips, target_month=target_month)


def get_known_stations(
    fallback_stations: List[str],
    db_path: Optional[str] = None,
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
    db_path: Optional[str] = None,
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
    backfilled_routes = backfill_trip_routes(db_path)
    return {
        "inserted": inserted_count,
        "duplicates": duplicate_count,
        "updated_discounts": updated_discounts,
        "backfilled_routes": backfilled_routes,
    }


def get_basic_stats(db_path: Optional[str] = None) -> Dict[str, Any]:
    """
    汇总统计数据（含最快路线推演的全站经过统计 + 广佛月度阶梯优惠核验）：
    - total_trips: 总乘坐次数
    - total_amount: 累计消费金额
    - total_discount: 累计优惠省钱金额（已剔除异常录入）
    - station_stats: 各站点的总经过次数、进站、出站、途经中间站、换乘次数
    - route_details: 每笔行程的推演最快路线与中间站明细
    - anomalies: 与广佛阶梯票价规则不符的异常记录列表
    """
    trips = get_all_completed_trips(db_path)
    fare_analysis = analyze_trips_fares(trips)
    station_stats, route_details = compute_station_pass_stats(trips)

    total_trips = len(trips)
    total_amount = round(sum(float(t["amount"]) for t in trips if t.get("amount") is not None), 2)
    total_discount = round(
        sum(float(r["discount"]) for r in fare_analysis["per_trip"].values() if r.get("discount") is not None),
        2,
    )

    return {
        "total_trips": total_trips,
        "total_amount": total_amount,
        "total_discount": total_discount,
        "station_stats": station_stats,
        "route_details": list(reversed(route_details)),
        "anomalies": fare_analysis["anomalies"],
    }
