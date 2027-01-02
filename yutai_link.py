"""家計簿アプリから、優待アプリ（pages/1_yutai.py）の「優待の使用」を読み書きするための部品。

Streamlit に依存しません。優待アプリと同じ規則（優待明細のJSON・要約の列・メモの履歴の書き方）で
更新するため、優待アプリ側のコードを変えたときは、このファイルの「優待アプリと同じ規則」の部分も
合わせて直してください。

使い方（家計簿アプリ側）:
    import yutai_link
    items = yutai_link.list_usable(creds_info, YUTAI_SPREADSHEET_ID)      # 使える優待の一覧
    yutai_link.apply_usage(creds_info, YUTAI_SPREADSHEET_ID, "12", 0, 2, note="家計簿：外食")
        # ↑ ID=12 の優待①を2（枚・円など）使った、として更新する（used=None なら「全部使った」）

前提: 優待のスプレッドシートを、家計簿のサービスアカウントに「編集者」で共有しておくこと。
優待アプリと同じく、スプレッドシートの一番左のタブを使います。
"""
import json
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

# ==========================================
# 優待アプリと同じ規則（pages/1_yutai.py・common.py と同じにそろえてある）
# ==========================================
COLUMNS = [
    "ID", "銘柄コード", "銘柄名", "名義", "優待内容",
    "カテゴリ", "数量/金額", "権利確定月", "到着日",
    "有効期限", "ステータス", "メモ", "優待明細",
]
STATUS_LIST = ["未到着", "保有中（未使用）", "利用手続き中", "一部利用", "利用完了", "期限切れ"]
DONE_STATUSES = ("利用完了", "期限切れ")
ACTIVE_PRIORITY = ["利用手続き中", "一部利用", "保有中（未使用）", "未到着"]
CATEGORIES = ["飲食・お食事券", "買い物・割引券", "QUOカード・金券", "カタログギフト", "自社商品", "その他"]
CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
BEN_KEYS = ["内容", "カテゴリ", "数量", "単位", "有効期限", "ステータス"]
# 使用を記録したときに、書き換える列
UPDATE_COLUMNS = ["優待内容", "カテゴリ", "数量/金額", "有効期限", "ステータス", "メモ", "優待明細"]


def today_jst():
    return datetime.now(ZoneInfo("Asia/Tokyo")).date()


def parse_date(value):
    s = str(value).strip()
    if not s:
        return None
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def num_to_str(n):
    if n is None:
        return ""
    n = float(n)
    return str(int(n)) if n.is_integer() else str(round(n, 6))


def to_float(s):
    try:
        return float(str(s).replace(",", ""))
    except ValueError:
        return None


def fmt_amount(num_str, unit=""):
    if str(num_str).strip() == "":
        return "未入力"
    n = to_float(num_str)
    if n is None:
        return f"{num_str}{unit}"
    body = f"{int(n):,}" if n.is_integer() else f"{n:,g}"
    return f"{body}{unit}"


_LEGACY = re.compile(r"^\s*([0-9][0-9,]*(?:\.[0-9]+)?)\s*([^\d\s]*?)\s*分?\s*$")


def legacy_to_benefit(row):
    raw = str(row.get("数量/金額", "") or "").strip()
    num, unit, extra = "", "", ""
    m = _LEGACY.match(raw)
    if m:
        num = num_to_str(float(m.group(1).replace(",", "")))
        unit = m.group(2)
    elif raw:
        extra = raw
    content = str(row.get("優待内容", "") or "")
    if extra:
        content = f"{content}（{extra}）" if content else extra
    return {
        "内容": content,
        "カテゴリ": str(row.get("カテゴリ", "") or "") or CATEGORIES[-1],
        "数量": num,
        "単位": unit,
        "有効期限": str(row.get("有効期限", "") or ""),
        "ステータス": str(row.get("ステータス", "") or "") or "保有中（未使用）",
    }


def _blank_benefit():
    return {"内容": "", "カテゴリ": CATEGORIES[0], "数量": "", "単位": "円",
            "有効期限": "", "ステータス": STATUS_LIST[0]}


def _normalize_benefit(b):
    base = _blank_benefit()
    out = {k: str(b.get(k, base[k]) if b.get(k) is not None else "") for k in BEN_KEYS}
    if not out["ステータス"]:
        out["ステータス"] = "保有中（未使用）"
    return out


def get_benefits(row):
    raw = str(row.get("優待明細", "") or "").strip()
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                items = [_normalize_benefit(b) for b in data if isinstance(b, dict)]
                if items:
                    return items
        except json.JSONDecodeError:
            pass
    return [legacy_to_benefit(row)]


def is_active(b):
    return b["ステータス"] not in DONE_STATUSES


def next_expiry(bs):
    active = [parse_date(b["有効期限"]) for b in bs if is_active(b)]
    active = [e for e in active if e]
    if active:
        return min(active)
    allx = [parse_date(b["有効期限"]) for b in bs]
    allx = [e for e in allx if e]
    return max(allx) if allx else None


def summarize(bs):
    multi = len(bs) > 1
    contents = [(CIRCLED[i] if multi else "") + b["内容"] for i, b in enumerate(bs)]
    amounts = [fmt_amount(b["数量"], b["単位"]) for b in bs if b["数量"] != ""]
    cats = list(dict.fromkeys(b["カテゴリ"] for b in bs if b["カテゴリ"]))
    active = [b for b in bs if is_active(b)]
    if active:
        present = {b["ステータス"] for b in active}
        status = next((s for s in ACTIVE_PRIORITY if s in present), active[0]["ステータス"])
    else:
        status = "利用完了" if any(b["ステータス"] == "利用完了" for b in bs) else "期限切れ"
    exp = next_expiry(bs)
    return {
        "優待内容": " / ".join(contents),
        "カテゴリ": "・".join(cats),
        "数量/金額": " / ".join(amounts),
        "有効期限": str(exp) if exp else "",
        "ステータス": status,
    }


def ben_title(bs, i):
    return f"優待{CIRCLED[i]}（{bs[i]['内容'] or '内容未入力'}）"


def arrival_tag(r):
    return f" ・{r['到着日']}到着" if r.get("到着日") else ""


# ==========================================
# 使用の計算（優待アプリの record_usage と同じ結果になる）
# ==========================================
def compute_usage(row, bi, used, today=None, note=""):
    """1行（辞書）の、bi番目の優待を、used だけ使った場合の、書き換え後の値を返す。
    used が None のときは「全部使った」。
    戻り値: (書き換える列の辞書, 履歴の文, 使用前の残り, 使用後の残り, 使用後のステータス)"""
    today = today or today_jst()
    bs = get_benefits(row)
    if bi >= len(bs):
        raise ValueError("対象の優待が見つかりません。優待アプリで編集された可能性があります。選び直してください。")
    b = bs[bi]
    title = ben_title(bs, bi)
    old_txt = fmt_amount(b["数量"], b["単位"])
    cur = to_float(b["数量"]) if b["数量"] != "" else None

    if used is None:
        new_num = None
    else:
        if cur is None:
            raise ValueError("この優待は数量が未入力のため、使った量を引けません。"
                             "「全部使った」を選ぶか、優待アプリで数量を入力してください。")
        if used <= 0:
            raise ValueError("使った量が0です。")
        if used > cur + 1e-9:
            raise ValueError(f"残り（{old_txt}）より多くは使えません。")
        new_num = round(cur - used, 6)

    if new_num is None or new_num <= 0:
        if b["数量"] != "":
            b["数量"] = "0"
        b["ステータス"] = "利用完了"
        log = f"{today} {title}: 全部使用（残り {old_txt} → 利用完了）"
    else:
        b["数量"] = num_to_str(new_num)
        b["ステータス"] = "一部利用"
        log = f"{today} {title}: 残り {old_txt} → {fmt_amount(b['数量'], b['単位'])}"
    if note:
        log += f"（{note}）"

    memo = str(row.get("メモ", "") or "").rstrip()
    fields = {
        "優待明細": json.dumps(bs, ensure_ascii=False),
        **summarize(bs),
        "メモ": (memo + "\n" if memo else "") + "[使用] " + log,
    }
    return fields, log, old_txt, fmt_amount(b["数量"], b["単位"]), b["ステータス"]


def usable_options(rows, today=None):
    """優待アプリの「使用を記録」タブと同じ条件・並び順で、使える優待の一覧を作る。"""
    options = []
    for r in rows:
        bs = get_benefits(r)
        for i, b in enumerate(bs):
            if b["ステータス"] == "未到着" or not is_active(b):
                continue
            gift = b["内容"][:15] + ("…" if len(b["内容"]) > 15 else "")
            mark = CIRCLED[i] if len(bs) > 1 else ""
            remain = fmt_amount(b["数量"], b["単位"])
            label = (
                f"{r['銘柄名']} {mark}{gift}｜残り {remain}"
                f"｜期限 {b['有効期限'] or 'なし'}｜{r['名義']}{arrival_tag(r)}"
            )
            options.append({
                "key": f"{r['ID']}|{i}", "id": r["ID"], "bi": i, "label": label,
                "owner": r["名義"], "name": f"{r['銘柄名']} {mark}{gift}".strip(),
                "unit": b["単位"], "remaining": to_float(b["数量"]) if b["数量"] != "" else None,
                "remaining_text": remain, "expiry": parse_date(b["有効期限"]) or date.max,
            })
    options.sort(key=lambda o: o["expiry"])
    return options


# ==========================================
# スプレッドシートの読み書き（gspread）
# ==========================================
def _col_letter(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _open_first_sheet(creds_info, spreadsheet_id):
    import gspread

    gc = gspread.service_account_from_dict(creds_info)
    return gc.open_by_key(spreadsheet_id).get_worksheet(0)      # 優待アプリと同じ、一番左のタブ


def _iso_date(v):
    """シートに表示された日付（2027/02/28・2027年2月28日・2027-02-28 など）を、2027-02-28 の形にそろえる。
    優待アプリは、日付を 2027-02-28 の形で読むため。日付でなければ、そのまま返す。"""
    s = str(v).strip()
    m = re.match(r"^(\d{4})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})", s)
    if not m:
        return s
    try:
        return str(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    except ValueError:
        return s


def _read_rows(ws):
    """（見出しのリスト, 行の辞書のリスト）。各行には、シート上の行番号 _row を付ける。"""
    values = ws.get_all_values()
    if not values:
        return [], []
    header = [str(h).strip() for h in values[0]]
    rows = []
    for n, r in enumerate(values[1:], start=2):
        d = {c: "" for c in COLUMNS}
        for h, v in zip(header, r):
            if h in d:
                d[h] = v
        d["ID"] = re.sub(r"\.0$", "", str(d["ID"]).strip())
        d["有効期限"] = _iso_date(d["有効期限"])
        d["到着日"] = _iso_date(d["到着日"])
        if all(str(v).strip() == "" for v in d.values()):
            continue
        d["_row"] = n
        rows.append(d)
    return header, rows


def list_usable(creds_info, spreadsheet_id):
    """使える優待（未到着・利用完了・期限切れを除く）を、期限が近い順に返す。"""
    ws = _open_first_sheet(creds_info, spreadsheet_id)
    _, rows = _read_rows(ws)
    return usable_options(rows)


def apply_usage(creds_info, spreadsheet_id, item_id, bi, used, note=""):
    """優待（ID・bi番目）を used だけ使った、として優待のスプレッドシートを更新する。
    used が None のときは「全部使った」。更新する直前に、最新のデータを読み直す。
    戻り値: (履歴の文, 使用前の残り, 使用後の残り, 使用後のステータス)"""
    ws = _open_first_sheet(creds_info, spreadsheet_id)
    header, rows = _read_rows(ws)
    row = next((r for r in rows if r["ID"] == str(item_id)), None)
    if row is None:
        raise ValueError("対象のデータが見つかりません（優待アプリで削除された可能性があります）。")
    for c in UPDATE_COLUMNS:
        if c not in header:
            raise ValueError(f"優待のスプレッドシートに「{c}」の列がありません。見出しを確認してください。")

    fields, log, old_txt, new_txt, status = compute_usage(row, bi, used, note=note)
    data = [
        {"range": f"{_col_letter(header.index(c) + 1)}{row['_row']}", "values": [[fields[c]]]}
        for c in UPDATE_COLUMNS
    ]
    ws.batch_update(data, value_input_option="USER_ENTERED")    # 優待アプリの保存と同じ入力方式
    return log, old_txt, new_txt, status
