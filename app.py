import base64
from datetime import datetime
import html
import io
from pathlib import Path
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

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
FMETRO_HOOK_PATH = ASSETS_DIR / "fmetro_hook.png"
FMETRO_ICON_PATH = ASSETS_DIR / "fmetro_icon.png"


@st.cache_data(show_spinner=False)
def load_fmetro_hook_uri() -> str:
    """加载去文字后的佛山地铁白色钩子 Logo（透明背景 PNG）并转为 Data URI。"""
    if not FMETRO_HOOK_PATH.exists():
        return ""
    encoded = base64.b64encode(FMETRO_HOOK_PATH.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def render_fmetro_logo_badge(size_class: str = "hero") -> str:
    """生成佛山地铁白钩红底质感圆角图标 HTML。"""
    hook_uri = load_fmetro_hook_uri()
    if not hook_uri:
        return '<div class="fmetro-badge fmetro-badge-fallback">🚇</div>'
    return (
        f'<div class="fmetro-badge fmetro-badge-{size_class}">'
        f'<img src="{hook_uri}" alt="佛山地铁" class="fmetro-hook-img" />'
        "</div>"
    )


def render_page_hero(title: str, subtitle: str, badge_text: str, show_logo: bool = True) -> None:
    """渲染浅色通透毛玻璃风格的页面顶部 Hero 卡片。"""
    logo_html = render_fmetro_logo_badge("hero") if show_logo else ""
    hero_html = (
        '<div class="glass-hero">'
        '<div class="glass-hero-inner">'
        f"{logo_html}"
        '<div class="glass-hero-text">'
        f'<div class="glass-kicker"><span class="kicker-dot"></span><span>{html.escape(badge_text)}</span></div>'
        f'<h1 class="glass-title">{html.escape(title)}</h1>'
        f'<p class="glass-subtitle">{html.escape(subtitle)}</p>'
        "</div>"
        "</div>"
        "</div>"
    )
    st.markdown(hero_html, unsafe_allow_html=True)


def render_section_header(title: str, tag: str = "") -> None:
    """渲染清爽毛玻璃分节标题。"""
    tag_html = f'<span class="section-tag">{html.escape(tag)}</span>' if tag else ""
    st.markdown(
        '<div class="glass-section-head">'
        '<span class="section-bar"></span>'
        f'<span class="section-title">{html.escape(title)}</span>'
        f"{tag_html}"
        '<span class="section-line"></span>'
        "</div>",
        unsafe_allow_html=True,
    )


def inject_mobile_css() -> None:
    """注入浅色通透毛玻璃（Glassmorphism）移动端优先样式，结合佛山地铁白钩标识与清透柔和渐变。"""
    st.markdown(
        """
        <style>
            :root {
                --bg-base: #EEF3FA;
                --glass-bg: rgba(255, 255, 255, 0.64);
                --glass-bg-strong: rgba(255, 255, 255, 0.78);
                --glass-border: rgba(255, 255, 255, 0.88);
                --glass-shadow: 0 10px 30px rgba(31, 45, 92, 0.08);
                --glass-shadow-sm: 0 4px 16px rgba(31, 45, 92, 0.06);
                --fmetro-red: #DF2028;
                --brand-blue: #466DF5;
                --brand-blue-soft: #6D90FF;
                --text-main: #1D2433;
                --text-sub: #5A647B;
                --text-muted: #848FA6;
            }

            /* 清爽浅色弥散光底图：让上方毛玻璃卡片呈现真实通透的磨砂层次 */
            .stApp {
                background-color: var(--bg-base);
                background-image:
                    radial-gradient(circle at 12% 10%, rgba(147, 197, 253, 0.42) 0%, transparent 44%),
                    radial-gradient(circle at 88% 12%, rgba(254, 205, 211, 0.36) 0%, transparent 42%),
                    radial-gradient(circle at 78% 76%, rgba(165, 243, 252, 0.34) 0%, transparent 46%),
                    radial-gradient(circle at 18% 82%, rgba(199, 210, 254, 0.36) 0%, transparent 45%),
                    linear-gradient(160deg, #F6F9FF 0%, #ECF2FB 52%, #F5F2FA 100%);
                background-attachment: fixed;
                color: var(--text-main);
                font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif;
            }

            /* 顶部栏半透明毛玻璃 */
            [data-testid="stHeader"] {
                background: rgba(246, 249, 255, 0.52) !important;
                backdrop-filter: blur(18px) saturate(160%);
                -webkit-backdrop-filter: blur(18px) saturate(160%);
                border-bottom: 1px solid rgba(255, 255, 255, 0.72);
            }

            /* 手机竖屏单手操作容器 */
            .block-container {
                max-width: 650px;
                padding-top: 1.35rem;
                padding-bottom: 3rem;
                padding-left: 1.05rem;
                padding-right: 1.05rem;
            }

            /* ==================== 佛山地铁白钩 Logo 徽章 ==================== */
            .fmetro-badge {
                position: relative;
                display: flex;
                align-items: center;
                justify-content: center;
                flex-shrink: 0;
                background: linear-gradient(145deg, #EE2E36 0%, #D41922 100%);
                box-shadow:
                    0 8px 20px rgba(212, 25, 34, 0.24),
                    inset 0 1px 1px rgba(255, 255, 255, 0.42);
                border: 1px solid rgba(255, 255, 255, 0.65);
            }
            .fmetro-badge-hero {
                width: 60px;
                height: 60px;
                border-radius: 18px;
                padding: 10px 8px;
            }
            .fmetro-badge-sidebar {
                width: 58px;
                height: 58px;
                border-radius: 17px;
                padding: 10px 8px;
                margin: 0 auto 0.65rem auto;
            }
            .fmetro-hook-img {
                width: 100%;
                height: auto;
                display: block;
                filter: drop-shadow(0 1px 2px rgba(120, 0, 10, 0.25));
            }
            .fmetro-badge-fallback {
                width: 58px;
                height: 58px;
                border-radius: 17px;
                font-size: 1.6rem;
                color: #FFFFFF;
            }

            /* ==================== 侧边栏毛玻璃 ==================== */
            [data-testid="stSidebar"] {
                background: rgba(255, 255, 255, 0.56) !important;
                backdrop-filter: blur(26px) saturate(180%);
                -webkit-backdrop-filter: blur(26px) saturate(180%);
                border-right: 1px solid rgba(255, 255, 255, 0.85);
                box-shadow: 6px 0 28px rgba(31, 45, 92, 0.06);
            }
            .sidebar-brand-card {
                background: rgba(255, 255, 255, 0.68);
                backdrop-filter: blur(18px);
                -webkit-backdrop-filter: blur(18px);
                border: 1px solid rgba(255, 255, 255, 0.92);
                border-radius: 22px;
                padding: 1.1rem 0.95rem 0.95rem 0.95rem;
                text-align: center;
                margin-bottom: 1.1rem;
                box-shadow: var(--glass-shadow-sm), inset 0 1px 0 rgba(255, 255, 255, 0.95);
            }
            .sidebar-brand-title {
                font-size: 1.05rem;
                font-weight: 800;
                color: var(--text-main);
                letter-spacing: 0.02em;
                margin-bottom: 0.18rem;
            }
            .sidebar-brand-sub {
                font-size: 0.74rem;
                color: var(--text-muted);
                letter-spacing: 0.06em;
            }
            .sidebar-footer-note {
                margin-top: 1.4rem;
                padding: 0.75rem 0.85rem;
                border-radius: 16px;
                background: rgba(255, 255, 255, 0.54);
                border: 1px solid rgba(255, 255, 255, 0.85);
                font-size: 0.76rem;
                color: var(--text-sub);
                line-height: 1.55;
                text-align: center;
            }

            /* 侧边栏导航胶囊 */
            [data-testid="stSidebar"] div[role="radiogroup"] {
                gap: 0.45rem;
            }
            [data-testid="stSidebar"] div[role="radiogroup"] > label {
                background: rgba(255, 255, 255, 0.44);
                border: 1px solid rgba(255, 255, 255, 0.75);
                border-radius: 14px;
                padding: 0.65rem 0.95rem !important;
                margin: 0 !important;
                transition: all 0.2s ease;
                cursor: pointer;
            }
            [data-testid="stSidebar"] div[role="radiogroup"] > label:hover {
                background: rgba(255, 255, 255, 0.78);
                transform: translateX(2px);
            }
            [data-testid="stSidebar"] div[role="radiogroup"] > label:has(input:checked) {
                background: rgba(255, 255, 255, 0.92);
                border: 1px solid rgba(70, 109, 245, 0.32);
                border-left: 3.5px solid var(--fmetro-red);
                box-shadow: 0 6px 18px rgba(31, 45, 92, 0.08);
            }
            [data-testid="stSidebar"] div[role="radiogroup"] > label > div:first-child {
                display: none;
            }
            [data-testid="stSidebar"] div[role="radiogroup"] > label p {
                font-size: 0.95rem !important;
                font-weight: 600 !important;
                color: var(--text-main) !important;
            }

            /* ==================== 顶部毛玻璃 Hero 卡片 ==================== */
            .glass-hero {
                background: var(--glass-bg);
                backdrop-filter: blur(24px) saturate(180%);
                -webkit-backdrop-filter: blur(24px) saturate(180%);
                border: 1px solid var(--glass-border);
                border-radius: 24px;
                padding: 1.15rem 1.25rem;
                margin-bottom: 1.2rem;
                box-shadow:
                    var(--glass-shadow),
                    inset 0 1px 0 rgba(255, 255, 255, 0.96);
            }
            .glass-hero-inner {
                display: flex;
                align-items: center;
                gap: 0.95rem;
            }
            .glass-hero-text {
                min-width: 0;
            }
            .glass-kicker {
                display: inline-flex;
                align-items: center;
                gap: 0.38rem;
                padding: 0.16rem 0.6rem;
                border-radius: 999px;
                background: rgba(255, 255, 255, 0.72);
                border: 1px solid rgba(223, 32, 40, 0.18);
                color: #B91C1C;
                font-size: 0.73rem;
                font-weight: 700;
                letter-spacing: 0.02em;
                margin-bottom: 0.36rem;
            }
            .kicker-dot {
                width: 6px;
                height: 6px;
                border-radius: 50%;
                background: var(--fmetro-red);
                display: inline-block;
            }
            .glass-title {
                margin: 0 !important;
                padding: 0 !important;
                font-size: 1.46rem !important;
                font-weight: 800 !important;
                line-height: 1.25 !important;
                color: var(--text-main) !important;
                letter-spacing: -0.01em;
            }
            .glass-subtitle {
                margin: 0.28rem 0 0 0 !important;
                font-size: 0.84rem !important;
                color: var(--text-sub) !important;
                line-height: 1.45 !important;
            }

            /* ==================== 分节标题 ==================== */
            .glass-section-head {
                display: flex;
                align-items: center;
                gap: 0.5rem;
                margin: 1.25rem 0 0.75rem 0;
            }
            .section-bar {
                width: 4px;
                height: 16px;
                border-radius: 999px;
                background: linear-gradient(180deg, #DF2028 0%, #466DF5 100%);
                flex-shrink: 0;
            }
            .section-title {
                font-size: 1.02rem;
                font-weight: 700;
                color: var(--text-main);
                white-space: nowrap;
            }
            .section-tag {
                font-size: 0.72rem;
                font-weight: 600;
                color: var(--brand-blue);
                background: rgba(255, 255, 255, 0.72);
                border: 1px solid rgba(70, 109, 245, 0.22);
                border-radius: 999px;
                padding: 0.08rem 0.52rem;
                white-space: nowrap;
            }
            .section-line {
                flex: 1;
                height: 1px;
                background: linear-gradient(90deg, rgba(148, 163, 184, 0.32) 0%, transparent 100%);
            }

            /* ==================== 按钮样式：通透磨砂 + 清爽主色 ==================== */
            div.stButton > button {
                min-height: 3.15rem;
                font-size: 1.01rem;
                font-weight: 700;
                border-radius: 16px;
                transition: transform 0.18s ease, box-shadow 0.2s ease, background 0.2s ease, border-color 0.2s ease;
                font-variant-numeric: tabular-nums;
            }
            div.stButton > button:active {
                transform: translateY(1px) scale(0.99);
            }

            /* 主按钮：清透晴空蓝毛玻璃渐变 */
            div.stButton > button[kind="primary"],
            div.stButton > button[data-testid="stBaseButton-primary"] {
                background: linear-gradient(135deg, #4368F5 0%, #648BFF 100%) !important;
                color: #FFFFFF !important;
                border: 1px solid rgba(255, 255, 255, 0.55) !important;
                box-shadow:
                    0 8px 22px rgba(67, 104, 245, 0.28),
                    inset 0 1px 0 rgba(255, 255, 255, 0.36) !important;
            }
            div.stButton > button[kind="primary"]:hover,
            div.stButton > button[data-testid="stBaseButton-primary"]:hover {
                transform: translateY(-1.5px);
                box-shadow:
                    0 12px 26px rgba(67, 104, 245, 0.34),
                    inset 0 1px 0 rgba(255, 255, 255, 0.45) !important;
            }

            /* 次按钮：纯白半透明亚克力毛玻璃 */
            div.stButton > button[kind="secondary"],
            div.stButton > button[data-testid="stBaseButton-secondary"] {
                background: rgba(255, 255, 255, 0.68) !important;
                backdrop-filter: blur(16px) saturate(160%);
                -webkit-backdrop-filter: blur(16px) saturate(160%);
                color: var(--text-main) !important;
                border: 1px solid rgba(255, 255, 255, 0.92) !important;
                box-shadow: var(--glass-shadow-sm), inset 0 1px 0 rgba(255, 255, 255, 0.95);
            }
            div.stButton > button[kind="secondary"]:hover,
            div.stButton > button[data-testid="stBaseButton-secondary"]:hover {
                transform: translateY(-1.5px);
                background: rgba(255, 255, 255, 0.88) !important;
                border-color: rgba(70, 109, 245, 0.35) !important;
                box-shadow: 0 8px 20px rgba(31, 45, 92, 0.1);
            }

            /* ==================== 进行中行程：通透蓝玻璃通行卡 ==================== */
            @keyframes pulseRing {
                0%, 100% { opacity: 1; box-shadow: 0 0 0 0 rgba(110, 231, 183, 0.75); }
                50% { opacity: 0.85; box-shadow: 0 0 0 6px rgba(110, 231, 183, 0); }
            }
            .active-trip-card {
                position: relative;
                overflow: hidden;
                background: linear-gradient(135deg, rgba(59, 104, 246, 0.86) 0%, rgba(96, 146, 255, 0.82) 55%, rgba(124, 178, 255, 0.84) 100%);
                backdrop-filter: blur(22px) saturate(180%);
                -webkit-backdrop-filter: blur(22px) saturate(180%);
                color: #FFFFFF;
                padding: 1.25rem 1.3rem;
                border-radius: 24px;
                margin-bottom: 1rem;
                border: 1px solid rgba(255, 255, 255, 0.62);
                box-shadow:
                    0 14px 32px rgba(67, 104, 245, 0.24),
                    inset 0 1px 0 rgba(255, 255, 255, 0.45);
            }
            .active-trip-watermark {
                position: absolute;
                right: 14px;
                bottom: 10px;
                width: 112px;
                opacity: 0.16;
                pointer-events: none;
                user-select: none;
            }
            .active-status-pill {
                display: inline-flex;
                align-items: center;
                gap: 0.42rem;
                padding: 0.18rem 0.65rem;
                border-radius: 999px;
                background: rgba(255, 255, 255, 0.2);
                border: 1px solid rgba(255, 255, 255, 0.4);
                font-size: 0.74rem;
                font-weight: 700;
                color: #FFFFFF;
                margin-bottom: 0.6rem;
            }
            .live-dot {
                width: 8px;
                height: 8px;
                border-radius: 50%;
                background: #6EE7B7;
                animation: pulseRing 1.8s infinite;
                display: inline-block;
            }
            .active-trip-title {
                font-size: 1.32rem;
                font-weight: 800;
                margin-bottom: 0.5rem;
                line-height: 1.35;
                position: relative;
                z-index: 1;
            }
            .active-route-arrow {
                opacity: 0.85;
                margin: 0 0.35rem;
            }
            .active-trip-meta {
                display: flex;
                flex-wrap: wrap;
                gap: 0.45rem 1.2rem;
                font-size: 0.88rem;
                color: rgba(255, 255, 255, 0.92);
                line-height: 1.5;
                font-variant-numeric: tabular-nums;
                position: relative;
                z-index: 1;
            }
            .active-elapsed-highlight {
                color: #FFFFFF;
                font-weight: 800;
                font-size: 0.96rem;
                text-decoration: underline;
                text-underline-offset: 3px;
                text-decoration-color: rgba(255, 255, 255, 0.55);
            }

            /* ==================== 快捷金额提示标签 ==================== */
            .quick-pay-label {
                display: flex;
                align-items: center;
                gap: 0.38rem;
                font-size: 0.88rem;
                font-weight: 700;
                color: #2B4596;
                margin-top: 0.85rem;
                margin-bottom: 0.45rem;
            }

            /* ==================== 最近记录：清透毛玻璃车票卡 ==================== */
            .history-card {
                background: rgba(255, 255, 255, 0.66);
                backdrop-filter: blur(18px) saturate(170%);
                -webkit-backdrop-filter: blur(18px) saturate(170%);
                border: 1px solid rgba(255, 255, 255, 0.9);
                border-left: 3.5px solid var(--brand-blue);
                border-radius: 18px;
                padding: 0.85rem 1.05rem;
                margin-bottom: 0.6rem;
                box-shadow: var(--glass-shadow-sm), inset 0 1px 0 rgba(255, 255, 255, 0.95);
                transition: transform 0.18s ease, background 0.2s ease, box-shadow 0.2s ease;
            }
            .history-card:hover {
                transform: translateY(-1px);
                background: rgba(255, 255, 255, 0.84);
                box-shadow: var(--glass-shadow);
            }
            .history-top-row {
                display: flex;
                align-items: center;
                justify-content: space-between;
                gap: 0.6rem;
            }
            .history-route {
                font-size: 0.98rem;
                font-weight: 700;
                color: var(--text-main);
                display: flex;
                align-items: center;
                flex-wrap: wrap;
                gap: 0.25rem;
            }
            .history-arrow {
                color: var(--fmetro-red);
                font-weight: 700;
                font-size: 0.9rem;
                margin: 0 0.18rem;
            }
            .history-amount {
                font-size: 1.04rem;
                font-weight: 800;
                color: var(--brand-blue);
                font-variant-numeric: tabular-nums;
                white-space: nowrap;
            }
            .history-meta {
                color: var(--text-muted);
                font-size: 0.8rem;
                margin-top: 0.34rem;
                font-variant-numeric: tabular-nums;
            }

            /* 优惠与异常徽章 */
            .discount-badge {
                display: inline-flex;
                align-items: center;
                background: rgba(220, 252, 231, 0.86);
                border: 1px solid rgba(34, 197, 94, 0.26);
                color: #15803D;
                font-size: 0.72rem;
                font-weight: 700;
                padding: 0.08rem 0.48rem;
                border-radius: 999px;
                margin-left: 0.25rem;
            }
            .anomaly-badge {
                display: inline-flex;
                align-items: center;
                background: rgba(254, 243, 199, 0.9);
                border: 1px solid rgba(245, 158, 11, 0.3);
                color: #B45309;
                font-size: 0.72rem;
                font-weight: 700;
                padding: 0.08rem 0.48rem;
                border-radius: 999px;
                margin-left: 0.25rem;
            }

            /* ==================== 最快路线推演毛玻璃盒 ==================== */
            .route-preview-box {
                background: rgba(255, 255, 255, 0.66);
                backdrop-filter: blur(18px) saturate(170%);
                -webkit-backdrop-filter: blur(18px) saturate(170%);
                border: 1px solid rgba(255, 255, 255, 0.92);
                border-radius: 18px;
                padding: 0.9rem 1.05rem;
                margin: 0.6rem 0 0.85rem 0;
                font-size: 0.86rem;
                color: var(--text-main);
                line-height: 1.62;
                box-shadow: var(--glass-shadow-sm), inset 0 1px 0 rgba(255, 255, 255, 0.95);
            }
            .route-preview-title {
                display: flex;
                align-items: center;
                flex-wrap: wrap;
                gap: 0.35rem;
                margin-bottom: 0.35rem;
                font-weight: 700;
                color: var(--text-main);
            }
            .route-line-chip {
                display: inline-block;
                padding: 0.08rem 0.55rem;
                border-radius: 999px;
                background: rgba(70, 109, 245, 0.12);
                border: 1px solid rgba(70, 109, 245, 0.22);
                color: #2B4596;
                font-size: 0.78rem;
                font-weight: 700;
            }
            .route-stats-row {
                color: var(--text-sub);
                font-size: 0.84rem;
            }
            .route-stats-row strong {
                color: var(--text-main);
            }
            .route-mid-stations {
                margin-top: 0.38rem;
                padding-top: 0.38rem;
                border-top: 1px dashed rgba(148, 163, 184, 0.35);
                font-size: 0.79rem;
                color: var(--text-muted);
            }

            /* ==================== 数据指标卡片 (st.metric) ==================== */
            [data-testid="stMetric"] {
                background: rgba(255, 255, 255, 0.68);
                backdrop-filter: blur(18px) saturate(170%);
                -webkit-backdrop-filter: blur(18px) saturate(170%);
                border: 1px solid rgba(255, 255, 255, 0.92);
                border-radius: 20px;
                padding: 0.95rem 1rem !important;
                box-shadow: var(--glass-shadow-sm), inset 0 1px 0 rgba(255, 255, 255, 0.95);
            }
            [data-testid="stMetricLabel"] {
                color: var(--text-sub) !important;
                font-size: 0.82rem !important;
                font-weight: 600 !important;
            }
            [data-testid="stMetricValue"] {
                color: var(--text-main) !important;
                font-size: 1.46rem !important;
                font-weight: 800 !important;
                font-variant-numeric: tabular-nums;
            }

            /* ==================== 表单输入控件毛玻璃化 ==================== */
            .stSelectbox label,
            .stMultiSelect label,
            .stNumberInput label,
            .stFileUploader label {
                color: var(--text-sub) !important;
                font-weight: 600 !important;
                font-size: 0.88rem !important;
            }
            [data-baseweb="select"] > div,
            [data-testid="stNumberInputContainer"] {
                background-color: rgba(255, 255, 255, 0.76) !important;
                backdrop-filter: blur(14px);
                border: 1px solid rgba(255, 255, 255, 0.94) !important;
                border-radius: 15px !important;
                color: var(--text-main) !important;
                box-shadow: 0 3px 12px rgba(31, 45, 92, 0.05);
            }
            [data-baseweb="select"] > div:focus-within,
            [data-testid="stNumberInputContainer"]:focus-within {
                border-color: rgba(70, 109, 245, 0.55) !important;
                box-shadow: 0 0 0 3px rgba(70, 109, 245, 0.14) !important;
            }
            [data-baseweb="tag"] {
                background: rgba(70, 109, 245, 0.12) !important;
                border: 1px solid rgba(70, 109, 245, 0.25) !important;
                border-radius: 999px !important;
                color: #2B4596 !important;
            }

            /* 文件上传区 */
            [data-testid="stFileUploaderDropzone"] {
                background: rgba(255, 255, 255, 0.64) !important;
                backdrop-filter: blur(16px);
                border: 1.5px dashed rgba(70, 109, 245, 0.35) !important;
                border-radius: 20px !important;
                padding: 1.2rem !important;
            }
            [data-testid="stFileUploaderDropzone"]:hover {
                border-color: var(--brand-blue) !important;
                background: rgba(255, 255, 255, 0.82) !important;
            }

            /* 折叠面板与数据表格 */
            [data-testid="stExpander"] {
                background: rgba(255, 255, 255, 0.64);
                backdrop-filter: blur(16px);
                border: 1px solid rgba(255, 255, 255, 0.9) !important;
                border-radius: 18px !important;
                box-shadow: var(--glass-shadow-sm);
                overflow: hidden;
            }
            [data-testid="stDataFrame"] {
                border: 1px solid rgba(255, 255, 255, 0.92);
                border-radius: 18px;
                overflow: hidden;
                box-shadow: var(--glass-shadow-sm);
            }

            /* 分割线 */
            hr {
                border: none !important;
                height: 1px !important;
                background: linear-gradient(90deg, transparent 0%, rgba(148, 163, 184, 0.32) 50%, transparent 100%) !important;
                margin: 1.2rem 0 !important;
            }

            /* 提示框 */
            [data-testid="stAlert"] {
                border-radius: 16px !important;
                backdrop-filter: blur(12px);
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
    """格式化快捷按钮金额显示，如 4.0 -> '💰 4.0元'，4.75 -> '💰 4.75元'。"""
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
    env_tag = "🧪 测试库" if "test" in DB_NAME.lower() else "📦 正式库"
    render_page_hero(
        title="地铁出行记录",
        subtitle=f"广佛地铁个人出行打卡 · 进站模式 ｜ {env_tag}：{DB_NAME}",
        badge_text="佛山地铁 · 进站打卡",
        show_logo=True,
    )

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
        render_section_header("最近出行记录", f"最近 {len(recent_trips)} 笔")
        for trip in recent_trips:
            amount_text = f"¥{trip['amount']:.2f}" if trip["amount"] is not None else "--"
            discount_html = ""
            if trip.get("discount") is not None and trip["discount"] > 0:
                discount_html = f'<span class="discount-badge">省¥{trip["discount"]:.2f}</span>'
            elif trip.get("discount") is None and trip.get("original_price") is not None:
                discount_html = '<span class="anomaly-badge">⚠️ 金额待核对</span>'
            transfer_text = f" · 换乘：{html.escape(trip['transfer_stations'])}" if trip["transfer_stations"] else ""
            entry_st = html.escape(trip["entry_station"])
            exit_st = html.escape(trip["exit_station"])
            entry_t = html.escape(trip["entry_time"])
            exit_t = html.escape(trip["exit_time"][11:]) if trip["exit_time"] else ""

            card_html = (
                '<div class="history-card">'
                '<div class="history-top-row">'
                f'<div class="history-route"><span>{entry_st}</span>'
                '<span class="history-arrow">→</span>'
                f'<span>{exit_st}</span>{discount_html}</div>'
                f'<div class="history-amount">{amount_text}</div>'
                "</div>"
                f'<div class="history-meta">{entry_t} ~ {exit_t}{transfer_text}</div>'
                "</div>"
            )
            st.markdown(card_html, unsafe_allow_html=True)


def render_exit_view(current_trip: dict) -> None:
    """情景 2：有进行中的行程 -> 出站结算界面（支持历史金额一键结算 + 手动兜底）。"""
    trip_id = current_trip["id"]
    entry_station = current_trip["entry_station"]
    entry_time = current_trip["entry_time"]
    elapsed_text = format_elapsed_time(entry_time)

    # 1. 醒目展示当前行程与已耗时（通透蓝毛玻璃卡 + 佛山地铁白钩水印）
    hook_uri = load_fmetro_hook_uri()
    watermark_html = f'<img src="{hook_uri}" alt="" class="active-trip-watermark" />' if hook_uri else ""
    active_card_html = (
        '<div class="active-trip-card">'
        f"{watermark_html}"
        '<div class="active-status-pill"><span class="live-dot"></span><span>行程进行中</span></div>'
        f'<div class="active-trip-title">{html.escape(entry_station)}'
        '<span class="active-route-arrow">→</span>行程中...</div>'
        '<div class="active-trip-meta">'
        f'<span>进站时间：{html.escape(entry_time)}</span>'
        f'<span>当前已耗时：<span class="active-elapsed-highlight">{html.escape(elapsed_text)}</span></span>'
        "</div>"
        "</div>"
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
        lines_chips = '<span style="color:#848FA6;margin:0 0.12rem;">→</span>'.join(
            f'<span class="route-line-chip">{html.escape(line)}</span>' for line in route_info["lines"]
        )
        route_html = (
            '<div class="route-preview-box">'
            f'<div class="route-preview-title"><span>预测最快路线</span>{lines_chips}</div>'
            f'<div class="route-stats-row">共 <strong>{stop_cnt}</strong> 站（含 <strong>{mid_cnt}</strong> 个中间站）｜'
            f'换乘：<strong>{html.escape(transfer_desc)}</strong>｜预估约 <strong>{route_info["est_minutes"]:.0f}</strong> 分钟</div>'
            f'<div class="route-mid-stations">途经中间站：{html.escape(mid_preview)}</div>'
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
            f'<div class="quick-pay-label">🎯 智能费用预测（本月已消费 ¥{cum_m:.2f} · {html.escape(tier_label)}）</div>',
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
    render_page_hero(
        title="统计数据",
        subtitle="已启用：广佛月度阶梯优惠精确核算（满80打8折/满200打5折）+ 最快路线中间站推演",
        badge_text="出行账本 · 数据统计",
        show_logo=True,
    )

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

    render_section_header("全网站点经过统计", "含推演中间站")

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
    render_page_hero(
        title="导入 PDF 行程单",
        subtitle="上传广佛/佛山地铁官方 PDF 行程单，自动解析预览并去重入库",
        badge_text="行程同步 · PDF 导入",
        show_logo=True,
    )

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
    render_section_header("解析结果预览", f"{len(records)} 条记录")
    st.dataframe(preview_rows, use_container_width=True, hide_index=True)

    st.write("")
    if st.button("✅ 确认导入数据库", type="primary", use_container_width=True):
        result = bulk_insert_completed_trips(records)
        st.success(
            f"导入完成！新增 **{result['inserted']}** 条，"
            f"重复忽略 **{result['duplicates']}** 条，"
            f"已自动回填 **{result['updated_discounts']}** 条行程的原价与优惠。"
        )


def render_sidebar_brand() -> None:
    """在侧边栏顶部渲染佛山地铁白钩 Logo 品牌名片。"""
    logo_badge = render_fmetro_logo_badge("sidebar")
    st.sidebar.markdown(
        '<div class="sidebar-brand-card">'
        f"{logo_badge}"
        '<div class="sidebar-brand-title">广佛地铁记录仪</div>'
        '<div class="sidebar-brand-sub">个人出行打卡 · 阶梯优惠核算</div>'
        "</div>",
        unsafe_allow_html=True,
    )


def main() -> None:
    page_icon = str(FMETRO_ICON_PATH) if FMETRO_ICON_PATH.exists() else "🚇"
    st.set_page_config(
        page_title="广佛地铁出行记录",
        page_icon=page_icon,
        layout="centered",
        initial_sidebar_state="auto",
    )
    inject_mobile_css()
    init_db()

    render_sidebar_brand()
    page = st.sidebar.radio(
        "功能导航",
        options=["🚇 进入打卡", "📊 统计数据", "📄 导入 PDF"],
        index=0,
    )
    st.sidebar.markdown(
        '<div class="sidebar-footer-note">广佛地铁月度阶梯优惠<br/>满 80 打 8 折 · 满 200 打 5 折</div>',
        unsafe_allow_html=True,
    )

    if page == "🚇 进入打卡":
        render_checkin_page()
    elif page == "📊 统计数据":
        render_stats_view()
    else:
        render_import_view()


if __name__ == "__main__":
    main()
