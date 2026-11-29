"""
广佛地铁线网拓扑与最快路线推演模块。
从 metro_topology.json 加载线网拓扑与站点别名映射，
基于带线路状态的 Dijkstra 算法（每站运行耗时 + 换乘罚时）计算最快路线，
用于推演途经中间站、换乘站，并统计全网各站点的真实经过次数。
"""

import heapq
import json
import os
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

TOPOLOGY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "metro_topology.json")


def _load_topology(filepath: str = TOPOLOGY_FILE) -> Dict[str, Any]:
    """从独立的 metro_topology.json 加载广佛地铁线网拓扑配置。"""
    with open(filepath, "r", encoding="utf-8") as f:
        return json.load(f)


_TOPOLOGY = _load_topology()

METRO_LINES: Dict[str, List[str]] = _TOPOLOGY["lines"]
RING_LINES = set(_TOPOLOGY.get("ring_lines", []))
LINE_STEP_MINUTES: Dict[str, float] = {
    k: float(v) for k, v in _TOPOLOGY.get("line_step_minutes", {}).items()
}
DEFAULT_STEP_MINUTES: float = float(_TOPOLOGY.get("default_step_minutes", 2.4))
DEFAULT_TRANSFER_PENALTY: float = float(_TOPOLOGY.get("default_transfer_penalty", 5.0))
TRAM_TRANSFER_PENALTY: float = float(_TOPOLOGY.get("tram_transfer_penalty", 6.5))
STATION_ALIASES: Dict[str, str] = dict(_TOPOLOGY.get("station_aliases", {}))


def normalize_station_name(name: Optional[str]) -> str:
    """标准化站点名称，利用 station_aliases 映射生僻字或简称（如 𧒽岗 -> 虫雷岗）。"""
    if not name:
        return ""
    cleaned = str(name).strip()
    return STATION_ALIASES.get(cleaned, cleaned)


def _build_graph() -> Tuple[Dict[Tuple[str, str], List[Tuple[Tuple[str, str], float]]], Dict[str, List[str]]]:
    """构建带线路状态的有权无向图：(station, line) -> [((next_station, next_line), cost_min), ...]"""
    adj: Dict[Tuple[str, str], List[Tuple[Tuple[str, str], float]]] = defaultdict(list)
    station_lines: Dict[str, List[str]] = defaultdict(list)

    for line_name, stations in METRO_LINES.items():
        step_cost = LINE_STEP_MINUTES.get(line_name, DEFAULT_STEP_MINUTES)
        for idx, st in enumerate(stations):
            if line_name not in station_lines[st]:
                station_lines[st].append(line_name)
            if idx + 1 < len(stations):
                nxt = stations[idx + 1]
                adj[(st, line_name)].append(((nxt, line_name), step_cost))
                adj[(nxt, line_name)].append(((st, line_name), step_cost))

        # 环线首尾相连
        if line_name in RING_LINES and len(stations) >= 3:
            first_st, last_st = stations[0], stations[-1]
            adj[(first_st, line_name)].append(((last_st, line_name), step_cost))
            adj[(last_st, line_name)].append(((first_st, line_name), step_cost))

    # 同站换乘边
    for st, lines in station_lines.items():
        if len(lines) < 2:
            continue
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                l1, l2 = lines[i], lines[j]
                penalty = (
                    TRAM_TRANSFER_PENALTY
                    if ("南海有轨1号线" in (l1, l2))
                    else DEFAULT_TRANSFER_PENALTY
                )
                adj[(st, l1)].append(((st, l2), penalty))
                adj[(st, l2)].append(((st, l1), penalty))

    return adj, station_lines


_GRAPH_ADJ, _STATION_LINES = _build_graph()


def get_all_stations() -> List[str]:
    """返回广佛地铁线网全部去重站点列表（按拓扑顺序去重）。"""
    seen = set()
    result: List[str] = []
    for stations in METRO_LINES.values():
        for st in stations:
            if st not in seen:
                seen.add(st)
                result.append(st)
    return result


def get_all_transfer_stations() -> List[str]:
    """返回线网全部真实换乘站（所属线路数 >= 2），按线路数降序、名称升序排列。"""
    transfers = [
        (st, len(lines))
        for st, lines in _STATION_LINES.items()
        if len(lines) >= 2
    ]
    transfers.sort(key=lambda item: (-item[1], item[0]))
    return [st for st, _ in transfers]


def _dijkstra_segment(start: str, end: str) -> Optional[Tuple[List[Tuple[str, str]], float]]:
    """计算单段 start -> end 的最快路径，返回 [(station, line), ...] 及预估耗时。"""
    if start not in _STATION_LINES or end not in _STATION_LINES:
        return None
    if start == end:
        return [(start, _STATION_LINES[start][0])], 0.0

    pq: List[Tuple[float, str, str]] = []
    dist: Dict[Tuple[str, str], float] = {}
    prev: Dict[Tuple[str, str], Optional[Tuple[str, str]]] = {}

    for line in _STATION_LINES[start]:
        node = (start, line)
        dist[node] = 0.0
        prev[node] = None
        heapq.heappush(pq, (0.0, start, line))

    best_end_node: Optional[Tuple[str, str]] = None
    best_cost = float("inf")

    while pq:
        cost, st, line = heapq.heappop(pq)
        node = (st, line)
        if cost > dist.get(node, float("inf")):
            continue
        if st == end:
            best_end_node = node
            best_cost = cost
            break

        for nxt_node, edge_cost in _GRAPH_ADJ.get(node, []):
            new_cost = cost + edge_cost
            if new_cost < dist.get(nxt_node, float("inf")):
                dist[nxt_node] = new_cost
                prev[nxt_node] = node
                heapq.heappush(pq, (new_cost, nxt_node[0], nxt_node[1]))

    if best_end_node is None:
        return None

    path: List[Tuple[str, str]] = []
    curr: Optional[Tuple[str, str]] = best_end_node
    while curr is not None:
        path.append(curr)
        curr = prev[curr]
    path.reverse()
    return path, best_cost


def find_fastest_route(
    entry_station: str,
    exit_station: str,
    via_transfers: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    推演 entry_station -> exit_station 的最快路线。
    自动对站点名做别名标准化；若提供了 via_transfers，则强制按顺序途经这些站后再拼接最快路径。
    """
    norm_entry = normalize_station_name(entry_station)
    norm_exit = normalize_station_name(exit_station)

    waypoints = [norm_entry]
    if via_transfers:
        for st in via_transfers:
            st_norm = normalize_station_name(st)
            if st_norm and st_norm not in (norm_entry, norm_exit) and st_norm in _STATION_LINES:
                waypoints.append(st_norm)
    waypoints.append(norm_exit)

    full_nodes: List[Tuple[str, str]] = []
    total_minutes = 0.0

    for i in range(len(waypoints) - 1):
        seg = _dijkstra_segment(waypoints[i], waypoints[i + 1])
        if seg is None:
            return {
                "found": False,
                "stations": [norm_entry, norm_exit],
                "intermediate_stations": [],
                "transfers": [],
                "lines": [],
                "est_minutes": None,
            }
        seg_nodes, seg_cost = seg
        total_minutes += seg_cost
        if full_nodes:
            if full_nodes[-1][1] != seg_nodes[0][1]:
                total_minutes += DEFAULT_TRANSFER_PENALTY
            full_nodes.extend(seg_nodes[1:])
        else:
            full_nodes.extend(seg_nodes)

    stations: List[str] = []
    transfers: List[str] = []
    lines: List[str] = []

    for idx, (st, line) in enumerate(full_nodes):
        if not lines or lines[-1] != line:
            lines.append(line)
        if not stations or stations[-1] != st:
            stations.append(st)
        elif idx > 0 and full_nodes[idx - 1][1] != line:
            if st not in transfers and st not in (norm_entry, norm_exit):
                transfers.append(st)

    # 检查分段拼接处可能出现的线路切换
    if len(stations) >= 3:
        for i in range(1, len(full_nodes)):
            prev_st, prev_line = full_nodes[i - 1]
            cur_st, cur_line = full_nodes[i]
            if prev_line != cur_line:
                transfer_st = prev_st
                if transfer_st not in transfers and transfer_st not in (norm_entry, norm_exit):
                    transfers.append(transfer_st)

    intermediate = stations[1:-1] if len(stations) > 2 else []
    return {
        "found": True,
        "stations": stations,
        "intermediate_stations": intermediate,
        "transfers": transfers,
        "lines": lines,
        "est_minutes": round(total_minutes, 1),
    }


def parse_transfer_text(transfer_text: Optional[str]) -> List[str]:
    """将数据库中的换乘站字符串（如 '桂城、西塱'）拆分为标准化站点列表。"""
    if not transfer_text:
        return []
    parts = [p.strip() for p in str(transfer_text).replace(",", "、").replace("，", "、").split("、")]
    return [normalize_station_name(p) for p in parts if p]


def _parse_json_str_list(raw: Any) -> Optional[List[str]]:
    """安全解析 JSON 字符串列表，失败或非合法列表时返回 None。"""
    if not raw:
        return None
    if isinstance(raw, list):
        cleaned = [str(item).strip() for item in raw if str(item).strip()]
        return cleaned if cleaned else None
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        if isinstance(parsed, list):
            cleaned = [str(item).strip() for item in parsed if str(item).strip()]
            return cleaned if cleaned else None
    return None


def compute_station_pass_stats(trips: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    基于全部已完成行程统计全网各站点经过次数：
    - 优先直接解析行程中已入库的 passed_stations / route_lines / transfer_stations；
    - 仅当旧记录缺少合法 passed_stations 时，才实时调用 find_fastest_route() 兜底推演。
    """
    stats_map: Dict[str, Dict[str, Any]] = {}
    route_details: List[Dict[str, Any]] = []

    def ensure_station(st: str) -> Dict[str, Any]:
        if st not in stats_map:
            stats_map[st] = {
                "station": st,
                "entry_count": 0,
                "exit_count": 0,
                "pass_through_count": 0,
                "transfer_count": 0,
                "total_visits": 0,
            }
        return stats_map[st]

    for trip in trips:
        raw_entry = trip.get("entry_station")
        raw_exit = trip.get("exit_station")
        if not raw_entry or not raw_exit:
            continue

        stored_passed = _parse_json_str_list(trip.get("passed_stations"))
        stored_lines = _parse_json_str_list(trip.get("route_lines")) or []
        stored_transfers = parse_transfer_text(trip.get("transfer_stations"))

        if stored_passed and len(stored_passed) >= 2:
            stations = [normalize_station_name(s) for s in stored_passed]
            entry_st = stations[0]
            exit_st = stations[-1]
            intermediate = stations[1:-1]
            transfers = [t for t in stored_transfers if t not in (entry_st, exit_st)]
            lines = stored_lines
            found = True
            stop_count = len(stations) - 1
            est_minutes = round(stop_count * DEFAULT_STEP_MINUTES + len(transfers) * DEFAULT_TRANSFER_PENALTY, 1)
        else:
            entry_st = normalize_station_name(raw_entry)
            exit_st = normalize_station_name(raw_exit)
            route = find_fastest_route(entry_st, exit_st, via_transfers=stored_transfers)
            stations = route["stations"]
            intermediate = route["intermediate_stations"]
            transfers = route["transfers"]
            lines = route["lines"]
            found = route["found"]
            stop_count = max(0, len(stations) - 1)
            est_minutes = route["est_minutes"]

        ensure_station(entry_st)["entry_count"] += 1
        ensure_station(entry_st)["total_visits"] += 1
        ensure_station(exit_st)["exit_count"] += 1
        ensure_station(exit_st)["total_visits"] += 1

        for mid_st in intermediate:
            ensure_station(mid_st)["pass_through_count"] += 1
            ensure_station(mid_st)["total_visits"] += 1

        for tr_st in transfers:
            ensure_station(tr_st)["transfer_count"] += 1

        route_details.append(
            {
                "id": trip.get("id"),
                "entry_time": trip.get("entry_time"),
                "entry_station": entry_st,
                "exit_station": exit_st,
                "amount": trip.get("amount"),
                "found": found,
                "lines": lines,
                "transfers": transfers,
                "intermediate_stations": intermediate,
                "stop_count": stop_count,
                "est_minutes": est_minutes,
            }
        )

    station_stats = sorted(
        stats_map.values(),
        key=lambda x: (-x["total_visits"], -(x["entry_count"] + x["exit_count"]), x["station"]),
    )
    return station_stats, route_details
