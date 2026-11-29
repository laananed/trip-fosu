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
    get_known_stations,
    get_recent_trips,
    get_route_history_amounts,
    init_db,
)
from import_history import parse_pdf_file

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

    station_options = get_known_stations(TEST_STATIONS)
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

    # 2. 选择出站站点（默认避开进站站点）
    station_options = get_known_stations(TEST_STATIONS)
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

    # 3. 途经换乘站放在快捷结算上方，确保单手自上而下选完后可直接一键出站
    selected_transfers = st.multiselect(
        "途经换乘站（选填）",
        options=TRANSFER_OPTIONS,
        placeholder="未换乘可留空，支持多选",
    )

    # 4. 实时查询该路线的历史不同扣费金额，展示横排快捷按钮
    history_amounts = get_route_history_amounts(entry_station, exit_station)

    if history_amounts:
        st.markdown(
            '<div class="quick-pay-label">⚡ 历史常用金额（点击直接出站结算）</div>',
            unsafe_allow_html=True,
        )
        # 每行最多排 3 个按钮，保证手机竖屏下按钮宽度舒适、不挤压换行
        max_cols_per_row = 3
        for row_start in range(0, len(history_amounts), max_cols_per_row):
            chunk = history_amounts[row_start : row_start + max_cols_per_row]
            cols = st.columns(len(chunk))
            for col, amt in zip(cols, chunk):
                with col:
                    if st.button(
                        format_amount_label(amt),
                        key=f"quick_amt_{exit_station}_{amt:.2f}",
                        type="primary",
                        use_container_width=True,
                    ):
                        submit_exit_trip(
                            trip_id=trip_id,
                            entry_station=entry_station,
                            exit_station=exit_station,
                            amount=amt,
                            selected_transfers=selected_transfers,
                        )
    else:
        st.caption(f"💡 暂无「{entry_station} ➡️ {exit_station}」的历史扣费记录，请在下方手动输入。")

    # 5. 手动输入兜底区
    st.divider()
    default_manual_amt = history_amounts[-1] if history_amounts else 4.0
    manual_amount = st.number_input(
        "手动输入扣费金额（元）",
        min_value=0.0,
        max_value=100.0,
        value=float(default_manual_amt),
        step=0.5,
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
    """页面 2：基础统计数据（总消费、总乘车次数、首尾站进出次数）。"""
    st.title("📊 统计数据")
    st.caption("当前仅统计已完成行程与首尾站点，中间途经站将在后续算法阶段补充")

    stats = get_basic_stats()
    total_trips = stats["total_trips"]
    total_amount = stats["total_amount"]
    total_discount = stats["total_discount"]
    endpoint_stats = stats["endpoint_stats"]

    col1, col2, col3 = st.columns(3)
    col1.metric("💰 累计消费", f"¥{total_amount:.2f}")
    col2.metric("🚇 乘车次数", f"{total_trips} 次")
    col3.metric("🎉 累计省下", f"¥{total_discount:.2f}")

    st.divider()
    st.subheader("📍 首尾站进出统计")

    if not endpoint_stats:
        st.info("暂无已完成的乘车记录，请先在「进入打卡」或「导入 PDF」中添加数据。")
        return

    table_rows = [
        {
            "站点": item["station"],
            "进站次数": item["entry_count"],
            "出站次数": item["exit_count"],
            "首尾合计": item["total_count"],
        }
        for item in endpoint_stats
    ]
    st.dataframe(table_rows, use_container_width=True, hide_index=True)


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
