"""レシートの文字（OCRの結果）から、家計簿に入れる情報を取り出す部品。

Streamlit に依存しません。使い方:
    from receipt_parse import parse_receipt
    p = parse_receipt(文字)
    p["date"]       日付（datetime.date）。見つからなければ None
    p["store"]      お店の名前の推定（分からなければ ""）
    p["total"]      合計金額（分からなければ 0）
    p["card"]       クレジットカードで払った額（無ければ 0）
    p["items"]      品目のリスト [{"品名": ..., "金額": ...}, ...]（値引きはマイナス）
    p["items_sum"]  品目の合計
    p["check"]      "ok"＝品目の合計と合計金額が一致 / "ng"＝一致しない / "none"＝確認できない

読み取りの癖（桁区切りのカンマがピリオドになる、数字が1つ落ちる）を吸収する工夫をしています。
品目の読み取りはコストコ形式（商品名の次の行に「コード 数量 単価 金額 税区分」）に合わせています。
それ以外のレシートでは、日付・お店・合計だけを取り出します。
"""
import datetime
import re

# お店の名前の推定用（左：レシートに出てくる文字（大文字小文字は区別しない）／右：家計簿に入れる名前）
# 自分がよく行くお店を、ここに足していってください。
STORE_KEYWORDS = [
    (r"COSTCO|コストコ", "コストコ"),
    (r"セブン[-ー]?イレブン|SEVEN[- ]?ELEVEN", "セブン-イレブン"),
    (r"ファミリーマート|FamilyMart", "ファミリーマート"),
    (r"ローソン|LAWSON", "ローソン"),
    (r"イオン|AEON", "イオン"),
    (r"ドン・?キホーテ", "ドン・キホーテ"),
    (r"ダイソー|DAISO", "ダイソー"),
    (r"ニトリ", "ニトリ"),
    (r"マツモトキヨシ|マツキヨ", "マツモトキヨシ"),
    (r"ウエルシア", "ウエルシア"),
    (r"カインズ", "カインズ"),
    (r"ヨドバシ", "ヨドバシカメラ"),
    (r"ビックカメラ", "ビックカメラ"),
    (r"ヤマダ", "ヤマダ電機"),
]

_NUM = re.compile(r"\d{1,3}(?:[,\.]\d{3})+|\d+")      # 1,298 / 1.298（誤読）/ 298
_ITEM_LINE = re.compile(r"^\s*(\d{4,8})[_\s]+(.*?)\s*(-)?\s*([A-Za-z])\s*$")


def to_int(s):
    """「24,049円」「19.224」「2. 139」のような文字から、数字だけを集めて整数にする"""
    digits = re.sub(r"\D", "", s or "")
    return int(digits) if digits else 0


def _first_amount(s):
    """文字列の中の最初の金額（整数）。無ければ 0"""
    s = re.sub(r"(\d)[\.,]\s+(\d{3})(?!\d)", r"\1,\2", s)        # 「2. 139」→「2,139」
    m = _NUM.search(s)
    return to_int(m.group()) if m else 0


# ------------------------------------------------------------
# 日付
# ------------------------------------------------------------
def find_date(text):
    """文字の中から日付を探す（月/日/年、年/月/日、令和）。いちばん先に出てくる、未来でない日付を返す"""
    limit = datetime.date.today() + datetime.timedelta(days=1)
    found = []

    def add(pos, y, m, d):
        try:
            dt = datetime.date(y, m, d)
        except ValueError:
            return
        if dt <= limit:
            found.append((pos, dt))

    for m in re.finditer(r"(?<!\d)(\d{1,2})/(\d{1,2})/(20\d{2})(?!\d)", text):      # 10/31/2026（コストコ）
        add(m.start(), int(m.group(3)), int(m.group(1)), int(m.group(2)))
    for m in re.finditer(r"(20\d{2})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})", text):
        add(m.start(), int(m.group(1)), int(m.group(2)), int(m.group(3)))
    for m in re.finditer(r"(?:令和|令)\s*(元|\d{1,2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text):
        y = 1 if m.group(1) == "元" else int(m.group(1))
        add(m.start(), 2018 + y, int(m.group(2)), int(m.group(3)))
    if not found:
        return None
    found.sort(key=lambda x: x[0])
    return found[0][1]


# ------------------------------------------------------------
# お店・金額
# ------------------------------------------------------------
def guess_store(text):
    for pattern, name in STORE_KEYWORDS:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return name
    return ""


def find_total(lines):
    """合計金額。「合計」の行のうち、最後のもの（値引き後の額）を使う。「小計」「合計数」は除く"""
    groups = [
        [r"合計\s*[:：]?"],
        [r"お会計", r"お買上", r"ご請求", r"請求額", r"領収金額"],
    ]
    for keys in groups:
        hit = 0
        for line in lines:
            if "小計" in line:
                continue
            for k in keys:
                m = re.search(k, line)
                if m:
                    amt = _first_amount(line[m.end():])
                    if amt:
                        hit = amt
        if hit:
            return hit
    return 0


def find_card(lines):
    """クレジットカードで払った額。行の先頭が「クレジット…」の行だけを見る（「グローバルカード…」などは除く）"""
    for line in lines:
        m = re.match(r"^\s*クレジ\S{0,6}\s*[:：]?\s*(?:\\|¥)?\s*(.*)$", line)
        if m:
            amt = _first_amount(m.group(1))
            if amt:
                return amt
    return 0


# ------------------------------------------------------------
# 品目（コストコ形式）
# ------------------------------------------------------------
def _clean_name(s):
    s = re.sub(r"^[※\*＊・\s]+", "", s)
    s = re.sub(r"\s+[\d,]+\.$", "", s)           # 末尾の「1,278.」のようなごみ
    return s.strip()


def parse_items(lines):
    """「商品名」の次の行が「コード 数量 単価 金額 税区分」の形式の品目を取り出す。値引き（金額の後ろに-）はマイナス。
    金額は、行の中の数字のうち最大のものを使う（桁区切りの誤読で、どちらかの欄が欠けても拾えるように）。"""
    items = []
    prev = ""
    for line in lines:
        m = _ITEM_LINE.match(line)
        if m and prev:
            rest = re.sub(r"(\d)[\.,]\s+(\d{3})(?!\d)", r"\1,\2", m.group(2))
            nums = [to_int(x) for x in _NUM.findall(rest)]
            nums = [n for n in nums if n > 0]
            if nums:
                amount = max(nums)
                if m.group(3):
                    amount = -amount
                items.append({"品名": _clean_name(prev), "金額": amount})
                prev = ""
                continue
        prev = line
    return items


# ------------------------------------------------------------
# まとめ
# ------------------------------------------------------------
def parse_receipt(text):
    text = text or ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    total = find_total(lines)
    items = parse_items(lines)
    items_sum = sum(i["金額"] for i in items)
    if items and total:
        check = "ok" if items_sum == total else "ng"
    else:
        check = "none"
    return {
        "date": find_date(text),
        "store": guess_store(text),
        "total": total,
        "card": find_card(lines),
        "items": items,
        "items_sum": items_sum,
        "check": check,
    }
