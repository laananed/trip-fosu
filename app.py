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
SKY_BG_PATH = ASSETS_DIR / "sky_station_bg.jpg"


@st.cache_data(show_spinner=False)
def load_fmetro_hook_uri() -> str:
    """加载去文字后的佛山地铁白色钩子 Logo（透明背景 PNG）并转为 Data URI。"""
    if not FMETRO_HOOK_PATH.exists():
        return ""
    encoded = base64.b64encode(FMETRO_HOOK_PATH.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


@st.cache_data(show_spinner=False)
def load_sky_bg_uri() -> str:
    """加载蓝白晴空与水上电车站背景图并转为 Data URI。"""
    if not SKY_BG_PATH.exists():
        return ""
    encoded = base64.b64encode(SKY_BG_PATH.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def render_fmetro_logo_badge() -> str:
    """生成佛山地铁白钩红底圆角图标 HTML。"""
    hook_uri = load_fmetro_hook_uri()
    if not hook_uri:
        return '<div class="fmetro-badge fmetro-badge-fallback">🚇</div>'
    return (
        '<div class="fmetro-badge">'
        f'<img src="{hook_uri}" alt="佛山地铁" class="fmetro-hook-img" />'
        "</div>"
    )


def render_page_hero(title: str, subtitle: str, badge_text: str, show_logo: bool = True) -> None:
    """渲染悬浮于蓝白晴空背景上的清透毛玻璃 Hero 卡片。"""
    logo_html = render_fmetro_logo_badge() if show_logo else ""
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
    """渲染蓝白风格分节标题。"""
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
    """注入蓝白夏日晴空背景 + 毛玻璃内容卡片 + 纯色文字侧边栏样式。"""
    sky_bg_uri = load_sky_bg_uri()
    if sky_bg_uri:
        app_bg_css = (
            f'background-image: linear-gradient(180deg, rgba(22, 100, 212, 0.10) 0%, '
            f'rgba(255, 255, 255, 0.06) 50%, rgba(22, 100, 212, 0.08) 100%), url("{sky_bg_uri}");'
            "background-size: cover;"
            "background-position: center bottom;"
            "background-attachment: fixed;"
            "background-repeat: no-repeat;"
        )
    else:
        app_bg_css = "background: linear-gradient(180deg, #1A73E8 0%, #7CC4FF 55%, #EBF5FF 100%);"

    st.markdown(
        f"""
        <style>
            :root {{
                --sky-solid: #1864D4;
                --sky-accent: #1A73E8;
                --sky-light: #4DA3FF;
                --fmetro-red: #DF2028;
                --glass-bg: rgba(255, 255, 255, 0.78);
                --glass-bg-strong: rgba(255, 255, 255, 0.88);
                --glass-border: rgba(255, 255, 255, 0.92);
                --glass-shadow: 0 10px 28px rgba(13, 66, 148, 0.16);
                --glass-shadow-sm: 0 4px 16px rgba(13, 66, 148, 0.12);
                --text-main: #132542;
                --text-sub: #475D7F;
                --text-muted: #6C81A3;
            }}

            /* 主区域：蓝白夏日晴空与水上电车站全屏背景 */
            .stApp {{
                background-color: #2B82EB;
                {app_bg_css}
                color: var(--text-main);
                font-family: "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", system-ui, -apple-system, sans-serif;
            }}

            /* 顶部工具栏半透明融入天空背景 */
            [data-testid="stHeader"] {{
                background: rgba(255, 255, 255, 0.28) !important;
                backdrop-filter: blur(12px);
                -webkit-backdrop-filter: blur(12px);
                border-bottom: 1px solid rgba(255, 255, 255, 0.45);
            }}

            /* 手机竖屏单手操作容器 */
            .block-container {{
                max-width: 650px;
                padding-top: 1.35rem;
                padding-bottom: 3rem;
                padding-left: 1.05rem;
                padding-right: 1.05rem;
            }}

            /* ==================== 佛山地铁白钩 Logo 徽章 ==================== */
            .fmetro-badge {{
                display: flex;
                align-items: center;
                justify-content: center;
                flex-shrink: 0;
                width: 58px;
                height: 58px;
                border-radius: 16px;
                padding: 10px 8px;
                background: linear-gradient(145deg, #EE2E36 0%, #D41922 100%);
                box-shadow: 0 6px 16px rgba(212, 25, 34, 0.24);
                border: 1px solid rgba(255, 255, 255, 0.72);
            }}
            .fmetro-hook-img {{
                width: 100%;
                height: auto;
                display: block;
            }}
            .fmetro-badge-fallback {{
                font-size: 1.6rem;
                color: #FFFFFF;
            }}

            /* ==================== 侧边栏：纯色背景 + 纯文本渲染 ==================== */
            [data-testid="stSidebar"] {{
                background: var(--sky-solid) !important;
                background-image: none !important;
                backdrop-filter: none !important;
                -webkit-backdrop-filter: none !important;
                border-right: none !important;
                box-shadow: none !important;
            }}
            [data-testid="stSidebar"] *,
            [data-testid="stSidebar"] label,
            [data-testid="stSidebar"] p,
            [data-testid="stSidebar"] span {{
                color: #FFFFFF !important;
            }}
            [data-testid="stSidebar"] button[kind="header"],
            [data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] svg {{
                color: #FFFFFF !important;
                fill: #FFFFFF !important;
            }}

            .sidebar-pure-header {{
                padding: 0.4rem 0.2rem 1rem 0.2rem;
                margin-bottom: 1rem;
                border-bottom: 1px solid rgba(255, 255, 255, 0.24);
            }}
            .sidebar-pure-title {{
                font-size: 1.18rem;
                font-weight: 800;
                color: #FFFFFF;
                letter-spacing: 0.04em;
                margin: 0 0 0.25rem 0;
            }}
            .sidebar-pure-sub {{
                font-size: 0.8rem;
                color: rgba(255, 255, 255, 0.78) !important;
                margin: 0;
                line-height: 1.4;
            }}
            .sidebar-pure-footer {{
                margin-top: 1.8rem;
                padding-top: 0.9rem;
                border-top: 1px solid rgba(255, 255, 255, 0.24);
                font-size: 0.78rem;
                color: rgba(255, 255, 255, 0.76) !important;
                line-height: 1.6;
            }}

            /* 侧边栏导航：极简纯文本行，无卡片边框与阴影 */
            [data-testid="stSidebar"] .stRadio > label {{
                font-size: 0.76rem !important;
                letter-spacing: 0.08em;
                opacity: 0.72;
                margin-bottom: 0.35rem !important;
            }}
            [data-testid="stSidebar"] div[role="radiogroup"] {{
                gap: 0.15rem;
            }}
            [data-testid="stSidebar"] div[role="radiogroup"] > label {{
                background: transparent !important;
                border: none !important;
                border-left: 3px solid transparent !important;
                border-radius: 0 !important;
                padding: 0.58rem 0.75rem !important;
                margin: 0 !important;
                box-shadow: none !important;
                transition: background 0.16s ease, border-color 0.16s ease;
                cursor: pointer;
            }}
            [data-testid="stSidebar"] div[role="radiogroup"] > label:hover {{
                background: rgba(255, 255, 255, 0.10) !important;
            }}
            [data-testid="stSidebar"] div[role="radiogroup"] > label:has(input:checked) {{
                background: rgba(255, 255, 255, 0.16) !important;
                border-left: 3px solid #FFFFFF !important;
            }}
            [data-testid="stSidebar"] div[role="radiogroup"] > label > div:first-child {{
                display: none;
            }}
            [data-testid="stSidebar"] div[role="radiogroup"] > label p {{
                font-size: 0.98rem !important;
                font-weight: 500 !important;
                color: rgba(255, 255, 255, 0.84) !important;
            }}
            [data-testid="stSidebar"] div[role="radiogroup"] > label:has(input:checked) p {{
                font-weight: 700 !important;
                color: #FFFFFF !important;
            }}

            /* ==================== 顶部毛玻璃 Hero 卡片 ==================== */
            .glass-hero {{
                background: var(--glass-bg);
                backdrop-filter: blur(18px) saturate(160%);
                -webkit-backdrop-filter: blur(18px) saturate(160%);
                border: 1px solid var(--glass-border);
                border-radius: 20px;
                padding: 1.1rem 1.25rem;
                margin-bottom: 1.15rem;
                box-shadow: var(--glass-shadow);
            }}
            .glass-hero-inner {{
                display: flex;
                align-items: center;
                gap: 0.95rem;
            }}
            .glass-hero-text {{
                min-width: 0;
            }}
            .glass-kicker {{
                display: inline-flex;
                align-items: center;
                gap: 0.36rem;
                padding: 0.14rem 0.58rem;
                border-radius: 999px;
                background: rgba(24, 100, 212, 0.10);
                border: 1px solid rgba(24, 100, 212, 0.20);
                color: var(--sky-solid);
                font-size: 0.73rem;
                font-weight: 700;
                margin-bottom: 0.34rem;
            }}
            .kicker-dot {{
                width: 6px;
                height: 6px;
                border-radius: 50%;
                background: var(--fmetro-red);
                display: inline-block;
            }}
            .glass-title {{
                margin: 0 !important;
                padding: 0 !important;
                font-size: 1.44rem !important;
                font-weight: 800 !important;
                line-height: 1.25 !important;
                color: var(--text-main) !important;
            }}
            .glass-subtitle {{
                margin: 0.26rem 0 0 0 !important;
                font-size: 0.84rem !important;
                color: var(--text-sub) !important;
                line-height: 1.45 !important;
            }}

            /* ==================== 分节标题 ==================== */
            .glass-section-head {{
                display: flex;
                align-items: center;
                gap: 0.5rem;
                margin: 1.25rem 0 0.72rem 0;
                padding: 0.42rem 0.82rem;
                border-radius: 12px;
                background: rgba(255, 255, 255, 0.76);
                backdrop-filter: blur(12px);
                -webkit-backdrop-filter: blur(12px);
                border: 1px solid rgba(255, 255, 255, 0.90);
                box-shadow: var(--glass-shadow-sm);
            }}
            .section-bar {{
                width: 4px;
                height: 15px;
                border-radius: 999px;
                background: var(--sky-solid);
                flex-shrink: 0;
            }}
            .section-title {{
                font-size: 0.98rem;
                font-weight: 700;
                color: var(--text-main);
                white-space: nowrap;
            }}
            .section-tag {{
                font-size: 0.72rem;
                font-weight: 600;
                color: var(--sky-solid);
                background: rgba(24, 100, 212, 0.10);
                border-radius: 999px;
                padding: 0.08rem 0.52rem;
                white-space: nowrap;
            }}
            .section-line {{
                flex: 1;
            }}

            /* ==================== 按钮样式：晴空蓝主按钮 + 白磨砂次按钮 ==================== */
            div.stButton > button {{
                min-height: 3.1rem;
                font-size: 1rem;
                font-weight: 700;
                border-radius: 14px;
                transition: transform 0.16s ease, box-shadow 0.18s ease, background 0.18s ease;
                font-variant-numeric: tabular-nums;
            }}
            div.stButton > button:active {{
                transform: translateY(1px) scale(0.99);
            }}
            div.stButton > button[kind="primary"],
            div.stButton > button[data-testid="stBaseButton-primary"] {{
                background: var(--sky-solid) !important;
                color: #FFFFFF !important;
                border: 1px solid rgba(255, 255, 255, 0.45) !important;
                box-shadow: 0 8px 20px rgba(24, 100, 212, 0.30) !important;
            }}
            div.stButton > button[kind="primary"]:hover,
            div.stButton > button[data-testid="stBaseButton-primary"]:hover {{
                background: #1456BA !important;
                transform: translateY(-1px);
                box-shadow: 0 10px 24px rgba(24, 100, 212, 0.36) !important;
            }}
            div.stButton > button[kind="secondary"],
            div.stButton > button[data-testid="stBaseButton-secondary"] {{
                background: rgba(255, 255, 255, 0.82) !important;
                backdrop-filter: blur(14px);
                -webkit-backdrop-filter: blur(14px);
                color: var(--text-main) !important;
                border: 1px solid rgba(255, 255, 255, 0.94) !important;
                box-shadow: var(--glass-shadow-sm);
            }}
            div.stButton > button[kind="secondary"]:hover,
            div.stButton > button[data-testid="stBaseButton-secondary"]:hover {{
                background: rgba(255, 255, 255, 0.95) !important;
                border-color: rgba(24, 100, 212, 0.42) !important;
                transform: translateY(-1px);
            }}

            /* ==================== 进行中行程：蓝白晴空通行卡 ==================== */
            @keyframes pulseRing {{
                0%, 100% {{ opacity: 1; box-shadow: 0 0 0 0 rgba(134, 239, 172, 0.78); }}
                50% {{ opacity: 0.85; box-shadow: 0 0 0 6px rgba(134, 239, 172, 0); }}
            }}
            .active-trip-card {{
                position: relative;
                overflow: hidden;
                background: rgba(24, 100, 212, 0.88);
                backdrop-filter: blur(18px);
                -webkit-backdrop-filter: blur(18px);
                color: #FFFFFF;
                padding: 1.2rem 1.3rem;
                border-radius: 20px;
                margin-bottom: 1rem;
                border: 1px solid rgba(255, 255, 255, 0.62);
                box-shadow: 0 12px 28px rgba(13, 66, 148, 0.26);
            }}
            .active-trip-watermark {{
                position: absolute;
                right: 14px;
                bottom: 10px;
                width: 108px;
                opacity: 0.16;
                pointer-events: none;
                user-select: none;
            }}
            .active-status-pill {{
                display: inline-flex;
                align-items: center;
                gap: 0.4rem;
                padding: 0.16rem 0.62rem;
                border-radius: 999px;
                background: rgba(255, 255, 255, 0.20);
                border: 1px solid rgba(255, 255, 255, 0.38);
                font-size: 0.74rem;
                font-weight: 700;
                color: #FFFFFF;
                margin-bottom: 0.58rem;
            }}
            .live-dot {{
                width: 8px;
                height: 8px;
                border-radius: 50%;
                background: #86EFAC;
                animation: pulseRing 1.8s infinite;
                display: inline-block;
            }}
            .active-trip-title {{
                font-size: 1.3rem;
                font-weight: 800;
                margin-bottom: 0.48rem;
                line-height: 1.35;
                position: relative;
                z-index: 1;
            }}
            .active-route-arrow {{
                opacity: 0.85;
                margin: 0 0.32rem;
            }}
            .active-trip-meta {{
                display: flex;
                flex-wrap: wrap;
                gap: 0.45rem 1.2rem;
                font-size: 0.88rem;
                color: rgba(255, 255, 255, 0.94);
                line-height: 1.5;
                font-variant-numeric: tabular-nums;
                position: relative;
                z-index: 1;
            }}
            .active-elapsed-highlight {{
                color: #FFFFFF;
                font-weight: 800;
                font-size: 0.95rem;
                text-decoration: underline;
                text-underline-offset: 3px;
                text-decoration-color: rgba(255, 255, 255, 0.55);
            }}

            /* ==================== 快捷金额提示标签 ==================== */
            .quick-pay-label {{
                display: inline-flex;
                align-items: center;
                gap: 0.36rem;
                font-size: 0.86rem;
                font-weight: 700;
                color: var(--sky-solid);
                background: rgba(255, 255, 255, 0.82);
                backdrop-filter: blur(10px);
                border: 1px solid rgba(255, 255, 255, 0.92);
                border-radius: 10px;
                padding: 0.28rem 0.68rem;
                margin-top: 0.8rem;
                margin-bottom: 0.45rem;
                box-shadow: var(--glass-shadow-sm);
            }}

            /* ==================== 最近记录：清透白磨砂车票卡 ==================== */
            .history-card {{
                background: rgba(255, 255, 255, 0.82);
                backdrop-filter: blur(16px);
                -webkit-backdrop-filter: blur(16px);
                border: 1px solid rgba(255, 255, 255, 0.94);
                border-left: 3.5px solid var(--sky-solid);
                border-radius: 16px;
                padding: 0.82rem 1rem;
                margin-bottom: 0.58rem;
                box-shadow: var(--glass-shadow-sm);
                transition: transform 0.16s ease, background 0.18s ease;
            }}
            .history-card:hover {{
                transform: translateY(-1px);
                background: rgba(255, 255, 255, 0.94);
            }}
            .history-top-row {{
                display: flex;
                align-items: center;
                justify-content: space-between;
                gap: 0.6rem;
            }}
            .history-route {{
                font-size: 0.98rem;
                font-weight: 700;
                color: var(--text-main);
                display: flex;
                align-items: center;
                flex-wrap: wrap;
                gap: 0.24rem;
            }}
            .history-arrow {{
                color: var(--sky-solid);
                font-weight: 700;
                font-size: 0.9rem;
                margin: 0 0.16rem;
            }}
            .history-amount {{
                font-size: 1.04rem;
                font-weight: 800;
                color: var(--sky-solid);
                font-variant-numeric: tabular-nums;
                white-space: nowrap;
            }}
            .history-meta {{
                color: var(--text-muted);
                font-size: 0.8rem;
                margin-top: 0.32rem;
                font-variant-numeric: tabular-nums;
            }}

            /* 优惠与异常徽章 */
            .discount-badge {{
                display: inline-flex;
                align-items: center;
                background: #DCFCE7;
                color: #15803D;
                font-size: 0.72rem;
                font-weight: 700;
                padding: 0.08rem 0.46rem;
                border-radius: 999px;
                margin-left: 0.24rem;
            }}
            .anomaly-badge {{
                display: inline-flex;
                align-items: center;
                background: #FEF3C7;
                color: #B45309;
                font-size: 0.72rem;
                font-weight: 700;
                padding: 0.08rem 0.46rem;
                border-radius: 999px;
                margin-left: 0.24rem;
            }}

            /* ==================== 最快路线推演盒 ==================== */
            .route-preview-box {{
                background: rgba(255, 255, 255, 0.82);
                backdrop-filter: blur(16px);
                -webkit-backdrop-filter: blur(16px);
                border: 1px solid rgba(255, 255, 255, 0.94);
                border-radius: 16px;
                padding: 0.88rem 1rem;
                margin: 0.6rem 0 0.85rem 0;
                font-size: 0.86rem;
                color: var(--text-main);
                line-height: 1.62;
                box-shadow: var(--glass-shadow-sm);
            }}
            .route-preview-title {{
                display: flex;
                align-items: center;
                flex-wrap: wrap;
                gap: 0.35rem;
                margin-bottom: 0.34rem;
                font-weight: 700;
                color: var(--text-main);
            }}
            .route-line-chip {{
                display: inline-block;
                padding: 0.08rem 0.54rem;
                border-radius: 999px;
                background: rgba(24, 100, 212, 0.12);
                border: 1px solid rgba(24, 100, 212, 0.22);
                color: var(--sky-solid);
                font-size: 0.78rem;
                font-weight: 700;
            }}
            .route-stats-row {{
                color: var(--text-sub);
                font-size: 0.84rem;
            }}
            .route-stats-row strong {{
                color: var(--text-main);
            }}
            .route-mid-stations {{
                margin-top: 0.36rem;
                padding-top: 0.36rem;
                border-top: 1px dashed rgba(24, 100, 212, 0.22);
                font-size: 0.79rem;
                color: var(--text-muted);
            }}

            /* ==================== 数据指标卡片 (st.metric) ==================== */
            [data-testid="stMetric"] {{
                background: rgba(255, 255, 255, 0.82);
                backdrop-filter: blur(16px);
                -webkit-backdrop-filter: blur(16px);
                border: 1px solid rgba(255, 255, 255, 0.94);
                border-radius: 18px;
                padding: 0.92rem 1rem !important;
                box-shadow: var(--glass-shadow-sm);
            }}
            [data-testid="stMetricLabel"] {{
                color: var(--text-sub) !important;
                font-size: 0.82rem !important;
                font-weight: 600 !important;
            }}
            [data-testid="stMetricValue"] {{
                color: var(--text-main) !important;
                font-size: 1.44rem !important;
                font-weight: 800 !important;
                font-variant-numeric: tabular-nums;
            }}

            /* ==================== 表单输入控件清晰可读 ==================== */
            .stSelectbox label,
            .stMultiSelect label,
            .stNumberInput label,
            .stFileUploader label {{
                display: inline-block;
                background: rgba(255, 255, 255, 0.76);
                padding: 0.16rem 0.56rem;
                border-radius: 8px;
                color: var(--text-main) !important;
                font-weight: 700 !important;
                font-size: 0.86rem !important;
                margin-bottom: 0.28rem !important;
            }}
            [data-baseweb="select"] > div,
            [data-testid="stNumberInputContainer"] {{
                background-color: rgba(255, 255, 255, 0.88) !important;
                backdrop-filter: blur(12px);
                border: 1px solid rgba(255, 255, 255, 0.96) !important;
                border-radius: 14px !important;
                color: var(--text-main) !important;
                box-shadow: var(--glass-shadow-sm);
            }}
            [data-baseweb="select"] > div:focus-within,
            [data-testid="stNumberInputContainer"]:focus-within {{
                border-color: var(--sky-solid) !important;
                box-shadow: 0 0 0 3px rgba(24, 100, 212, 0.18) !important;
            }}
            [data-baseweb="tag"] {{
                background: rgba(24, 100, 212, 0.12) !important;
                border: 1px solid rgba(24, 100, 212, 0.24) !important;
                border-radius: 999px !important;
                color: var(--sky-solid) !important;
            }}

            /* 文件上传区 */
            [data-testid="stFileUploaderDropzone"] {{
                background: rgba(255, 255, 255, 0.80) !important;
                backdrop-filter: blur(14px);
                border: 1.5px dashed rgba(24, 100, 212, 0.42) !important;
                border-radius: 18px !important;
                padding: 1.2rem !important;
            }}
            [data-testid="stFileUploaderDropzone"]:hover {{
                border-color: var(--sky-solid) !important;
                background: rgba(255, 255, 255, 0.92) !important;
            }}

            /* 折叠面板与数据表格 */
            [data-testid="stExpander"] {{
                background: rgba(255, 255, 255, 0.82);
                backdrop-filter: blur(14px);
                border: 1px solid rgba(255, 255, 255, 0.94) !important;
                border-radius: 16px !important;
                box-shadow: var(--glass-shadow-sm);
                overflow: hidden;
            }}
            [data-testid="stDataFrame"] {{
                background: rgba(255, 255, 255, 0.90);
                border: 1px solid rgba(255, 255, 255, 0.96);
                border-radius: 16px;
                overflow: hidden;
                box-shadow: var(--glass-shadow-sm);
            }}

            /* 分割线 */
            hr {{
                border: none !important;
                height: 1px !important;
                background: rgba(255, 255, 255, 0.65) !important;
                margin: 1.15rem 0 !important;
            }}

            /* 提示框 */
            [data-testid="stAlert"] {{
                border-radius: 14px !important;
                backdrop-filter: blur(12px);
            }}

            #MainMenu {{ visibility: hidden; }}
            footer {{ visibility: hidden; }}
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

    # 1. 醒目展示当前行程与已耗时（蓝白晴空通行卡 + 佛山地铁白钩水印）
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
        lines_chips = '<span style="color:#6C81A3;margin:0 0.12rem;">→</span>'.join(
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
    """在侧边栏顶部渲染极简纯色 + 纯文本品牌标题。"""
    st.sidebar.markdown(
        '<div class="sidebar-pure-header">'
        '<div class="sidebar-pure-title">广佛地铁记录仪</div>'
        '<div class="sidebar-pure-sub">个人出行打卡 · 月度阶梯优惠核算</div>'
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
        options=["进入打卡", "统计数据", "导入 PDF"],
        index=0,
    )
    st.sidebar.markdown(
        '<div class="sidebar-pure-footer">广佛地铁月度阶梯优惠<br/>满 80 打 8 折 · 满 200 打 5 折</div>',
        unsafe_allow_html=True,
    )

    if page == "进入打卡":
        render_checkin_page()
    elif page == "统计数据":
        render_stats_view()
    else:
        render_import_view()


if __name__ == "__main__":
    main()
