"""品名とカテゴリの「記憶」。

受付箱の品目の表で、カテゴリを直して登録したときに、その品名とカテゴリを
家計簿のスプレッドシートの「カテゴリ辞書」シートに記録し、次回からの判定に使います。
Streamlit に依存しません（認証情報とスプレッドシートのIDは、呼び出す側から渡します）。

    from category_memory import load_memory, lookup, learn
    mem = load_memory(creds_info, book_id)       # {キー: カテゴリ}
    cat = lookup(mem, "ビオスリーHI 錠540T")      # 覚えていれば カテゴリ、なければ None
    learn(creds_info, book_id, [("ビオスリーHI 錠540T", "サプリ・市販薬")])

「カテゴリ辞書」シートの列：キー（品名をそろえたもの）／品名／カテゴリ／更新日時
間違って覚えたものは、このシートの行を削除すれば忘れます。
"""
import datetime
import difflib
import re
import unicodedata

SHEET_NAME = "カテゴリ辞書"
HEADERS = ["キー", "品名", "カテゴリ", "更新日時"]
FUZZY_CUTOFF = 0.85          # 似ている品名を同じ物とみなす基準（1.0＝完全一致）
JST = datetime.timezone(datetime.timedelta(hours=9))


def norm_key(name):
    """品名を比べやすい形にそろえる（全角半角・大文字小文字・空白・記号を無視）"""
    s = unicodedata.normalize("NFKC", str(name or "")).upper()
    return re.sub(r"[^0-9A-Zぁ-んァ-ヶー一-龥]", "", s)


def lookup(memory, name):
    """覚えているカテゴリを返す。完全に同じ品名を優先し、なければ似た品名を探す。無ければ None"""
    key = norm_key(name)
    if not key or not memory:
        return None
    if key in memory:
        return memory[key]
    near = difflib.get_close_matches(key, list(memory.keys()), n=1, cutoff=FUZZY_CUTOFF)
    return memory[near[0]] if near else None


def _worksheet(creds_info, book_id, create=False):
    import gspread

    gc = gspread.service_account_from_dict(dict(creds_info))
    book = gc.open_by_key(book_id)
    try:
        return book.worksheet(SHEET_NAME)
    except gspread.WorksheetNotFound:
        if not create:
            return None
        ws = book.add_worksheet(SHEET_NAME, rows=500, cols=len(HEADERS))
        ws.append_row(HEADERS)
        return ws


def load_memory(creds_info, book_id):
    """覚えているものを {キー: カテゴリ} で返す。シートがまだ無ければ空"""
    ws = _worksheet(creds_info, book_id)
    if ws is None:
        return {}
    memory = {}
    for row in ws.get_all_values()[1:]:
        row = (list(row) + ["", "", "", ""])[:4]
        if row[0] and row[2]:
            memory[row[0]] = row[2]
    return memory


def learn(creds_info, book_id, pairs):
    """[(品名, カテゴリ), ...] を覚える。同じ品名は上書きする。シートが無ければ作る。
    （新しく覚えた件数, 更新した件数）を返す"""
    ws = _worksheet(creds_info, book_id, create=True)
    values = ws.get_all_values()
    index = {}
    for i, row in enumerate(values):
        if i > 0 and row and row[0]:
            index[row[0]] = i + 1                 # 行番号（1から数える）
    next_row = len(values) + 1
    now = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M:%S")
    n_new = n_upd = 0
    for name, category in pairs:
        key = norm_key(name)
        if not key or not category:
            continue
        if key in index:
            ws.update_cell(index[key], 3, category)
            ws.update_cell(index[key], 4, now)
            n_upd += 1
        else:
            ws.append_row([key, str(name), category, now], value_input_option="RAW")
            index[key] = next_row
            next_row += 1
            n_new += 1
    return n_new, n_upd
