"""レシートの文字（OCRの結果）から、家計簿に入れる情報を取り出す部品。

Streamlit に依存しません。使い方:
    from receipt_parse import parse_receipt
    p = parse_receipt(文字)
    p["date"]       日付（datetime.date）。見つからなければ None
    p["store"]      お店の名前の推定（分からなければ ""）
    p["total"]      合計金額（分からなければ 0）
    p["card"]       クレジットカードで払った額（無ければ 0）
    p["items"]      品目のリスト [{"品名": ..., "金額": ...}, ...]（値引きは直前の商品から差し引き済み）
    p["raw_items"]  値引きを別の行のままにした品目のリスト（値引きはマイナス）
    p["items_sum"]  品目の合計
    p["check"]      "ok"＝品目の合計と合計金額が一致 / "ng"＝一致しない / "none"＝確認できない

読み取りの癖（桁区切りのカンマがピリオドになる、数字が1つ落ちる）を吸収する工夫をしています。
品目の読み取りはコストコ形式（商品名の次の行に「コード 数量 単価 金額 税区分」）に合わせています。
それ以外のレシートでは、日付・お店・合計だけを取り出します。
"""
import datetime
import math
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
    (r"アンドブリッジ|&\s*BRIDGE", "アンドブリッジ"),
    (r"ニトリ", "ニトリ"),
    (r"マツモトキヨシ|マツキヨ", "マツモトキヨシ"),
    (r"ウエルシア", "ウエルシア"),
    (r"カインズ", "カインズ"),
    (r"ヨドバシ", "ヨドバシカメラ"),
    (r"ビックカメラ", "ビックカメラ"),
    (r"ヤマダ", "ヤマダ電機"),
]

# 品名からカテゴリを推定するルール（左：品名に含まれる文字／右：家計簿のカテゴリ）
#   ・上から順に調べて、最初に当てはまったものを使います（大文字小文字は区別しません）。
#   ・当てはまらないものは「ふだんのカテゴリ」になります。
#   ・「|」は「または」。よく買う物の名前を足していってください。
#   ・食べ物と間違えやすい言葉（ホットドッグ、ペットボトル、ラップサンド、ライトツナなど）は、あえて入れていません。
CATEGORY_RULES = [
    ("サプリ・市販薬", r"サプリ|ビタミン|PROBIOTIC|プロバイオ|ビオスリー|整腸|錠|カプセル|コラーゲン|ルテイン|グルコサミン|青汁"
                       r"|FISH ?OIL|フィッシュオイル|\bNM\b|ネイチャーメイド|NATURE ?MADE"
                       r"|ロキソニン|バファリン|パブロン|龍角散|目薬|軟膏|絆創膏|湿布|正露丸|胃腸薬|解熱|鎮痛|風邪薬|総合感冒"),
    ("ペット",         r"ドッグフード|キャットフード|猫砂|犬用|猫用|ペット(?!ボトル)|ちゅーる|チュール"),
    ("家電",           r"冷蔵庫|冷凍庫|洗濯機|乾燥機|掃除機|電子レンジ|オーブンレンジ|炊飯器|エアコン|テレビ|ドライヤー|ヒーター|ストーブ"
                       r"|扇風機|サーキュレーター|加湿器|除湿機|空気清浄|イヤホン|ヘッドホン|ヘッドフォン|スピーカー|モバイルバッテリー|充電器"
                       r"|USB|ケーブル|プリンター|パソコン|タブレット|カメラ|電気ケトル|トースター|コーヒーメーカー|ミキサー|ブレンダー"
                       r"|ホットプレート|シェーバー|マッサージ(?:機|器|チェア)"),
    ("日用品",         r"洗剤|柔軟剤|漂白|ハイター|ティッシュ|トイレット|ペーパータオル|キッチンペーパー|ペーパー|シャンプー|リンス|コンディショナー"
                       r"|ボディソープ|ハンドソープ|ハミガキ|歯磨|歯ブラシ|デンタル|フロス|洗顔|化粧水|乳液|日焼け止め|カミソリ|綿棒|コットン"
                       r"|おむつ|オムツ|ナプキン|マスク|(?<!チキン)ラップ(?!サンド)|サランラップ|クレラップ|ホイル|ゴミ袋|ポリ袋|保存袋|ジップ|ZIPLOC"
                       r"|スポンジ|電池|電球|除菌|消臭|芳香"
                       r"|ニット|プルオーバー|セーター|カーディガン|ブラウス|ワンピース|スカート|パーカー|ジーンズ|デニム|雑貨|ワイヤーフリー|ブラジャー|\bBRA\b|ショーツ|\bSHORTS\b|下着|靴下|\bSOCKS?\b|ソックス|インナー|パジャマ|タオル|\bTOWELS?\b|Tシャツ|\bPANTS\b|パンツ|手袋"),
    ("その他",         r"ギフト|商品券|ショップカード|SHOP ?CARD"),
]


def guess_category(name):
    """品名からカテゴリを推定する。当てはまらなければ None"""
    for cat, pattern in CATEGORY_RULES:
        if re.search(pattern, name or "", flags=re.IGNORECASE):
            return cat
    return None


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
    seen_total = False
    for line in lines:
        if "小計" not in line and re.search(r"合計(?!数)", line):
            seen_total = True
        m = _ITEM_LINE.match(line)
        if m and prev:
            rest = re.sub(r"(\d)[\.,]\s+(\d{3})(?!\d)", r"\1,\2", m.group(2))
            nums = [to_int(x) for x in _NUM.findall(rest)]
            nums = [n for n in nums if n > 0]
            if nums:
                amount = max(nums)
                if m.group(3):
                    amount = -amount
                items.append({"品名": _clean_name(prev), "金額": amount, "合計後": seen_total})
                prev = ""
                continue
        prev = line
    return items


# ------------------------------------------------------------
# 形C：商品名と金額が同じ行（「ニット ¥9,000」）で、値引きが「★割引(60%) -5,400」の形のレシート
# ------------------------------------------------------------
_C_PRICE = re.compile(r"^(?P<name>.*?[ぁ-んァ-ン一-龥A-Za-z].*?)\s*[¥￥]\s*(?P<amt>\d{1,3}(?:,\d{3})+|\d+)\s*$")
_C_DISC = re.compile(r"割引.*?-\s*(?P<amt>\d{1,3}(?:,\d{3})+|\d+)\s*$")
_C_SKIP = re.compile(
    r"小計|合計|税|対象|優待券|商品券|ギフト|クレジット|カード|お釣|お預|現金|ポイント|返品|電話|TEL|登録番号|利用|金額|お買|ご請求|領収|釣|預かり|値引|割引|クーポン"
)


def parse_items_c(lines):
    """「商品名 ¥金額」の行を品目とし、その後ろの「割引 -金額」の行を、直前の品目から差し引く"""
    items = []
    for line in lines:
        m = _C_DISC.search(line)
        if m and "割引" in line:
            if items:
                items[-1]["金額"] -= to_int(m.group("amt"))
            continue
        m = _C_PRICE.match(line)
        if m and not _C_SKIP.search(m.group("name")):
            items.append({"品名": _clean_name(m.group("name")), "金額": to_int(m.group("amt")), "合計後": False})
    return items


_VOUCHER = re.compile(
    r"^\s*(?:株主優待券|優待券|商品券|ギフト券|ギフトカード|図書カード|クオカード|QUOカード|お買物券)\s*[:：]?\s*[¥￥]?\s*(\d{1,3}(?:,\d{3})+|\d+)"
)
_TAX_EXTRA = re.compile(r"外税(?:額)?\s*[:：]?\s*[¥￥]\s*(\d{1,3}(?:,\d{3})+|\d+)")


def find_voucher(lines):
    """優待券・商品券などで払った額（支払いの行）の合計"""
    return sum(to_int(m.group(1)) for m in (_VOUCHER.match(l) for l in lines) if m)


def find_tax_extra(lines):
    """外税（品目の金額に含まれず、あとから加わる消費税）の合計。「外税対象額」の行は数えない"""
    return sum(to_int(m.group(1)) for m in (_TAX_EXTRA.search(l) for l in lines) if m)


def distribute(amounts, delta):
    """合計に delta（加える額。引くときはマイナス）を、各金額に比例して配り、合計がぴったり合うようにする"""
    total = sum(amounts)
    if not amounts or total <= 0 or delta == 0:
        return list(amounts)
    raw = [delta * a / total for a in amounts]
    base = [math.floor(r) for r in raw]
    rest = delta - sum(base)
    for i in sorted(range(len(amounts)), key=lambda i: raw[i] - base[i], reverse=True)[:rest]:
        base[i] += 1
    return [max(0, a + b) for a, b in zip(amounts, base)]


def merge_discounts(raw_items):
    """値引き（マイナスの行）を、直前の商品に差し引いて1行にまとめる。
    「合計」の後ろに出てくるマイナス行（ショップカードなど）は、商品の値引きではないので、そのまま残す。"""
    merged = []
    for it in raw_items:
        if it["金額"] < 0 and not it.get("合計後") and merged and not merged[-1].get("合計後") and merged[-1]["金額"] > 0:
            merged[-1] = dict(merged[-1], 金額=merged[-1]["金額"] + it["金額"])
        else:
            merged.append(dict(it))
    return [{"品名": m["品名"], "金額": m["金額"]} for m in merged]


def split_card_amount(card_amount, amounts):
    """1回の会計のカード利用額を、各行の金額に比例して振り分ける（合計は必ず一致）"""
    total = sum(amounts)
    result, remain = [], int(card_amount)
    for i, a in enumerate(amounts):
        if i == len(amounts) - 1:
            c = remain
        else:
            c = int(round(card_amount * a / total)) if total else 0
        c = max(0, min(c, a, remain))
        result.append(c)
        remain -= c
    return result


def group_by_category(rows, default_category):
    """品目の表（[{"登録する","品名","金額","カテゴリ"}, ...]）を、カテゴリごとにまとめる。
    「登録する」がオンの行だけが対象。カテゴリが空なら default_category。順番は最初に出た順。
    返り値: [{"カテゴリ", "金額", "品名リスト"}, ...]"""
    groups = {}
    for r in rows:
        if not r.get("登録する", True):
            continue
        cat = r.get("カテゴリ")
        if not isinstance(cat, str) or not cat:
            cat = default_category
        try:
            amount = int(r.get("金額") or 0)
        except (TypeError, ValueError):
            amount = 0
        g = groups.setdefault(cat, {"カテゴリ": cat, "金額": 0, "品名リスト": []})
        g["金額"] += amount
        g["品名リスト"].append(str(r.get("品名") or ""))
    return list(groups.values())


# ------------------------------------------------------------
# まとめ
# ------------------------------------------------------------
def parse_receipt(text):
    text = text or ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    total = find_total(lines)
    tax_extra = find_tax_extra(lines)
    voucher = find_voucher(lines)
    expected = (total - tax_extra) if (total and tax_extra) else total      # 外税のときは、品目の合計＝合計−外税

    raw_a = parse_items(lines)                      # コストコ型（商品名の次の行に金額）
    raw_c = parse_items_c(lines)                    # 商品名と金額が同じ行の型
    cands = [("A", raw_a, merge_discounts(raw_a)), ("C", raw_c, list(raw_c))]
    matched = [c for c in cands if c[1] and total and sum(i["金額"] for i in c[1]) == expected]
    form, raw_items, items = matched[0] if matched else max(cands, key=lambda c: len(c[1]))

    items_sum = sum(i["金額"] for i in raw_items)
    if raw_items and total:
        check = "ok" if items_sum == expected else "ng"
    else:
        check = "none"
    return {
        "date": find_date(text),
        "store": guess_store(text),
        "total": total,
        "card": find_card(lines),
        "items": [{"品名": i["品名"], "金額": i["金額"]} for i in items],   # 値引きを商品に差し引いた品目
        "raw_items": raw_items,                   # 値引きを別の行のままにした品目（参考）
        "items_sum": items_sum,
        "check": check,
        "tax_extra": tax_extra,                   # 外税（あとから加わる消費税）
        "voucher": voucher,                       # 優待券・商品券で払った額
        "expected": expected,                     # 品目の合計がこの額になるはず
        "form": form,
    }
