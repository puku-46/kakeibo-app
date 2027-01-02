import datetime
import hmac
from pathlib import Path
 
import altair as alt
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

import json 
#from inbox_tab import render_inbox_tab
try:
    from inbox_tab import render_inbox_tab
    _INBOX_ERROR = ""
except Exception:
    import traceback
    render_inbox_tab = None
    _INBOX_ERROR = traceback.format_exc()
 
st.set_page_config(page_title="手軽な家計簿アプリ", page_icon="💰")
 
# ==========================================
# 設定
# ==========================================
# ローカル実行用のCSV（Googleスプレッドシートを設定していない場合だけ使います）
DATA_FILE = Path(__file__).parent / "kakeibo.csv"
MEMBERS_FILE = Path(__file__).parent / "members.csv"
 
# スプレッドシート内のシート名
DATA_SHEET = "家計簿"
MEMBERS_SHEET = "入力者"
 
# ★「品名」を末尾に追加（家電などの買い替え時期を見るため）
COLUMNS = ["日付", "カテゴリ", "店名", "金額", "カード利用額", "入力者", "購入場所", "メモ", "品名", "優待名", "優待使用量", "優待単位", "優待連携"]
MEMBER_COLUMNS = ["名前"]
NUM_COLS = ["金額", "カード利用額", "優待使用量"]
TEXT_COLS = ["カテゴリ", "店名", "入力者", "購入場所", "メモ", "品名", "優待名", "優待単位", "優待連携"]
 
# ★「家電」を追加
CATEGORIES = [
    "食費", "外食", "ペット", "日用品", "サプリ・市販薬",
    "家電", "スマホ代", "ネット・通信", "交通費", "光熱費", "その他",
]
BUDGET_CATEGORIES = ["食費", "外食", "日用品", "ペット", "医療費"]
BUDGET_OPTIONS = [0, 5000, 10000, 20000, 30000, 40000, 50000, 70000, 100000, 150000]

# ★ 買い替えサイクルの「目安年数」（購入が1回だけの品名に使います。お好みで書き換えてください）
LIFESPAN_GUIDE = {
    "エアコン": 10,
    "冷蔵庫": 10,
    "洗濯機": 8,
    "テレビ": 10,
    "電子レンジ": 8,
    "掃除機": 7,
    "炊飯器": 6,
}
 
 
# ==========================================
# パスワード（任意）
#   Secrets に APP_PASSWORD を設定したときだけ、入力を求めます。
# ==========================================
MAX_FAILS = 10        # この回数を超えて間違えると、しばらく入力できなくなる
WINDOW_SEC = 600      # 上の回数を数える期間（秒）
 
 
@st.cache_resource
def _login_failures():
    return []         # 失敗した時刻のリスト（アプリを開いている全員で共有）
 
 
def check_password():
    try:
        password = st.secrets.get("APP_PASSWORD")
    except Exception:
        password = None
 
    if not password:
        # スプレッドシートにつないでいるのにパスワードが無い＝設定漏れ。表示しない。
        if use_sheets():
            st.error("パスワード（APP_PASSWORD）が設定されていないため、表示できません。Secrets に設定してください。")
            return False
        return True                       # ローカルのCSV実行では、パスワードなしで使える
    if st.session_state.get("authed"):
        return True
 
    now = datetime.datetime.now().timestamp()
    fails = _login_failures()
    fails[:] = [t for t in fails if now - t < WINDOW_SEC]
    if len(fails) >= MAX_FAILS:
        st.error("パスワードの入力失敗が続いたため、しばらく入力できません。10分ほど待ってからお試しください。")
        return False
 
    entered = st.text_input("パスワード", type="password")
    if entered:
        if hmac.compare_digest(entered.encode("utf-8"), str(password).encode("utf-8")):
            st.session_state["authed"] = True
            st.rerun()
        else:
            fails.append(now)
            st.error("パスワードが違います。")
    return False
 
 
# ==========================================
# データの整形（保存先に関係なく共通）
# ==========================================
def normalize(df):
    """列・型をそろえる。旧形式（現金/カード/金券/電子マネー列あり）のCSVも新形式に変換する。"""
    df = df.copy()
    if "カード" in df.columns and "カード利用額" not in df.columns:
        df = df.rename(columns={"カード": "カード利用額"})
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = "" if c in TEXT_COLS else 0
    df = df[COLUMNS].copy()
    df["日付"] = pd.to_datetime(df["日付"], errors="coerce", format="mixed")
    df = df.dropna(subset=["日付"])          # 日付が不正な行は除く
    for c in NUM_COLS:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)
    for c in TEXT_COLS:
        df[c] = df[c].fillna("").astype(str)
    return df.reset_index(drop=True)
 
 
def add_year_month(df):
    df = df.copy()
    df["年月"] = df["日付"].dt.strftime("%Y年%m月")
    return df
 
 
def rows_to_df(values, headers):
    """シートの値（文字列の2次元リスト・1行目は見出し）をDataFrameにする。列数が不ぞろいでも崩れない。"""
    if not values:
        return pd.DataFrame(columns=headers)
    header = [str(h).strip() for h in values[0]]
    body = [(list(r) + [""] * len(header))[: len(header)] for r in values[1:]]
    return pd.DataFrame(body, columns=header)
 
 
def df_to_rows(df, headers):
    """DataFrameを、シートに書き込める2次元リスト（1行目は見出し）にする。"""
    d = df.reindex(columns=headers)
    d = d.astype(object).where(d.notna(), "")
    return [list(headers)] + d.values.tolist()
 
 
def ensure_header(ws, headers):
    """シートの1行目が headers と違えば、列をそろえて書き直す（初回作成や、列を増やしたあとの移行用）。"""
    values = ws.get_all_values()
    if not values:
        ws.update(range_name="A1", values=[list(headers)])
        return
    if [str(h).strip() for h in values[0]] != list(headers):
        df = rows_to_df(values, headers)
        ws.clear()
        ws.update(range_name="A1", values=df_to_rows(df, headers))
 
 
def to_csv_bytes(df):
    """Excelで文字化けしないCSV（BOM付きUTF-8）のバイト列にする。"""
    out = df.copy()
    if "日付" in out.columns and pd.api.types.is_datetime64_any_dtype(out["日付"]):
        out["日付"] = out["日付"].dt.strftime("%Y-%m-%d")
    return ("\ufeff" + out.to_csv(index=False)).encode("utf-8")
 
 
# ==========================================
# 保存先（Googleスプレッドシート / ローカルCSV）
#   Secrets に gcp_service_account と SPREADSHEET_ID があればスプレッドシート、
#   なければローカルCSVを使います。
# ==========================================

def use_sheets():
    try:
        # Secretsの中に "gspread" と "SPREADSHEET_ID" が両方あればスプレッドシートを使用
        return "gspread" in st.secrets and "SPREADSHEET_ID" in st.secrets
    except Exception:
        return False


@st.cache_resource
def get_spreadsheet():
    import gspread

    # 1. 埋め込んだJSON文字列をPythonの辞書型に変換
    secret_credentials = json.loads(st.secrets["gspread"]["json_secrets"])

    # 2. 辞書型データを使って認証
    gc = gspread.service_account_from_dict(secret_credentials)

    # 3. 指定されたIDのスプレッドシートを開く
    return gc.open_by_key(st.secrets["SPREADSHEET_ID"])
 
 
@st.cache_resource
def get_worksheet(name, headers):
    import gspread
 
    sh = get_spreadsheet()
    try:
        ws = sh.worksheet(name)
    except gspread.WorksheetNotFound:
        ws = sh.add_worksheet(title=name, rows=1000, cols=max(10, len(headers)))
    ensure_header(ws, list(headers))
    return ws
 
 
def _read(name, path, headers):
    """保存先から、文字列のDataFrameとして読む"""
    if use_sheets():
        return rows_to_df(get_worksheet(name, tuple(headers)).get_all_values(), headers)
    if not Path(path).exists():
        return pd.DataFrame(columns=headers)
    for enc in ("utf_8_sig", "utf-8"):
        try:
            return pd.read_csv(path, encoding=enc, dtype=str, keep_default_na=False)
        except UnicodeDecodeError:
            continue
        except pd.errors.EmptyDataError:
            break
    return pd.DataFrame(columns=headers)
 
 
def _write(name, path, headers, df):
    """保存先の内容を、dfで全部置き換える"""
    if use_sheets():
        ws = get_worksheet(name, tuple(headers))
        ws.clear()
        ws.update(range_name="A1", values=df_to_rows(df, headers))
    else:
        df.reindex(columns=headers).to_csv(path, index=False, encoding="utf_8_sig")
 
 
@st.cache_data(ttl=20, show_spinner=False)
def load_data():
    return normalize(_read(DATA_SHEET, DATA_FILE, COLUMNS))
 
 
def read_fresh():
    """キャッシュを使わず、保存先から最新を読む（保存の直前に使う）"""
    return normalize(_read(DATA_SHEET, DATA_FILE, COLUMNS))
 
 
def save_data(df):
    out = df[COLUMNS].copy()
    out["日付"] = pd.to_datetime(out["日付"]).dt.strftime("%Y-%m-%d")
    _write(DATA_SHEET, DATA_FILE, COLUMNS, out)
    st.cache_data.clear()
 
 
def append_records(records):
    """複数件をまとめて追加する（ほかの人が同時に入力しても、上書きで消えにくい）"""
    if use_sheets():
        ws = get_worksheet(DATA_SHEET, tuple(COLUMNS))
        ws.append_rows([[r[c] for c in COLUMNS] for r in records], value_input_option="RAW")
    else:
        df = read_fresh()
        df["日付"] = df["日付"].dt.strftime("%Y-%m-%d")
        df = pd.concat([df, pd.DataFrame(records)], ignore_index=True)
        _write(DATA_SHEET, DATA_FILE, COLUMNS, df)
    st.cache_data.clear()
 
 
@st.cache_data(ttl=20, show_spinner=False)
def load_members():
    df = _read(MEMBERS_SHEET, MEMBERS_FILE, MEMBER_COLUMNS)
    names = [str(n).strip() for n in df["名前"] if str(n).strip()]
    return list(dict.fromkeys(names))          # 重複を除き、順番は保つ
 
 
def save_members(names):
    _write(MEMBERS_SHEET, MEMBERS_FILE, MEMBER_COLUMNS, pd.DataFrame({"名前": names}))
    st.cache_data.clear()
 
 
# ==========================================
# 補助関数
# ==========================================
def pie_chart(series, label):
    data = series[series > 0].reset_index()
    data.columns = [label, "金額"]
    return alt.Chart(data).mark_arc().encode(
        theta=alt.Theta("金額:Q"),
        color=alt.Color(f"{label}:N"),
        tooltip=[label, "金額"],
    )
 
 
def bar_chart(series, label, sort_desc=True):
    data = series.reset_index()
    data.columns = [label, "金額"]
    return alt.Chart(data).mark_bar().encode(
        x=alt.X(f"{label}:N", sort="-y" if sort_desc else None),
        y=alt.Y("金額:Q"),
        tooltip=[label, "金額"],
    )
 
 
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


def build_replacement_table(df_all):
    """品名ごとに、購入回数・平均間隔・次回の買い替え予測をまとめる"""
    today = pd.Timestamp(datetime.date.today())
    items = df_all[df_all["品名"] != ""].sort_values("日付")
    rows = []
    for name, g in items.groupby("品名"):
        dates = list(g["日付"])
        last = dates[-1]
        last_price = int(g.iloc[-1]["金額"])
        interval, basis = None, "—"
        if len(dates) >= 2:
            interval = (dates[-1] - dates[0]).days / 365.25 / (len(dates) - 1)
            basis = "実績"
        elif name in LIFESPAN_GUIDE:
            interval = float(LIFESPAN_GUIDE[name])
            basis = "目安"
        next_date, status = None, ""
        if interval:
            next_date = last + pd.Timedelta(days=int(interval * 365.25))
            if next_date < today:
                status = "⚠️ 予測時期を過ぎています"
            elif next_date < today + pd.Timedelta(days=365):
                status = "1年以内"
        rows.append({
            "品名": name,
            "購入回数": len(dates),
            "前回購入日": last.strftime("%Y-%m-%d"),
            "前回金額": last_price,
            "間隔(年)": round(interval, 1) if interval else None,
            "根拠": basis,
            "次回の予測": next_date.strftime("%Y年%m月") if next_date is not None else "—",
            "状態": status,
            "_next": next_date,
        })
    table = pd.DataFrame(rows)
    if table.empty:
        return table
    table["_sort"] = table["_next"].fillna(pd.Timestamp("2100-01-01"))
    return table.sort_values("_sort").drop(columns=["_sort"]).reset_index(drop=True)
 
 
def build_card_message(month, card_df):
    """カード利用額のLINE通知文を作る"""
    total = int(card_df["カード利用額"].sum())
    lines = [f"【{month} クレジットカード利用額】", f"合計: {total:,}円（{len(card_df)}件）"]
    if not card_df.empty:
        lines += ["", "■明細"]
        for _, r in card_df.iterrows():
            store = r["店名"] or "（店名なし）"
            lines.append(f"・{r['日付'].strftime('%m/%d')} {store} {int(r['カード利用額']):,}円")
    return "\n".join(lines)


def build_store_message(title, target_df, stores, with_detail):
    """選んだお店の集計のLINE通知文を作る"""
    lines = [f"【{title} お店別の支出】"]
    for s in stores:
        d = target_df[target_df["店名"] == s]
        total = int(d["金額"].sum())
        avg = round(total / len(d))
        lines.append(f"■{s}: {total:,}円（{len(d)}回・平均{avg:,}円）")
        if with_detail:
            for _, r in d.sort_values("日付").iterrows():
                lines.append(f"　・{r['日付'].strftime('%m/%d')} {int(r['金額']):,}円")
    return "\n".join(lines)
 
 
def send_line(text):
    """MakeのWebhook経由でLINEの家族グループに送る"""
    import requests

    try:
        url = st.secrets["MAKE_WEBHOOK_URL"]
    except Exception:
        return False, "MAKE_WEBHOOK_URL が Secrets に設定されていません。"
    try:
        r = requests.post(url, json={"text": text}, timeout=10)
    except requests.RequestException as e:
        return False, f"送信に失敗しました（{type(e).__name__}）"
    if r.ok:
        return True, "LINEに送信しました。"
    return False, f"送信に失敗しました（ステータスコード: {r.status_code}）"
 
 
# ==========================================
# 画面
# ==========================================
st.title("手軽な家計簿アプリ")
 
if not check_password():
    st.stop()


if use_sheets():
    st.caption("💾 保存先：Googleスプレッドシート")
else:
    st.caption("💾 保存先：このアプリ内のCSV（公開環境では再起動で消えます。スプレッドシートの設定をしてください）")
 
tab1, tab2, tab3, tab4 = st.tabs(["📝 支出の入力", "📊 レポート・履歴・印刷", "🔍 分析", "📥 受付箱"])
 
# ==========================================
# タブ1：支出の入力（v2）
#   ・カード払いは「現金・その他 / カード（全額）/ カード（一部）」から選び、一部のときだけ金額欄が出ます
#   ・株主優待は、どのカテゴリでも使えます（チェックを入れると、優待の名前・使った量・単位の欄が出ます）
#   ・「記録する」のあとは、入力欄が空になります（日付とカテゴリは、そのまま残ります）
# ==========================================

# 品名の欄を出すカテゴリ（長く使う物。増やしたいときは、ここに書き足します）
LONG_LIFE_CATEGORIES = ["家電"]
# 優待の使った量の単位
YUTAI_UNITS = ["円", "枚", "回"]


def pick_or_type(label, options, key, placeholder="選ぶか、そのまま入力"):
    """過去の入力から選ぶことも、新しく入力することも、1つの欄でできるようにする。
    古い版のStreamlitでは、「選ぶ欄」と「入力欄」の2つに分けて出す。"""
    try:
        v = st.selectbox(label, list(options), index=None, accept_new_options=True,
                         placeholder=placeholder, key=key)
        return (v or "").strip()
    except TypeError:
        picked = st.selectbox(f"{label}（過去から選ぶ）", [""] + list(options), key=key)
        typed = st.text_input(f"{label}（新しい場合はこちらに入力）", key=key + "_new")
        return (typed or picked or "").strip()

# ==========================================
# タブ1：支出の入力（v3）
#   ・カード払いは「現金・その他 / カード（全額）/ カード（一部）」から選び、一部のときだけ金額欄が出ます
#   ・株主優待は、どのカテゴリでも使えます。優待アプリの「使える優待」から選ぶと、
#     単位と残りが自動で出て、記録すると優待アプリの残りも自動で更新されます
#   ・優待アプリにつなげない設定のとき（またはつながらないとき）は、優待の名前・量・単位を手入力します
#   ・「記録する」のあとは、入力欄が空になります（日付とカテゴリは、そのまま残ります）
# ==========================================
try:
    import yutai_link                       # 優待アプリの残りを読み書きする部品
except ImportError:
    yutai_link = None

# 品名の欄を出すカテゴリ（長く使う物。増やしたいときは、ここに書き足します）
LONG_LIFE_CATEGORIES = ["家電"]
# 手入力のときの、優待の単位
YUTAI_UNITS = ["円", "枚", "回", "ポイント", "個", "セット", "ケース", "部"]
# 優待の選択肢に出す名義。None なら全員分。例：["やす"] にすると、やすの優待だけが出ます
YUTAI_OWNERS = None


def _yutai_creds():
    return json.loads(st.secrets["gspread"]["json_secrets"])


def _yutai_sheet_id():
    try:
        return st.secrets.get("YUTAI_SPREADSHEET_ID")
    except Exception:
        return None


@st.cache_data(ttl=60, show_spinner=False)
def load_yutai_options():
    """優待アプリの「使える優待」の一覧（期限が近い順）。1分間は覚えておく。"""
    opts = yutai_link.list_usable(_yutai_creds(), _yutai_sheet_id())
    if YUTAI_OWNERS is not None:
        opts = [o for o in opts if o["owner"] in YUTAI_OWNERS]
    return opts


def pick_or_type(label, options, key, placeholder="選ぶか、そのまま入力"):
    """過去の入力から選ぶことも、新しく入力することも、1つの欄でできるようにする。
    古い版のStreamlitでは、「選ぶ欄」と「入力欄」の2つに分けて出す。"""
    try:
        v = st.selectbox(label, list(options), index=None, accept_new_options=True,
                         placeholder=placeholder, key=key)
        return (v or "").strip()
    except TypeError:
        picked = st.selectbox(f"{label}（過去から選ぶ）", [""] + list(options), key=key)
        typed = st.text_input(f"{label}（新しい場合はこちらに入力）", key=key + "_new")
        return (typed or picked or "").strip()


with tab1:
    st.header("支出の入力")
    st.caption("レシートの写真は「📥 受付箱」から、品目ごとに自動で登録できます。ここは、レシートのない支出や、手入力用です。")

    flash = st.session_state.pop("flash", None)          # 前回の「記録しました」の知らせ
    if flash:
        st.success(flash[0])
        for w in flash[1:]:
            st.warning(w)

    fv = st.session_state.get("form_ver", 0)             # 記録のあと、入力欄を空にするための番号
    existing = load_data()
    members = load_members()
    past_stores = sorted({s for s in existing["店名"] if s})
    past_items = sorted({s for s in existing["品名"] if s})
    past_yutai = sorted({s for s in existing["優待名"] if s})

    c1, c2 = st.columns(2)
    with c1:
        date = st.date_input("日付", datetime.date.today(), key="input_date")
    with c2:
        category = st.selectbox("カテゴリ", CATEGORIES, key="input_category")

    person = None
    if members:
        last = st.session_state.get("last_person")
        idx = members.index(last) if last in members else None
        person = st.selectbox("支払い区分", members, index=idx, placeholder="選んでください", key=f"person_{fv}")
    else:
        st.info("支払い区分が未登録です。「🔍 分析」タブの「支払い区分の登録」から登録できます。")

    store = pick_or_type("お店の名前（任意）", past_stores, key=f"in_store_{fv}")

    item = ""
    if category in LONG_LIFE_CATEGORIES:
        item = pick_or_type("品名（買い替え時期を見るための記録。例：冷蔵庫、エアコン(リビング)）",
                            past_items, key=f"in_item_{fv}")

    amount = st.number_input(
        "金額（円）※実際に支払った額（株主優待で払った分は含めません）",
        min_value=0, step=100, value=0, key=f"amount_{fv}",
    )

    pay = st.radio("支払い方法", ["現金・その他", "カード（全額）", "カード（一部）"],
                   horizontal=True, key=f"pay_{fv}")
    card_part = 0
    if pay == "カード（一部）":
        card_part = st.number_input("うち、カードで払った額（円）", min_value=0, step=100, value=0,
                                    key=f"card_part_{fv}")

    # ---------- 株主優待 ----------
    use_yutai = st.checkbox("🎫 株主優待を使った", key=f"use_yutai_{fv}")
    yu_sel, yu_all = None, False                         # 優待アプリから選んだ優待／「全部使った」
    yu_name, yu_qty, yu_unit = "", 0.0, ""
    linked = False                                       # 優待アプリとつながっているか
    if use_yutai:
        options = []
        if yutai_link is not None and _yutai_sheet_id():
            try:
                options = load_yutai_options()
                linked = True
            except Exception as e:
                st.warning(f"優待アプリのデータを読み込めませんでした（{type(e).__name__}）。"
                           "いったん手入力で記録できます（優待アプリの残りは、あとで手で更新してください）。")
        if linked and not options:
            st.info("優待アプリに、使える優待（到着済みで、未使用のもの）がありません。")
        if linked and options:
            owners = list(dict.fromkeys(o["owner"] for o in options))
            oi = owners.index(person) if person in owners else 0
            owner = st.selectbox("優待の名義", owners, index=oi, key=f"yu_owner_{fv}")
            opts = [o for o in options if o["owner"] == owner]
            labels = {o["key"]: o["label"] for o in opts}
            sel_key = st.selectbox("使った優待（期限が近い順）", list(labels), format_func=labels.get,
                                   key=f"yu_sel_{fv}_{owner}")
            yu_sel = next(o for o in opts if o["key"] == sel_key)
            yu_name, yu_unit = yu_sel["name"], yu_sel["unit"]
            st.markdown(f"**現在の残り:** {yu_sel['remaining_text']}")
            if yu_sel["remaining"] is not None:
                step = 100.0 if yu_unit == "円" else 1.0
                suffix = f"（{yu_unit}）" if yu_unit else ""
                yu_qty = st.number_input(f"優待で支払った量{suffix}", min_value=0.0, value=0.0,
                                         step=step, format="%g", key=f"yu_qty_{fv}_{sel_key}")
                if yu_qty > yu_sel["remaining"]:
                    st.error(f"残り（{yu_sel['remaining_text']}）より多くは使えません。")
                elif yu_qty > 0:
                    left = round(yu_sel["remaining"] - yu_qty, 6)
                    st.caption(f"記録すると、優待アプリの残りが {yu_sel['remaining_text']} → "
                               f"{left:g}{yu_unit} になります。")
            else:
                st.caption("この優待は、数量が未入力のため、残りを計算できません。")
                yu_all = st.checkbox("全部使った（利用完了にする）", key=f"yu_all_{fv}_{sel_key}")
        elif not linked or not options:
            if not linked:                               # 手入力
                yu_name = pick_or_type("優待の名前（会社名・優待の内容。例：○○食堂 500円券）", past_yutai,
                                       key=f"yu_name_{fv}")
                u1, u2 = st.columns([3, 1])
                with u1:
                    yu_qty = st.number_input("優待で支払った量（円なら金額、枚・回なら数）",
                                             min_value=0.0, step=1.0, value=0.0, format="%g", key=f"yu_qty_m_{fv}")
                with u2:
                    yu_unit = st.selectbox("単位", YUTAI_UNITS, key=f"yu_unit_{fv}")

    user_memo = st.text_input("メモ（任意）", key=f"memo_{fv}")
    with st.expander("その他の項目"):
        purchase_place = st.radio("購入場所", ["実店舗", "ネット販売"], horizontal=True, key=f"place_{fv}")

    if st.button("記録する", type="primary", key="record_btn"):
        yutai_used = bool(use_yutai and yu_name and (yu_qty > 0 or yu_all))
        over = bool(yu_sel and yu_sel["remaining"] is not None and yu_qty > yu_sel["remaining"])
        if members and not person:
            st.warning("支払い区分を選んでください。")
        elif amount == 0 and not yutai_used:
            st.warning("金額が0円です。金額を入力してください（優待だけで払った場合は、優待の量を入れてください）。")
        elif pay == "カード（一部）" and card_part > amount:
            st.error("カードで払った額が、金額を超えています。入力を確認してください。")
        elif use_yutai and not yutai_used:
            st.warning("優待の名前（または、使った優待の選択）と、優待で支払った量を入れてください。")
        elif over:
            st.error("優待で支払った量が、残りを超えています。入力を確認してください。")
        else:
            if pay == "カード（全額）":
                card_amount = int(amount)
            elif pay == "カード（一部）":
                card_amount = int(card_part)
            else:
                card_amount = 0

            warns, link_flag, link_text = [], "", ""
            used_qty = float(yu_qty)
            # 優待アプリとつながっているときは、先に優待アプリの残りを更新する
            if yutai_used and yu_sel is not None:
                note = f"家計簿：{category}" + (f" {store}" if store else "")
                try:
                    _, old_t, new_t, _s = yutai_link.apply_usage(
                        _yutai_creds(), _yutai_sheet_id(), yu_sel["id"], yu_sel["bi"],
                        None if yu_all else used_qty, note=note)
                    link_flag = f"済:{yu_sel['key']}"
                    link_text = f"（優待アプリの残り：{old_t} → {new_t}）"
                    if yu_all:
                        used_qty = float(yu_sel["remaining"] or 0)
                except Exception as e:
                    link_flag = f"未:{yu_sel['key']}"
                    warns.append(f"⚠️ 優待アプリの残りを更新できませんでした（{e}）。"
                                 "優待アプリの「使用を記録」で、手で更新してください。")

            # 同じ内容の記録がすでにあれば、あとで知らせる（重複入力の防止）
            is_dup = bool(
                (
                    (existing["日付"] == pd.Timestamp(date))
                    & (existing["カテゴリ"] == category)
                    & (existing["店名"] == store)
                    & (existing["金額"] == int(amount))
                ).any()
            )
            try:
                append_records([{
                    "日付": date.strftime("%Y-%m-%d"),
                    "カテゴリ": category,
                    "店名": store,
                    "金額": int(amount),
                    "カード利用額": card_amount,
                    "入力者": person or "",
                    "購入場所": purchase_place,
                    "メモ": user_memo.strip(),
                    "品名": item,
                    "優待名": yu_name if yutai_used else "",
                    "優待使用量": int(round(used_qty)) if yutai_used else 0,
                    "優待単位": yu_unit if yutai_used else "",
                    "優待連携": link_flag,
                }])
            except Exception as e:
                st.error(f"家計簿への記録に失敗しました（{e}）。"
                         + ("※ 優待アプリの残りは、すでに更新されています。" if link_flag.startswith("済") else ""))
                st.stop()
            if person:
                st.session_state["last_person"] = person
            msg = ["記録しました！「📊 レポート・履歴・印刷」タブから内容を確認できます。"]
            if yutai_used:
                msg[0] += f"（優待：{yu_name} {used_qty:g}{yu_unit}）{link_text}"
            if is_dup:
                warns.append("⚠️ 同じ日付・カテゴリ・店名・金額の記録が、すでにあります。"
                             "重複でないか確認してください（レポートタブで削除できます）。")
            st.session_state["flash"] = msg + warns
            st.session_state["form_ver"] = fv + 1               # 入力欄を空にする
            st.rerun()


# ==========================================
# タブ4:受付箱（OCR受付アプリから取り込む）
#   ※ タブ3の途中に st.stop() があるため、タブ3より前に置きます
# ==========================================
with tab4:
    if render_inbox_tab is None:
        st.error("受付箱の部品を読み込めませんでした。下のメッセージを、そのまま貼ってください。")
        st.code(_INBOX_ERROR)
    else:
        render_inbox_tab(
            append_records=append_records,
            load_data=load_data,
            load_members=load_members,
            categories=CATEGORIES,
        )



# ==========================================
# タブ2：レポート・履歴・印刷
# ==========================================
with tab2:
    df_all = load_data()
    if df_all.empty:
        st.info("データがまだありません。「📝 支出の入力」タブから入力してください。")
    else:
        df_all = add_year_month(df_all)
 
        st.subheader("⚙️ 表示月・予算の設定")
        available_months = sorted(df_all["年月"].unique(), reverse=True)
        selected_month = st.selectbox("表示する月を選択", available_months, key="select_month_tab2")
 
        st.write("🎯 **月別予算の設定**")
        budgets = {}
        b_cols = st.columns(5)
        for i, cat in enumerate(BUDGET_CATEGORIES):
            with b_cols[i]:
                default_idx = 3 if cat == "食費" else 0
                budgets[cat] = st.selectbox(cat, BUDGET_OPTIONS, index=default_idx, key=f"budget_tab2_{cat}")
 
        df_month = df_all[df_all["年月"] == selected_month].copy()
 
        st.divider()
 
        # --- レポートサマリー ---
        st.header(f"📊 {selected_month} の支出レポート")
        m1, m2 = st.columns(2)
        m1.metric("今月の総支出", f"{int(df_month['金額'].sum()):,} 円")
        m2.metric("うちカード利用額", f"{int(df_month['カード利用額'].sum()):,} 円")
 
        expense_summary = df_month.groupby("カテゴリ")["金額"].sum()
        for cat, budget_val in budgets.items():
            if budget_val > 0:
                spent = int(expense_summary.get(cat, 0))
                if spent > budget_val:
                    st.warning(
                        f"⚠️ **【予算超過アラート】** {cat} の今月の支出（{spent:,}円）が、"
                        f"設定予算（{budget_val:,}円）を超えています！"
                    )
 
        # --- 履歴の確認・編集・削除 ---
        st.subheader("📝 履歴の確認・編集")
        st.caption(
            "※値はダブルクリックで直接変更できます（過去の買い物に「品名」を後から入れることもできます）。"
            "削除は「削除」列にチェックを入れて、「変更を確定して保存する」を押してください。"
        )
 
        view = df_month[COLUMNS].copy()
        view["日付"] = view["日付"].dt.strftime("%Y-%m-%d")
        view.insert(0, "削除", False)
 
        editor_ver = st.session_state.get("editor_ver", 0)
        edited = st.data_editor(
    view,
    num_rows="fixed",          # 行の追加は「支出の入力」タブで行います
    column_config={"入力者": st.column_config.TextColumn(label="支払い区分")},
    key=f"data_editor_{selected_month}_{editor_ver}",
)
 
        if st.button("変更を確定して保存する", type="primary", key="save_btn"):
            keep = edited[~edited["削除"].fillna(False).astype(bool)].drop(columns="削除")
            keep = normalize(keep)                                  # 型をそろえる
            fresh = add_year_month(read_fresh())                    # 保存の直前に最新を読む
            other = fresh[fresh["年月"] != selected_month][COLUMNS]  # 他の月はそのまま
            save_data(pd.concat([other, keep], ignore_index=True))
            st.session_state["editor_ver"] = editor_ver + 1         # 編集状態をリセット
            st.success("データを更新しました！")
            st.rerun()
 
        # --- エクスポート & 印刷 ---
        st.divider()
        col_dl1, col_dl2 = st.columns(2)
        with col_dl1:
            st.download_button(
                label=f"📥 {selected_month} のデータをCSVダウンロード",
                data=to_csv_bytes(df_month[COLUMNS]),
                file_name=f"kakeibo_{selected_month.replace('年', '_').replace('月', '')}.csv",
                mime="text/csv",
                key="csv_dl_btn",
            )
        with col_dl2:
            if st.button("🖨️ この月のレポートを印刷 / PDF保存", key="print_btn"):
                components.html("<script>window.parent.print();</script>", height=0)
                st.info("ブラウザの印刷ダイアログが開きます。「PDFに保存」を選択するとPDF化できます。")
 
        # --- カテゴリ別内訳 ---
        st.subheader(f"📊 {selected_month} カテゴリ別支出内訳")
        col1, col2 = st.columns(2)
        with col1:
            if expense_summary.sum() > 0:
                st.dataframe(expense_summary)
            else:
                st.info("今月の支出データはありません。")
        with col2:
            if expense_summary.sum() > 0:
                st.altair_chart(pie_chart(expense_summary, "カテゴリ"))
            else:
                st.info("円グラフを表示するデータがありません。")
 
# ==========================================
# タブ3：分析
# ==========================================
with tab3:
    # --- 入力者の登録（データが空でも使えるよう、一番上に置く）---
    with st.expander("👥 支払い区分の登録・管理"):
        st.caption("入力画面で選べる名前を登録します。1行に1つずつ入力してください。")
        members_now = load_members()
        names_text = st.text_area("支払い区分", "\n".join(members_now), height=120)
        if st.button("支払い区分を保存", key="save_members"):
            names = list(dict.fromkeys(n.strip() for n in names_text.splitlines() if n.strip()))
            save_members(names)
            st.success(f"{len(names)}件を登録しました。")
            st.rerun()
 
    df_all = load_data()
    if df_all.empty:
        st.info("データがまだありません。「📝 支出の入力」タブから入力してください。")
    else:
        df_all = add_year_month(df_all)

        # --- 買い替えサイクル予測（全期間のデータから）---
        st.subheader("🔧 買い替えサイクル予測")
        st.caption(
            "「品名」が入っている買い物から、品名ごとの買い替え間隔を計算します。"
            "2回以上買っていれば実績の平均間隔、1回だけの場合は目安年数（登録がある品名のみ）で予測します。"
        )
        repl = build_replacement_table(df_all)
        if repl.empty:
            st.info("品名が入力された記録がまだありません。入力画面の「品名」、またはレポートタブの表の「品名」列に入力してください。")
        else:
            st.dataframe(repl.drop(columns=["_next"]), hide_index=True)
            today_ts = pd.Timestamp(datetime.date.today())
            future = repl[repl["_next"].notna()].copy()
            if not future.empty:
                future["予測年"] = future["_next"].apply(lambda d: max(d.year, today_ts.year))
                by_year = future.groupby("予測年")["前回金額"].sum()
                by_year.index = [f"{y}年" for y in by_year.index]
                st.caption("今後の買い替えで見込まれる金額（前回の購入金額で計算。予測時期を過ぎたものは今年に含みます）")
                st.altair_chart(bar_chart(by_year, "予測年", sort_desc=False))
        st.divider()

        # --- 集計期間の選択 ---
        st.subheader("🗓️ 集計期間")
        months = sorted(df_all["年月"].unique(), reverse=True)
        mode = st.radio("集計期間の選び方", ["月を選ぶ", "直近12か月", "期間を指定"], horizontal=True, key="analysis_mode")
        if mode == "月を選ぶ":
            sel = st.selectbox("分析する月", months, key="analysis_month")
            dfm = df_all[df_all["年月"] == sel]
            ym_key = sel.replace("年", "_").replace("月", "")
        else:
            if mode == "直近12か月":
                end = pd.Timestamp(datetime.date.today())
                start = end - pd.DateOffset(years=1) + pd.Timedelta(days=1)
            else:
                rng = st.date_input(
                    "期間（開始日と終了日）",
                    value=(df_all["日付"].min().date(), df_all["日付"].max().date()),
                    key="analysis_range",
                )
                if not isinstance(rng, (tuple, list)) or len(rng) != 2:
                    st.info("開始日と終了日の両方を選んでください。")
                    st.stop()
                start, end = pd.Timestamp(rng[0]), pd.Timestamp(rng[1])
            dfm = df_all[(df_all["日付"] >= start) & (df_all["日付"] <= end)]
            sel = f"{start:%Y/%m/%d}〜{end:%Y/%m/%d}"
            ym_key = f"{start:%Y%m%d}-{end:%Y%m%d}"

        if dfm.empty:
            st.info("この期間のデータはありません。")
            st.stop()

        # --- 期間の内訳 ---
        st.subheader(f"📈 {sel} の支出")
        s1, s2 = st.columns(2)
        s1.metric("総支出", f"{int(dfm['金額'].sum()):,} 円")
        s2.metric("カード利用額", f"{int(dfm['カード利用額'].sum()):,} 円")
        cat_sum = dfm.groupby("カテゴリ")["金額"].sum().sort_values(ascending=False)
        cc1, cc2 = st.columns(2)
        with cc1:
            st.dataframe(cat_sum)
        with cc2:
            st.altair_chart(pie_chart(cat_sum, "カテゴリ"))
        if dfm["年月"].nunique() > 1:
            st.caption("月ごとの支出")
            st.altair_chart(bar_chart(dfm.groupby("年月")["金額"].sum(), "年月", sort_desc=False))
 
        # --- クレジットカード ---
        st.subheader("💳 クレジットカード利用額")
        card_total = int(dfm["カード利用額"].sum())
        card_label = f"{sel} のカード利用額"
        if mode == "月を選ぶ":
            card_label += "（翌月引き落としの目安）"
            st.caption("※実際の引き落とし月は、カードの締め日・支払日によって変わります。")
        st.metric(card_label, f"{card_total:,} 円")
        card_df = dfm[dfm["カード利用額"] > 0][["日付", "店名", "入力者", "カテゴリ", "カード利用額"]].sort_values("日付")
        with st.expander(f"カード払いの明細（{len(card_df)}件）"):
            card_view = card_df.copy()
            card_view["日付"] = card_view["日付"].dt.strftime("%Y-%m-%d")
            st.dataframe(card_view.rename(columns={"入力者": "支払い区分"}), hide_index=True)
        if not card_df.empty:
            card_text = st.text_area(
                "カード利用額の送信内容（編集できます）",
                build_card_message(sel, card_df),
                height=200,
            )
            if st.button("カード利用額をLINEに送信", key="line_card"):
                ok, info = send_line(card_text)
                if ok:
                    st.success(info)
                else:
                    st.warning(info)

        # --- 支払い区分別 ---
        st.subheader("👤 支払い区分別の支出")
        person_sum = dfm[dfm["入力者"] != ""].groupby("入力者")["金額"].sum().sort_values(ascending=False)
        if person_sum.empty:
            st.info("支払い区分が入力された記録が、この期間にはまだありません。")
        else:
            st.dataframe(person_sum.rename_axis("支払い区分"))
        
 
        # --- お店別 ---
        st.subheader("🏪 お店別の支出")
        scope = st.radio("集計期間", ["選んだ期間", "全期間"], horizontal=True, key="store_scope")
        target = dfm if scope == "選んだ期間" else df_all
        with_store = target[target["店名"] != ""]
        missing = len(target) - len(with_store)
        if missing:
            st.caption(f"※お店の名前が未入力の記録が {missing} 件あります（集計には含まれません）。")
 
        store_sum = None
        if with_store.empty:
            st.info("お店の名前が入力された記録がまだありません。")
        else:
            store_sum = (
                with_store.groupby("店名")
                .agg(合計金額=("金額", "sum"), 回数=("金額", "size"))
                .sort_values("合計金額", ascending=False)
            )
            st.dataframe(store_sum)
            st.altair_chart(bar_chart(store_sum["合計金額"].head(10), "店名"))
 
            pick = st.selectbox("お店を選んで明細を見る", list(store_sum.index), key="store_pick")
            detail = (
                with_store[with_store["店名"] == pick][["日付", "カテゴリ", "金額", "カード利用額", "入力者", "メモ"]]
                .sort_values("日付", ascending=False)
            )
            detail["日付"] = detail["日付"].dt.strftime("%Y-%m-%d")
            st.dataframe(detail.rename(columns={"入力者": "支払い区分"}), hide_index=True)
            st.markdown("**📨 LINEで通知する**")
            picked = st.multiselect("通知するお店を選ぶ（複数選べます）", list(store_sum.index))
            with_detail = st.checkbox("日ごとの明細も付ける")
            if picked:
                title = sel if scope == "選んだ期間" else "全期間"
                store_text = st.text_area(
                    "お店別の送信内容（編集できます）",
                    build_store_message(title, with_store, picked, with_detail),
                    height=200,
                )
                if st.button("選んだお店をLINEに送信", key="line_store"):
                    ok, info = send_line(store_text)
                    if ok:
                        st.success(info)
                    else:
                        st.warning(info) 

        # --- CSVエクスポート ---
        st.subheader("📥 CSVエクスポート")
        e1, e2, e3 = st.columns(3)
        with e1:
            st.download_button(
                f"{sel} の明細",
                data=to_csv_bytes(dfm[COLUMNS]),
                file_name=f"kakeibo_{ym_key}.csv",
                mime="text/csv",
                key="export_month",
            )
        with e2:
            st.download_button(
                "全期間の明細",
                data=to_csv_bytes(df_all[COLUMNS]),
                file_name="kakeibo_all.csv",
                mime="text/csv",
                key="export_all",
            )
        with e3:
            if store_sum is not None:
                label = "お店別の集計（選んだ期間）" if scope == "選んだ期間" else "お店別の集計（全期間）"
                st.download_button(
                    label,
                    data=to_csv_bytes(store_sum.reset_index()),
                    file_name="kakeibo_store_summary.csv",
                    mime="text/csv",
                    key="export_store",
                )
