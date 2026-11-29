"""
广佛地铁精确票价与月度阶梯优惠引擎。

官方月度累计优惠规则（自然月内按累计实际消费金额计算）：
- 累计实付 0 ~ 80 元部分：原价（1.0 折率）
- 累计实付 80 ~ 200 元部分：8 折（0.8 折率）
- 累计实付超出 200 元部分：5 折（0.5 折率）
跨门槛单次行程按分段计费（例如累计 78 元坐 8 元车：2 元按原价 + 6 元按 8 折 = 6.80 元）。
"""

from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

TIER1_THRESHOLD = 80.0   # 满 80 元享 8 折
TIER2_THRESHOLD = 200.0  # 满 200 元享 5 折
TIER1_RATE = 0.8
TIER2_RATE = 0.5
FARE_TOLERANCE = 0.05


def route_key(entry_station: str, exit_station: str) -> FrozenSet[str]:
    """地铁标准票价双向对称（A->B 与 B->A 原价一致）。"""
    return frozenset((entry_station, exit_station))


def calc_discounted_fare(original_price: float, cum_actual_before: float) -> float:
    """给定单程整数原价与本月此前累计实付金额，计算本次精确应扣金额。"""
    remaining_orig = float(original_price)
    cum = max(0.0, float(cum_actual_before))
    actual_paid = 0.0

    # 1. 0 ~ 80 元原价段
    if cum < TIER1_THRESHOLD and remaining_orig > 0:
        room_1 = TIER1_THRESHOLD - cum
        use_orig = min(remaining_orig, room_1)
        actual_paid += use_orig * 1.0
        cum += use_orig * 1.0
        remaining_orig -= use_orig

    # 2. 80 ~ 200 元 8 折段（实际支出最多再累加 200 - cum）
    if cum < TIER2_THRESHOLD and remaining_orig > 0:
        room_actual_2 = TIER2_THRESHOLD - cum
        max_orig_2 = room_actual_2 / TIER1_RATE
        use_orig = min(remaining_orig, max_orig_2)
        paid_2 = use_orig * TIER1_RATE
        actual_paid += paid_2
        cum += paid_2
        remaining_orig -= use_orig

    # 3. 200 元以上 5 折段
    if remaining_orig > 0:
        actual_paid += remaining_orig * TIER2_RATE

    return round(actual_paid, 2)


def infer_integer_original_price(actual_amount: float, cum_actual_before: float) -> Optional[int]:
    """
    反推单程整数原价（广佛地铁标准单程票价均为 2~30 元整数）。
    因为 calc_discounted_fare 关于原价严格单调递增，若存在匹配整数则唯一。
    """
    if actual_amount is None or actual_amount <= 0:
        return None

    for candidate in range(2, 35):
        expected = calc_discounted_fare(candidate, cum_actual_before)
        if abs(expected - actual_amount) <= 0.02:
            return candidate
    return None


def describe_discount_tier(original_price: float, cum_actual_before: float) -> str:
    """返回当前行程所处的优惠档位说明。"""
    expected = calc_discounted_fare(original_price, cum_actual_before)
    if cum_actual_before >= TIER2_THRESHOLD:
        return "5折档"
    if cum_actual_before >= TIER1_THRESHOLD:
        if cum_actual_before + expected > TIER2_THRESHOLD:
            return "跨200元(8折→5折)"
        return "8折档"
    if cum_actual_before + expected > TIER1_THRESHOLD:
        return "跨80元(原价→8折)"
    return "原价档"


def analyze_trips_fares(trips: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    按时间正序分析所有已完成行程，结合月度累计消费规则：
    1. 推导出每条对称路线 (A <-> B) 的共识标准票价；
    2. 逐笔计算精确的 original_price、discount、expected_amount；
    3. 识别出不符合广佛阶梯优惠规则的异常输入（如误填低价），不误标为“省钱”。
    """
    sorted_trips = sorted(
        [t for t in trips if t.get("status", 1) == 1 and t.get("amount") is not None],
        key=lambda t: (t.get("entry_time") or "", t.get("id") or 0),
    )

    # 第一遍：收集各路线的原价候选（原价档直接命中权重更高，折扣档反推次之）
    full_price_votes: Dict[FrozenSet[str], Counter] = defaultdict(Counter)
    inferred_votes: Dict[FrozenSet[str], Counter] = defaultdict(Counter)
    monthly_cum: Dict[str, float] = defaultdict(float)

    for trip in sorted_trips:
        month = (trip.get("entry_time") or "")[:7]
        amt = round(float(trip["amount"]), 2)
        cum_before = monthly_cum[month]
        rkey = route_key(trip["entry_station"], trip["exit_station"])

        inferred_p = infer_integer_original_price(amt, cum_before)
        if inferred_p is not None:
            if cum_before + amt <= TIER1_THRESHOLD + 0.01 and abs(amt - inferred_p) <= 0.01:
                full_price_votes[rkey][inferred_p] += 1
            else:
                inferred_votes[rkey][inferred_p] += 1

        monthly_cum[month] = round(cum_before + amt, 2)

    # 确定每条路线的共识标准票价（优先采用原价档票数最多的整数，其次采用折扣反推票数最多的整数）
    route_standard_fare: Dict[FrozenSet[str], float] = {}
    all_keys = set(full_price_votes.keys()) | set(inferred_votes.keys())
    for rkey in all_keys:
        if full_price_votes[rkey]:
            std_p = full_price_votes[rkey].most_common(1)[0][0]
        else:
            std_p = inferred_votes[rkey].most_common(1)[0][0]
        route_standard_fare[rkey] = float(std_p)

    # 第二遍：逐笔核对实际扣费 vs 规则预期扣费，精确计算 discount 并揪出异常输入
    monthly_cum_pass2: Dict[str, float] = defaultdict(float)
    per_trip_results: Dict[int, Dict[str, Any]] = {}
    anomalies: List[Dict[str, Any]] = []

    for trip in sorted_trips:
        trip_id = trip["id"]
        month = (trip.get("entry_time") or "")[:7]
        amt = round(float(trip["amount"]), 2)
        cum_before = monthly_cum_pass2[month]
        rkey = route_key(trip["entry_station"], trip["exit_station"])

        std_fare = route_standard_fare.get(rkey)
        expected_amt: Optional[float] = None
        original_price: Optional[float] = None
        discount: Optional[float] = None
        is_anomaly = False
        note = ""

        if std_fare is not None:
            expected_amt = calc_discounted_fare(std_fare, cum_before)
            if abs(amt - expected_amt) <= FARE_TOLERANCE:
                # 完全符合广佛阶梯优惠规则
                original_price = std_fare
                discount = round(max(0.0, std_fare - amt), 2)
                note = describe_discount_tier(std_fare, cum_before)
            elif abs(amt - std_fare) <= FARE_TOLERANCE:
                # 实付等于原价（可能换了未绑优惠的卡/码）
                original_price = std_fare
                discount = 0.0
                note = "原价实付"
            else:
                # 实付与标准原价及月度折后价均不符 -> 判定为录入异常，绝不误标“省钱”
                original_price = std_fare
                discount = None
                is_anomaly = True
                note = f"预期¥{expected_amt:.2f}（原价¥{std_fare:.0f}），实录¥{amt:.2f}"
        else:
            inferred_p = infer_integer_original_price(amt, cum_before)
            if inferred_p is not None:
                original_price = float(inferred_p)
                discount = round(max(0.0, original_price - amt), 2)
                expected_amt = amt
                note = describe_discount_tier(original_price, cum_before)

        result = {
            "id": trip_id,
            "entry_time": trip.get("entry_time"),
            "entry_station": trip.get("entry_station"),
            "exit_station": trip.get("exit_station"),
            "amount": amt,
            "original_price": original_price,
            "discount": discount,
            "expected_amount": expected_amt,
            "cum_before": round(cum_before, 2),
            "is_anomaly": is_anomaly,
            "note": note,
        }
        per_trip_results[trip_id] = result
        if is_anomaly:
            anomalies.append(result)

        # 异常金额不计入月度累计（避免脏数据污染后续正常行程的门槛判断）
        if not is_anomaly:
            monthly_cum_pass2[month] = round(cum_before + amt, 2)

    return {
        "route_standard_fare": route_standard_fare,
        "monthly_cum": dict(monthly_cum_pass2),
        "per_trip": per_trip_results,
        "anomalies": anomalies,
    }


def predict_exit_fare(
    entry_station: str,
    exit_station: str,
    trips: List[Dict[str, Any]],
    target_month: Optional[str] = None,
) -> Dict[str, Any]:
    """
    为正在出站的行程预测本次精确扣费金额、原价、预计省下金额及当前优惠档位。
    """
    month = target_month or datetime.now().strftime("%Y-%m")
    analysis = analyze_trips_fares(trips)
    cum_this_month = round(analysis["monthly_cum"].get(month, 0.0), 2)
    rkey = route_key(entry_station, exit_station)
    std_fare = analysis["route_standard_fare"].get(rkey)

    if std_fare is None:
        return {
            "known": False,
            "month": month,
            "cum_this_month": cum_this_month,
            "original_price": None,
            "predicted_amount": None,
            "predicted_discount": None,
            "tier_label": "未知路线原价",
        }

    predicted_amt = calc_discounted_fare(std_fare, cum_this_month)
    predicted_discount = round(max(0.0, std_fare - predicted_amt), 2)
    tier_label = describe_discount_tier(std_fare, cum_this_month)

    return {
        "known": True,
        "month": month,
        "cum_this_month": cum_this_month,
        "original_price": std_fare,
        "predicted_amount": predicted_amt,
        "predicted_discount": predicted_discount,
        "tier_label": tier_label,
    }
