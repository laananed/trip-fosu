import argparse
import csv
import os
import re
import sqlite3
import pdfplumber

from db import DB_NAME, bulk_insert_completed_trips, init_db

DEFAULT_DB_NAME = DB_NAME
DEFAULT_PDF_PATH = "history.pdf"

# ==============================================================================
# 【重要：有边框表格的列索引配置区】
# 当 PDF 表格带有完整边框时，脚本会优先使用 extract_tables() 并按以下列索引取值
# （从 0 开始计数，例如第 1 列为 0，第 2 列为 1）。
# 佛山地铁官方行程单（无边框数据行）会自动走下方的文本正则解析逻辑，无需手动改索引。
# ==============================================================================
COL_INDEX = {
    "entry_time": 1,     # 进站时间所在列索引
    "entry_station": 2,  # 进站站点所在列索引
    "exit_time": 3,      # 出站时间所在列索引
    "exit_station": 4,   # 出站站点所在列索引
    "amount": 5,         # 实际扣费金额所在列索引
}

# 调试模式：设为 True 时，会打印解析模式及前几条解析结果，方便核对
DEBUG_PREVIEW = True

# 用于识别并跳过表头、汇总行等无关行的关键词
HEADER_KEYWORDS = ("进站", "出站", "站点", "时间", "金额", "序号", "合计", "总计", "行程单")

# 佛山地铁行程单无边框文本行正则：
# 示例：1 2026-04-05 09:01:20 佛山大学 2026-04-05 09:22:11 佛山西站 4.00
TEXT_ROW_PATTERN = re.compile(
    r"^\s*\d+\s+"
    r"(?P<entry_time>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+"
    r"(?P<entry_station>.+?)\s+"
    r"(?P<exit_time>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+"
    r"(?P<exit_station>.+?)\s+"
    r"[¥￥]?(?P<amount>-?\d+(?:\.\d+)?)\s*元?\s*$"
)


def clean_cell(value, join_with=" "):
    """清洗单元格文本：处理 None、换行符和多余空白。"""
    if value is None:
        return ""
    text = str(value).strip()
    text = re.sub(r"\s*\n\s*", join_with, text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def parse_amount(raw_amount):
    """从金额字符串中提取浮点数，兼容 '¥4.00'、'4.00元'、'￥ 3.8' 等格式。"""
    text = clean_cell(raw_amount, join_with="")
    if not text:
        return None
    text = text.replace(",", "")
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group())
    except ValueError:
        return None


def is_header_or_invalid_row(row):
    """判断当前行是否为表头、空行或汇总行。"""
    if not row:
        return True

    non_empty_cells = [clean_cell(cell) for cell in row if clean_cell(cell)]
    if not non_empty_cells:
        return True

    row_text = " ".join(non_empty_cells)
    if any(keyword in row_text for keyword in HEADER_KEYWORDS):
        has_time_like = bool(re.search(r"\d{4}[-/年]\d{1,2}[-/月]\d{1,2}|\d{1,2}:\d{2}", row_text))
        if not has_time_like:
            return True

    return False


def extract_records_from_tables(page, max_required_col):
    """尝试从有边框表格提取记录。返回 (records, skipped_count)。"""
    records = []
    skipped = 0
    tables = page.extract_tables() or []

    for table in tables:
        if not table:
            continue
        for row in table:
            if is_header_or_invalid_row(row):
                skipped += 1
                continue
            if len(row) <= max_required_col:
                skipped += 1
                continue

            entry_time = clean_cell(row[COL_INDEX["entry_time"]], join_with=" ")
            entry_station = clean_cell(row[COL_INDEX["entry_station"]], join_with="")
            exit_time = clean_cell(row[COL_INDEX["exit_time"]], join_with=" ")
            exit_station = clean_cell(row[COL_INDEX["exit_station"]], join_with="")
            amount = parse_amount(row[COL_INDEX["amount"]])

            if not all([entry_time, entry_station, exit_time, exit_station]) or amount is None:
                skipped += 1
                continue

            records.append((entry_time, entry_station, exit_time, exit_station, amount))

    return records, skipped


def extract_records_from_text(page):
    """针对无边框数据行（如佛山地铁官方行程单 PDF），按文本行正则提取记录。"""
    records = []
    skipped = 0
    text = page.extract_text() or ""

    for line in text.splitlines():
        match = TEXT_ROW_PATTERN.match(line)
        if not match:
            if line.strip():
                skipped += 1
            continue

        entry_time = clean_cell(match.group("entry_time"), join_with=" ")
        entry_station = clean_cell(match.group("entry_station"), join_with="")
        exit_time = clean_cell(match.group("exit_time"), join_with=" ")
        exit_station = clean_cell(match.group("exit_station"), join_with="")
        amount = parse_amount(match.group("amount"))

        if amount is None:
            skipped += 1
            continue

        records.append((entry_time, entry_station, exit_time, exit_station, amount))

    return records, skipped


def export_csv(db_path, csv_path):
    """将 trips 表导出为 UTF-8-BOM CSV，方便用 Excel 直接打开核对。"""
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, entry_time, entry_station, exit_time, exit_station,
                   amount, original_price, discount, transfer_stations, status
            FROM trips
            ORDER BY entry_time ASC
            """
        )
        rows = cursor.fetchall()
        headers = [desc[0] for desc in cursor.description]

    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)

    print(f"CSV 预览文件已导出：{csv_path}（共 {len(rows)} 条）")


def parse_pdf_file(pdf_source):
    """
    解析 PDF 行程单（支持文件路径或二进制文件流如 Streamlit UploadedFile）。
    返回包含 pages、records、skipped、total_amount、page_summaries 的字典。
    """
    max_required_col = max(COL_INDEX.values())
    all_records = []
    skipped_count = 0
    page_summaries = []

    with pdfplumber.open(pdf_source) as pdf:
        page_count = len(pdf.pages)
        for page_num, page in enumerate(pdf.pages, start=1):
            # 1. 优先尝试有边框表格提取
            records, page_skipped = extract_records_from_tables(page, max_required_col)
            mode = "表格模式"

            # 2. 若表格模式未提取到有效行程（如数据行无边框），自动切换文本正则模式
            if not records:
                records, page_skipped = extract_records_from_text(page)
                mode = "文本正则模式"

            skipped_count += page_skipped
            all_records.extend(records)
            page_summaries.append(
                {
                    "page": page_num,
                    "mode": mode,
                    "count": len(records),
                    "skipped": page_skipped,
                }
            )

    total_amount = round(sum(r[4] for r in all_records), 2)
    return {
        "pages": page_count,
        "records": all_records,
        "skipped": skipped_count,
        "total_amount": total_amount,
        "page_summaries": page_summaries,
    }


def parse_pdf_and_insert(pdf_path=DEFAULT_PDF_PATH, db_path=DEFAULT_DB_NAME, csv_path=None):
    """读取 PDF 行程单，清洗数据并批量写入 SQLite 数据库。"""
    if not os.path.exists(pdf_path):
        print(f"错误：未找到文件 '{pdf_path}'，请确认路径是否正确。")
        return

    try:
        parsed = parse_pdf_file(pdf_path)
        print(f"成功打开 {pdf_path}，共 {parsed['pages']} 页，开始解析...")
        for p in parsed["page_summaries"]:
            print(f"  第 {p['page']} 页（{p['mode']}）：提取 {p['count']} 条行程，跳过 {p['skipped']} 行非行程内容")

        all_records = parsed["records"]
        result = bulk_insert_completed_trips(all_records, db_path=db_path)

        print(
            f"\n历史数据导入完成！\n"
            f"  本次解析行程：{len(all_records)} 条，合计金额：{parsed['total_amount']:.2f} 元\n"
            f"  成功入库：{result['inserted']} 条，重复忽略：{result['duplicates']} 条，跳过表头/无效行：{parsed['skipped']} 行\n"
            f"  已自动回填原价与阶梯优惠：{result['updated_discounts']} 条已完成行程"
        )

        if DEBUG_PREVIEW and all_records:
            print("\n--- [结果预览] 前 5 条 ---")
            for r in all_records[:5]:
                print(f"  {r[0]} | {r[1]} -> {r[3]} | {r[2]} | ¥{r[4]:.2f}")
            print("--- [结果预览] 后 3 条 ---")
            for r in all_records[-3:]:
                print(f"  {r[0]} | {r[1]} -> {r[3]} | {r[2]} | ¥{r[4]:.2f}")

        if csv_path:
            export_csv(db_path, csv_path)

    except Exception as e:
        print(f"解析或入库过程中发生异常：{e}")


def main():
    parser = argparse.ArgumentParser(description="佛山地铁 PDF 行程单解析并导入 SQLite")
    parser.add_argument("--pdf", default=DEFAULT_PDF_PATH, help="PDF 行程单路径（默认 history.pdf）")
    parser.add_argument("--db", default=DEFAULT_DB_NAME, help=f"SQLite 输出路径（默认 {DEFAULT_DB_NAME}）")
    parser.add_argument("--csv", default=None, help="可选：额外导出 CSV 文件路径方便查看")
    args = parser.parse_args()

    init_db(args.db)
    print(f"数据库初始化完成：{args.db}（表名：trips）")
    parse_pdf_and_insert(args.pdf, args.db, args.csv)


if __name__ == "__main__":
    main()
