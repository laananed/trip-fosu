from datetime import datetime
import io
from typing import Optional
import streamlit as st

from db import (
    DB_NAME,
    bulk_insert_completed_trips,
    create_or_update_trip,
    get_basic_stats,
    get_current_trip,
    get_fare_prediction,
    get_known_stations,
    get_recent_trips,
    get_route_history_amounts,
    init_db,
)
from import_history import parse_pdf_file
from metro_graph import (
    find_fastest_route,
    get_all_stations,
    get_all_transfer_stations,
)

# 测试用广佛地铁站点（后续可替换为完整站点库）
TEST_STATIONS = [
    "佛山大学",
    "佛山西站",
    "祖庙",
    "金融高新区",
    "公园前",
]

# 常见换乘站选项（选填）
TRANSFER_OPTIONS = [
    "桂城",
    "西塱",
    "沙园",
    "公园前",
    "祖庙",
    "湾华",
]


def inject_mobile_css() -> None:
    """注入适合手机竖屏单手操作的轻量化样式。"""
    st.markdown(
        """
        <style>
            /* 收紧手机端顶部留白，并限制最大宽度适配竖屏居中 */
            .block-container {
                max-width: 640px;
                padding-top: 1.2rem;
                padding-bottom: 2.5rem;
                padding-left: 1rem;
                padding-right: 1rem;
            }
            /* 放大操作按钮，方便拇指点击 */
            div.stButton > button {
                min-height: 3.1rem;
                font-size: 1.04rem;
                font-weight: 600;
                border-radius: 12px;
            }
            /* 进行中行程的高亮卡片 */
            .active-trip-card {
                background: linear-gradient(135deg, #0f766e 0%, #0d9488 100%);
                color: #ffffff;
                padding: 1.15rem 1.2rem;
                border-radius: 16px;
                margin-bottom: 1rem;
                box-shadow: 0 6px 18px rgba(13, 148, 136, 0.22);
            }
            .active-trip-title {
                font-size: 1.22rem;
                font-weight: 700;
                margin-bottom: 0.45rem;
                line-height: 1.4;
            }
            .active-trip-meta {
                font-size: 0.92rem;
                opacity: 0.92;
                line-height: 1.5;
            }
            /* 快捷金额提示标签 */
            .quick-pay-label {
                font-size: 0.9rem;
                font-weight: 600;
                color: #0f766e;
                margin-top: 0.6rem;
                margin-bottom: 0.35rem;
            }
            /* 最近记录小卡片 */
            .history-card {
                background-color: #f8fafc;
                border: 1px solid #e2e8f0;
                border-radius: 12px;
                padding: 0.75rem 0.95rem;
                margin-bottom: 0.55rem;
                font-size: 0.92rem;
            }
            .discount-badge {
                display: inline-block;
                background-color: #dcfce7;
                color: #15803d;
                font-size: 0.75rem;
                font-weight: 600;
                padding: 0.08rem 0.42rem;
                border-radius: 999px;
                margin-left: 0.35rem;
            }
            .anomaly-badge {
                display: inline-block;
                background-color: #fef3c7;
                color: #b45309;
                font-size: 0.75rem;
                font-weight: 600;
                padding: 0.08rem 0.42rem;
                border-radius: 999px;
                margin-left: 0.35rem;
            }
            .route-preview-box {
                background-color: #f0fdfa;
                border: 1px solid #99f6e4;
                border-radius: 12px;
                padding: 0.7rem 0.9rem;
                margin: 0.5rem 0 0.75rem 0;
                font-size: 0.86rem;
                color: #115e59;
                line-height: 1.5;
            }
            #MainMenu { visibility: hidden; }
            footer { visibility: hidden; }
        </style>
        """,
        unsafe_allow_html=True,
    )


def format_elapsed_time(entry_time_str: str) -> str:
    """计算当前时间与进站时间的耗时，并格式化为易读中文。"""
    try:
        entry_dt = datetime.strptime(entry_time_str, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return "未知"

    delta = datetime.now() - entry_dt
    total_seconds = max(0, int(delta.total_seconds()))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)

    if hours > 0:
        return f"{hours} 小时 {minutes} 分钟 {seconds} 秒"
    if minutes > 0:
        return f"{minutes} 分钟 {seconds} 秒"
    return f"{seconds} 秒"


def format_amount_label(amount: float) -> str:
    """格式化快捷按钮金额显示，如 4.0 -> '4.0元'，4.75 -> '4.75元'。"""
    if round(amount * 100) % 10 == 0:
        return f"💰 {amount:.1f}元"
    return f"💰 {amount:.2f}元"


def submit_exit_trip(
    trip_id: int,
    entry_station: str,
    exit_station: str,
    amount: float,
    selected_transfers: list,
) -> None:
    """统一的出站结算提交逻辑：写入数据库并刷新页面。"""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    transfer_str: Optional[str] = "、".join(selected_transfers) if selected_transfers else None

    create_or_update_trip(
        trip_id=trip_id,
        entry_station=entry_station,
        exit_station=exit_station,
        exit_time=now_str,
        amount=round(float(amount), 2),
        transfer_stations=transfer_str,
        status=1,
    )
    st.rerun()


def render_entry_view() -> None:
    """情景 1：没有进行中的行程 -> 进站打卡界面。"""
    st.title("🚇 地铁出行记录")
    env_tag = "🧪 测试库" if "test" in DB_NAME.lower() else "📦 正式库"
    st.caption(f"广佛地铁个人出行打卡 · 进站模式 ｜ {env_tag}：`{DB_NAME}`")

    station_options = get_known_stations(get_all_stations())
    entry_station = st.selectbox(
        "进站站点",
        options=station_options,
        index=0,
    )

    st.write("")
    if st.button("✅ 进站打卡", type="primary", use_container_width=True):
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        create_or_update_trip(
            entry_station=entry_station,
            entry_time=now_str,
            status=0,
        )
        st.rerun()

    # 底部展示最近完成的行程（含自动推导的优惠标记）
    recent_trips = get_recent_trips(limit=5)
    if recent_trips:
        st.divider()
        st.subheader("最近出行记录")
        for trip in recent_trips:
            amount_text = f"¥{trip['amount']:.2f}" if trip["amount"] is not None else "--"
            discount_html = ""
            if trip.get("discount") is not None and trip["discount"] > 0:
                discount_html = f'<span class="discount-badge">省¥{trip["discount"]:.2f}</span>'
            elif trip.get("discount") is None and trip.get("original_price") is not None:
                discount_html = '<span class="anomaly-badge">⚠️ 金额待核对</span>'
            transfer_text = f" · 换乘：{trip['transfer_stations']}" if trip["transfer_stations"] else ""

            card_html = (
                '<div class="history-card">'
                f"<div><strong>{trip['entry_station']} ➡️ {trip['exit_station']}</strong>"
                f"{discount_html}"
                f'<span style="float:right; color:#0f766e; font-weight:700;">{amount_text}</span></div>'
                f'<div style="color:#64748b; font-size:0.82rem; margin-top:0.25rem;">'
                f"{trip['entry_time']} ~ {trip['exit_time'][11:] if trip['exit_time'] else ''}{transfer_text}"
                "</div></div>"
            )
            st.markdown(card_html, unsafe_allow_html=True)


def render_exit_view(current_trip: dict) -> None:
    """情景 2：有进行中的行程 -> 出站结算界面（支持历史金额一键结算 + 手动兜底）。"""
    trip_id = current_trip["id"]
    entry_station = current_trip["entry_station"]
    entry_time = current_trip["entry_time"]
    elapsed_text = format_elapsed_time(entry_time)

    # 1. 醒目展示当前行程与已耗时
    active_card_html = (
        '<div class="active-trip-card">'
        f'<div class="active-trip-title">当前行程：{entry_station} ➡️ 行程中...</div>'
        f'<div class="active-trip-meta">进站时间：{entry_time}<br/>当前已耗时：<strong>{elapsed_text}</strong></div>'
        '</div>'
    )
    st.markdown(active_card_html, unsafe_allow_html=True)

    if st.button("🔄 刷新已耗时", use_container_width=True):
        st.rerun()

    # 2. 选择出站站点（历史高频置顶 + 全网站点，默认避开进站站点）
    station_options = get_known_stations(get_all_stations())
    default_exit_idx = 0
    for idx, station in enumerate(station_options):
        if station != entry_station:
            default_exit_idx = idx
            break

    exit_station = st.selectbox(
        "出站站点",
        options=station_options,
        index=default_exit_idx,
    )

    # 3. 根据当前起终点自动推算默认换乘站并预填（按 trip_id + exit_station 绑定 key 确保切换站点时同步刷新）
    transfer_options = get_all_transfer_stations()
    default_route = find_fastest_route(entry_station, exit_station)
    default_transfers = [t for t in default_route["transfers"] if t in transfer_options]

    selected_transfers = st.multiselect(
        "途经换乘站（已按最快路线自动预填，可手动增删）",
        options=transfer_options,
        default=default_transfers,
        key=f"transfers_{trip_id}_{exit_station}",
        placeholder="直达无需换乘，也可手动添加换乘站",
    )

    # 3.5 最快路线推演预览（实时响应用户最终选择的换乘站）
    route_info = find_fastest_route(entry_station, exit_station, via_transfers=selected_transfers)
    if route_info["found"]:
        stop_cnt = max(0, len(route_info["stations"]) - 1)
        transfer_desc = " → ".join(route_info["transfers"]) if route_info["transfers"] else "直达（无需换乘）"
        mid_stations = route_info["intermediate_stations"]
        mid_cnt = len(mid_stations)
        mid_preview = " → ".join(mid_stations) if mid_stations else "无"
        route_html = (
            '<div class="route-preview-box">'
            f"<strong>🚇 预测最快路线：</strong>{' → '.join(route_info['lines'])}<br/>"
            f"共 <strong>{stop_cnt}</strong> 站（含 <strong>{mid_cnt}</strong> 个中间站）｜"
            f"换乘：<strong>{transfer_desc}</strong>｜预估约 <strong>{route_info['est_minutes']:.0f}</strong> 分钟<br/>"
            f'<span style="font-size:0.8rem; opacity:0.88;">途经中间站：{mid_preview}</span>'
            "</div>"
        )
        st.markdown(route_html, unsafe_allow_html=True)

    # 4. 智能费用预测（结合广佛月度阶梯优惠：满80打8折，满200打5折）
    fare_pred = get_fare_prediction(entry_station, exit_station)
    if fare_pred["known"]:
        pred_amt = fare_pred["predicted_amount"]
        orig_amt = fare_pred["original_price"]
        pred_disc = fare_pred["predicted_discount"]
        tier_label = fare_pred["tier_label"]
        cum_m = fare_pred["cum_this_month"]

        st.markdown(
            f'<div class="quick-pay-label">🎯 智能费用预测（本月已消费 ¥{cum_m:.2f} · {tier_label}）</div>',
            unsafe_allow_html=True,
        )
        disc_hint = f"，省¥{pred_disc:.2f}" if pred_disc > 0 else ""
        if st.button(
            f"⚡ 预测扣费 ¥{pred_amt:.2f}（原价¥{orig_amt:.0f}{disc_hint}）· 一键出站",
            key=f"pred_amt_{exit_station}_{pred_amt:.2f}",
            type="primary",
            use_container_width=True,
        ):
            submit_exit_trip(
                trip_id=trip_id,
                entry_station=entry_station,
                exit_station=exit_station,
                amount=pred_amt,
                selected_transfers=selected_transfers,
            )

    # 4.5 实时查询该路线的历史不同扣费金额，展示横排快捷按钮
    history_amounts = get_route_history_amounts(entry_station, exit_station)

    if history_amounts:
        st.markdown(
            '<div class="quick-pay-label">⚡ 历史实付金额（点击直接出站结算）</div>',
            unsafe_allow_html=True,
        )
        max_cols_per_row = 3
        for row_start in range(0, len(history_amounts), max_cols_per_row):
            chunk = history_amounts[row_start : row_start + max_cols_per_row]
            cols = st.columns(len(chunk))
            for col, amt in zip(cols, chunk):
                with col:
                    if st.button(
                        format_amount_label(amt),
                        key=f"quick_amt_{exit_station}_{amt:.2f}",
                        use_container_width=True,
                    ):
                        submit_exit_trip(
                            trip_id=trip_id,
                            entry_station=entry_station,
                            exit_station=exit_station,
                            amount=amt,
                            selected_transfers=selected_transfers,
                        )
    elif not fare_pred["known"]:
        st.caption(f"💡 暂无「{entry_station} ➡️ {exit_station}」的历史扣费记录，请在下方手动输入。")

    # 5. 手动输入兜底区
    st.divider()
    if fare_pred["known"]:
        default_manual_amt = fare_pred["predicted_amount"]
    elif history_amounts:
        default_manual_amt = history_amounts[-1]
    else:
        default_manual_amt = 4.0
    manual_amount = st.number_input(
        "手动输入扣费金额（元）",
        min_value=0.0,
        max_value=100.0,
        value=float(default_manual_amt),
        step=0.1,
        format="%.2f",
    )

    if st.button("🏁 确认出站", use_container_width=True):
        submit_exit_trip(
            trip_id=trip_id,
            entry_station=entry_station,
            exit_station=exit_station,
            amount=manual_amount,
            selected_transfers=selected_transfers,
        )


def render_checkin_page() -> None:
    """页面 1：进入打卡（根据数据库状态机自动切换进站/出站界面）。"""
    current_trip = get_current_trip()
    if current_trip is None:
        render_entry_view()
    else:
        render_exit_view(current_trip)


def render_stats_view() -> None:
    """页面 2：全网统计数据（广佛月度阶梯优惠核验 + 最快路线中间站推演）。"""
    st.title("📊 统计数据")
    st.caption("已启用：广佛月度阶梯优惠精确核算（满80打8折/满200打5折）+ 最快路线中间站推演")

    stats = get_basic_stats()
    total_trips = stats["total_trips"]
    total_amount = stats["total_amount"]
    total_discount = stats["total_discount"]
    station_stats = stats["station_stats"]
    route_details = stats["route_details"]
    anomalies = stats["anomalies"]

    col1, col2, col3 = st.columns(3)
    col1.metric("💰 累计消费", f"¥{total_amount:.2f}")
    col2.metric("🚇 乘车次数", f"{total_trips} 次")
    col3.metric("🎉 累计省下", f"¥{total_discount:.2f}")

    if anomalies:
        with st.expander(f"⚠️ 发现 {len(anomalies)} 条异常金额记录（已排除出优惠统计，点击查看）", expanded=False):
            for item in anomalies:
                st.warning(
                    f"**{item['entry_time']}** ｜ {item['entry_station']} ➡️ {item['exit_station']} ：{item['note']}"
                )

    st.divider()
    st.subheader("📍 全网站点经过统计（含推演中间站）")

    if not station_stats:
        st.info("暂无已完成的乘车记录，请先在「进入打卡」或「导入 PDF」中添加数据。")
        return

    table_rows = [
        {
            "站点": item["station"],
            "总经过次数": item["total_visits"],
            "进站": item["entry_count"],
            "出站": item["exit_count"],
            "途经(预测)": item["pass_through_count"],
            "换乘(预测)": item["transfer_count"],
        }
        for item in station_stats
    ]
    st.dataframe(table_rows, use_container_width=True, hide_index=True)

    with st.expander("🗺️ 查看最近 20 笔行程的最快路线与中间站推演明细", expanded=False):
        detail_rows = [
            {
                "进站时间": d["entry_time"],
                "起点": d["entry_station"],
                "终点": d["exit_station"],
                "预测换乘站": "、".join(d["transfers"]) if d["transfers"] else "直达",
                "中间站数": len(d["intermediate_stations"]),
                "途经中间站": " → ".join(d["intermediate_stations"]) if d["intermediate_stations"] else "无",
                "预估(分)": d["est_minutes"],
            }
            for d in route_details[:20]
        ]
        st.dataframe(detail_rows, use_container_width=True, hide_index=True)


def render_import_view() -> None:
    """页面 3：上传并分析地铁 PDF 行程单，一键导入 SQLite。"""
    st.title("📄 导入 PDF 行程单")
    st.caption("上传广佛/佛山地铁官方 PDF 行程单，自动解析预览并去重入库")

    uploaded_file = st.file_uploader(
        "选择 PDF 行程单文件",
        type=["pdf"],
        help="支持有边框表格或无边框文本行的地铁行程单 PDF",
    )

    if uploaded_file is None:
        st.info("请先选择一个 PDF 文件，系统会自动解析其中的进出站时间、站点和扣费金额。")
        return

    try:
        pdf_bytes = uploaded_file.getvalue()
        parsed = parse_pdf_file(io.BytesIO(pdf_bytes))
    except Exception as exc:
        st.error(f"PDF 解析失败：{exc}")
        return

    records = parsed["records"]

    col1, col2, col3 = st.columns(3)
    col1.metric("📑 PDF 页数", f"{parsed['pages']} 页")
    col2.metric("🧾 解析行程", f"{len(records)} 条")
    col3.metric("💰 行程总额", f"¥{parsed['total_amount']:.2f}")

    with st.expander("查看逐页解析详情", expanded=False):
        for page_info in parsed["page_summaries"]:
            st.write(
                f"第 {page_info['page']} 页（{page_info['mode']}）："
                f"提取 **{page_info['count']}** 条，跳过 {page_info['skipped']} 行非行程内容"
            )

    if not records:
        st.warning("未能从该 PDF 中识别出有效行程记录，请检查 PDF 格式或调整解析规则。")
        return

    preview_rows = [
        {
            "进站时间": r[0],
            "进站站点": r[1],
            "出站时间": r[2],
            "出站站点": r[3],
            "扣费金额(元)": round(r[4], 2),
        }
        for r in records
    ]
    st.subheader("解析结果预览")
    st.dataframe(preview_rows, use_container_width=True, hide_index=True)

    st.write("")
    if st.button("✅ 确认导入数据库", type="primary", use_container_width=True):
        result = bulk_insert_completed_trips(records)
        st.success(
            f"导入完成！新增 **{result['inserted']}** 条，"
            f"重复忽略 **{result['duplicates']}** 条，"
            f"已自动回填 **{result['updated_discounts']}** 条行程的原价与优惠。"
        )


def main() -> None:
    st.set_page_config(
        page_title="地铁出行记录",
        page_icon="🚇",
        layout="centered",
        initial_sidebar_state="auto",
    )
    inject_mobile_css()
    init_db()

    st.sidebar.title("🚇 广佛地铁记录仪")
    page = st.sidebar.radio(
        "功能导航",
        options=["🚇 进入打卡", "📊 统计数据", "📄 导入 PDF"],
        index=0,
    )

    if page == "🚇 进入打卡":
        render_checkin_page()
    elif page == "📊 统计数据":
        render_stats_view()
    else:
        render_import_view()


if __name__ == "__main__":
    main()
