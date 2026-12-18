"""家計簿アプリの「📥 受付箱」タブ。

OCR受付アプリで「家計簿」宛てに送られたレシートの文字を、内容を確認しながら家計簿に登録します。
  ・品目ごとにカテゴリを分けて登録（1つの支払いに複数のカテゴリが混ざっている場合）
  ・1枚＝1行で登録
  ・直したカテゴリを覚えて、次回から自動で入れる（家計簿のスプレッドシートの「カテゴリ辞書」シート）

main.py からは、次の1か所を呼ぶだけです。

    from inbox_tab import render_inbox_tab
    ...
    with tab4:
        render_inbox_tab(append_records=append_records, load_data=load_data,
                         load_members=load_members, categories=CATEGORIES)

Secrets に必要なもの（今ある [gspread] の json_secrets をそのまま使います）:
    INBOX_SHEET_ID = "受付箱のスプレッドシートのID"     ← [gspread] より上に書く
"""
import datetime
import json

import pandas as pd
import streamlit as st

from inbox import list_pending, mark_discarded, mark_imported
from category_memory import learn, load_memory, lookup
from receipt_parse import distribute, group_by_category, guess_category, parse_receipt, split_card_amount

DEST = "家計簿"            # 受付箱の「宛先」
MODE_SPLIT = "品目ごとにカテゴリを分けて登録"
MODE_ONE = "1枚＝1行で登録"


def _enabled():
    try:
        return "gspread" in st.secrets and "INBOX_SHEET_ID" in st.secrets
    except Exception:
        return False


def _creds():
    return json.loads(st.secrets["gspread"]["json_secrets"], strict=False)


@st.cache_data(ttl=60, show_spinner=False)
def _load_pending():
    """未処理の受付を、新しい順で返す（60秒キャッシュ。登録・破棄のたびに消える）"""
    return list_pending(_creds(), st.secrets["INBOX_SHEET_ID"], DEST)


def _book_ready():
    try:
        return "SPREADSHEET_ID" in st.secrets
    except Exception:
        return False


@st.cache_data(ttl=300, show_spinner=False)
def _load_memory():
    """覚えたカテゴリ（{キー: カテゴリ}）と、読み込めなかったときのエラー文を返す（5分キャッシュ）"""
    if not _book_ready():
        return {}, "SPREADSHEET_ID がないため、カテゴリの記憶は使えません。"
    try:
        return load_memory(_creds(), st.secrets["SPREADSHEET_ID"]), ""
    except Exception as e:
        return {}, f"カテゴリの記憶を読み込めませんでした（{type(e).__name__}）。ルールだけで判定します。"


def _make_plan(mode, category, amount, groups):
    """登録する内容を [(カテゴリ, 金額, 品名)] で返す。問題があれば (None, メッセージ)"""
    if mode == MODE_ONE:
        return [(category, int(amount), "")], None
    bad = [g["カテゴリ"] for g in groups if g["金額"] < 0]
    if bad:
        return None, (
            f"カテゴリ「{'」「'.join(bad)}」の合計が0円より小さくなっています。"
            "値引きの行や、「登録する」のチェックを見直してください。"
        )
    plan = []
    for g in groups:
        if g["金額"] > 0:
            # 品名は、買い替え予測に使う列なので、家電が1品だけのときに入れる
            name = g["品名リスト"][0] if (g["カテゴリ"] == "家電" and len(g["品名リスト"]) == 1) else ""
            plan.append((g["カテゴリ"], g["金額"], name))
    return plan, None


def render_inbox_tab(append_records, load_data, load_members, categories):
    st.header("受付箱から取り込む")
    st.caption("OCR受付アプリで「家計簿」宛てに送ったレシートを、内容を確認して家計簿に登録します。")

    if not _enabled():
        st.info("受付箱の設定がありません。Secrets に INBOX_SHEET_ID を追加してください。")
        return

    flash = st.session_state.pop("inbox_flash", None)
    if flash:
        st.success(flash)

    if st.button("🔄 最新の状態にする", key="inbox_refresh"):
        st.cache_data.clear()
        st.rerun()

    try:
        items = _load_pending()
    except Exception as e:
        st.error(f"受付箱を読み込めませんでした：{type(e).__name__}：{str(e)[:100]}")
        return
    if not items:
        st.info("未処理の受付はありません。")
        return

    labels = {f"{it['受付日時']}　（ID：{it['ID']}）": it for it in items}
    st.write(f"未処理：{len(items)}件")
    it = labels[st.selectbox("取り込む受付を選ぶ（新しい順）", list(labels))]
    iid = it["ID"]
    text = it.get("本文", "")
    p = parse_receipt(text)
    k = f"ib_{iid}_"

    # --- 読み取り結果の確認 ---
    voucher = int(p.get("voucher") or 0)
    tax_extra = int(p.get("tax_extra") or 0)
    expected = int(p.get("expected") or p["total"])
    if p["check"] == "ok":
        if tax_extra:
            st.success(
                f"検算OK：品目の合計 {p['items_sum']:,}円 ＋ 外税 {tax_extra:,}円 ＝ 合計金額 {p['total']:,}円。"
            )
        else:
            st.success(f"検算OK：品目の合計と、合計金額（{p['total']:,}円）が一致しました。")
    elif p["check"] == "ng":
        diff = p["items_sum"] - expected
        st.warning(
            f"検算が合いません：品目の合計 {p['items_sum']:,}円 ／ 品目の合計になるはずの額 {expected:,}円（差 {diff:+,}円）。"
            "読み違いがないか、読み取った文字と金額を確認してください。"
        )
    elif p["total"] == 0:
        st.warning("合計金額を読み取れませんでした。文字を見て、金額を入力してください。")

    with st.expander("📄 読み取った文字を見る"):
        st.text(text)

    deduct = False
    if voucher > 0:
        deduct = st.checkbox(
            f"優待券・商品券の利用分（{voucher:,}円）を引いて、実際に支払った額で登録する",
            value=True, key=k + "vch",
        )
    if tax_extra > 0:
        st.caption(f"※外税（{tax_extra:,}円）は、品目の金額に含まれていないので、カテゴリごとの金額に比例して加えます。")

    # --- 登録のしかた ---
    if p["items"]:
        mode = st.radio("登録のしかた", [MODE_SPLIT, MODE_ONE], horizontal=True, key=k + "mode")
    else:
        mode = MODE_ONE
        st.info("品目を読み取れなかったため、1枚＝1行で登録します。")

    groups, total_sel, corrections = [], 0, []
    if mode == MODE_SPLIT:
        default_cat = st.selectbox(
            "ふだんのカテゴリ（品名から判定できなかった物は、これになります）",
            categories, key=k + "defcat",
        )
        mem, mem_err = _load_memory()
        if mem_err:
            st.caption(f"※{mem_err}")
        rows0 = []
        for x in p["items"]:
            cat, src = None, "—"
            m = lookup(mem, x["品名"])
            if m in categories:
                cat, src = m, "記憶"
            if cat is None:
                g = guess_category(x["品名"])
                if g in categories:
                    cat, src = g, "ルール"
            if cat is None:
                cat = default_cat
            rows0.append({
                "登録する": int(x["金額"]) > 0,          # マイナスの行（ショップカードなど）は、初めはオフ
                "品名": x["品名"],
                "金額": int(x["金額"]),
                "カテゴリ": cat,
                "判定": src,
            })
        st.caption(
            "カテゴリは目安です。「判定」は、カテゴリの決め方です（記憶＝前に直したもの／ルール＝品名の言葉／—＝ふだんのカテゴリ）。"
            "表のセルを押して、カテゴリや、品名・金額の読み違いを直せます。"
            "登録しない行は、「登録する」のチェックを外してください。"
            "値引き（CPN）は、直前の商品の金額から差し引いてあります。"
        )
        edited = st.data_editor(
            pd.DataFrame(rows0),
            hide_index=True,
            num_rows="fixed",
            disabled=["判定"],
            column_config={
                "登録する": st.column_config.CheckboxColumn(),
                "品名": st.column_config.TextColumn(),
                "金額": st.column_config.NumberColumn(format="%d", step=1),
                "カテゴリ": st.column_config.SelectboxColumn(options=categories),
            },
            key=f"{k}items_{default_cat}",
        )
        edited_rows = edited.to_dict("records")
        groups = group_by_category(edited_rows, default_cat)
        pos = [g for g in groups if g["金額"] > 0]
        amts = [g["金額"] for g in pos]
        if tax_extra:
            amts = distribute(amts, tax_extra)                 # 外税を、カテゴリの金額に比例して加える
        if voucher and deduct:
            amts = distribute(amts, -voucher)                  # 優待券の利用分を、比例して引く
        groups = [dict(g, 金額=a) for g, a in zip(pos, amts)] + [g for g in groups if g["金額"] <= 0]
        # 提案から直した行（登録する行のみ）→ 覚える候補
        for r0, r1 in zip(rows0, edited_rows):
            cat1 = r1.get("カテゴリ")
            if r1.get("登録する") and isinstance(cat1, str) and cat1 and cat1 != r0["カテゴリ"]:
                corrections.append((r0["品名"], cat1))
        total_sel = sum(g["金額"] for g in groups)

        st.write("**カテゴリごとの合計**")
        st.dataframe(
            pd.DataFrame({"カテゴリ": [g["カテゴリ"] for g in groups], "金額": [g["金額"] for g in groups]}),
            hide_index=True,
        )
        note = f"登録する合計：{total_sel:,}円"
        paid = (p["total"] - (voucher if deduct else 0)) if p["total"] else 0
        if paid and total_sel == paid:
            st.success(note + ("（レシートの合計から、優待券の分を引いた額と一致）" if (voucher and deduct) else "（レシートの合計と一致）"))
        elif paid:
            st.info(
                note + f"（レシートの金額 {paid:,}円との差 {total_sel - paid:+,}円。"
                "登録しない行や、金額を直した分の差なら問題ありません）"
            )
        else:
            st.info(note)
    elif p["items"]:
        with st.expander(f"🧾 品目の一覧（{len(p['items'])}件・参考）"):
            st.dataframe(pd.DataFrame(p["items"]), hide_index=True)

    # --- 登録フォーム ---
    members = load_members()
    last = st.session_state.get("last_person")
    with st.form(key=f"inbox_form_{iid}_{'s' if mode == MODE_SPLIT else 'o'}"):
        date = st.date_input("日付", p["date"] or datetime.date.today(), key=k + "date")
        person = None
        if members:
            idx = members.index(last) if last in members else None
            person = st.selectbox("支払い区分", members, index=idx, placeholder="選んでください", key=k + "person")
        place = st.radio("購入場所", ["実店舗", "ネット販売"], horizontal=True, key=k + "place")
        store = st.text_input("お店の名前", p["store"], key=k + "store")

        category, amount = None, 0
        if mode == MODE_ONE:
            category = st.selectbox("カテゴリ", categories, key=k + "cat")
            amount_default = max(int(p["total"]) - (voucher if deduct else 0), 0)
            amount = st.number_input(
                "金額（円）※実際に支払った額", min_value=0, step=100,
                value=amount_default, key=k + f"amount_{int(deduct)}",
            )
            card_default = int(p["card"])
        else:
            card_default = min(int(p["card"]), max(int(total_sel), 0))
        card = st.number_input(
            "うちクレジットカード利用額（円）※会計全体のカード払い額",
            min_value=0, step=100, value=card_default, key=k + "card",
        )
        memo_default = f"受付ID:{iid}"
        if voucher and deduct:
            memo_default += f" 【総額:{int(p['total']):,}円 / 優待利用:{voucher:,}円】"
        memo = st.text_input("メモ", memo_default, key=k + f"memo_{int(deduct)}")
        if mode == MODE_SPLIT:
            st.caption("※カード利用額は、カテゴリごとの金額に応じて自動で振り分けて登録します。")
        learn_on = False
        if mode == MODE_SPLIT and corrections and _book_ready():
            learn_on = st.checkbox(f"🧠 直したカテゴリを覚える（{len(corrections)}件）", value=True, key=k + "learn")
        submit = st.form_submit_button("家計簿に登録する", type="primary")

    if submit:
        plan, err = _make_plan(mode, category, amount, groups)
        total_amount = sum(a for _, a, _ in plan) if plan else 0
        if members and not person:
            st.warning("支払い区分を選んでください。")
        elif err:
            st.error(err)
        elif total_amount == 0:
            st.warning("登録する金額が0円です。金額や「登録する」のチェックを確認してください。")
        elif card > total_amount:
            st.error(f"カード利用額が、登録する合計（{total_amount:,}円）を超えています。入力を確認してください。")
        else:
            store = store.strip()
            existing = load_data()
            cards = split_card_amount(card, [a for _, a, _ in plan])
            records, dup = [], False
            for (cat, amt, name), cd in zip(plan, cards):
                dup = dup or bool(
                    (
                        (existing["日付"] == pd.Timestamp(date))
                        & (existing["カテゴリ"] == cat)
                        & (existing["店名"] == store)
                        & (existing["金額"] == amt)
                    ).any()
                )
                records.append({
                    "日付": date.strftime("%Y-%m-%d"),
                    "カテゴリ": cat,
                    "店名": store,
                    "金額": int(amt),
                    "カード利用額": int(cd),
                    "入力者": person or "",
                    "購入場所": place,
                    "メモ": memo.strip(),
                    "品名": name,
                })
            append_records(records)
            if person:
                st.session_state["last_person"] = person
            detail = "、".join(f"{c} {a:,}円" for c, a, _ in plan)
            msg = f"家計簿に{len(records)}件登録しました（{date:%m/%d} {store or '店名なし'}：{detail}）。"
            try:
                mark_imported(_creds(), st.secrets["INBOX_SHEET_ID"], iid)
            except Exception as e:
                msg += f" ⚠️ 受付箱の状態を「取込済」にできませんでした（{type(e).__name__}）。二重登録に注意してください。"
            if learn_on and corrections:
                try:
                    learn(_creds(), st.secrets["SPREADSHEET_ID"], corrections)
                    msg += f" 🧠 直したカテゴリを{len(corrections)}件覚えました。"
                except Exception as e:
                    msg += f" ⚠️ カテゴリを覚えられませんでした（{type(e).__name__}）。"
            if dup:
                msg += " ⚠️ 同じ日付・カテゴリ・店名・金額の記録が、すでにありました。重複でないか確認してください。"
            st.session_state["inbox_flash"] = msg
            st.cache_data.clear()
            st.rerun()

    # --- 破棄 ---
    if st.button("🗑️ この受付を破棄する（取り込まない）", key=f"ib_drop_{iid}"):
        try:
            mark_discarded(_creds(), st.secrets["INBOX_SHEET_ID"], iid)
            st.session_state["inbox_flash"] = f"受付（ID：{iid}）を破棄しました。"
            st.cache_data.clear()
            st.rerun()
        except Exception as e:
            st.error(f"破棄できませんでした：{type(e).__name__}：{str(e)[:100]}")
