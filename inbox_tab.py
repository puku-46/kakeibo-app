"""家計簿アプリの「📥 受付箱」タブ。

OCR受付アプリで「家計簿」宛てに送られたレシートの文字を、内容を確認しながら家計簿に登録します。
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
from receipt_parse import parse_receipt

DEST = "家計簿"            # 受付箱の「宛先」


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

    # --- 読み取った内容の確認 ---
    if p["check"] == "ok":
        st.success(f"検算OK：品目{len(p['items'])}件の合計と、合計金額（{p['total']:,}円）が一致しました。")
    elif p["check"] == "ng":
        diff = p["items_sum"] - p["total"]
        st.warning(
            f"検算が合いません：品目の合計 {p['items_sum']:,}円 ／ 合計金額 {p['total']:,}円（差 {diff:+,}円）。"
            "読み違いがないか、下の文字と金額を確認してください。"
        )
    elif p["total"] == 0:
        st.warning("合計金額を読み取れませんでした。文字を見て、金額を入力してください。")

    with st.expander("📄 読み取った文字を見る"):
        st.text(text)
    if p["items"]:
        with st.expander(f"🧾 品目の一覧（{len(p['items'])}件・参考）"):
            st.dataframe(pd.DataFrame(p["items"]), hide_index=True)

    # --- 登録フォーム（受付ごとに別のキーにして、選び直すと初期値が入れ替わるようにする）---
    members = load_members()
    last = st.session_state.get("last_person")
    k = f"ib_{iid}_"
    with st.form(key=f"inbox_form_{iid}"):
        date = st.date_input("日付", p["date"] or datetime.date.today(), key=k + "date")
        category = st.selectbox("カテゴリ", categories, key=k + "cat")
        person = None
        if members:
            idx = members.index(last) if last in members else None
            person = st.selectbox("支払い区分", members, index=idx, placeholder="選んでください", key=k + "person")
        place = st.radio("購入場所", ["実店舗", "ネット販売"], horizontal=True, key=k + "place")
        store = st.text_input("お店の名前", p["store"], key=k + "store")
        amount = st.number_input("金額（円）", min_value=0, step=100, value=int(p["total"]), key=k + "amount")
        card = st.number_input(
            "うちクレジットカード利用額（円）", min_value=0, step=100, value=int(p["card"]), key=k + "card"
        )
        memo = st.text_input("メモ", f"受付ID:{iid}", key=k + "memo")
        st.caption("※いまは「1枚＝1行」で登録します。複数のカテゴリが混ざる買い物は、カテゴリを代表のものにしてください。")
        submit = st.form_submit_button("家計簿に登録する", type="primary")

    if submit:
        if members and not person:
            st.warning("支払い区分を選んでください。")
        elif amount == 0:
            st.warning("金額が0円です。金額を入力してください。")
        elif card > amount:
            st.error("カード利用額が金額を超えています。入力を確認してください。")
        else:
            store = store.strip()
            existing = load_data()
            dup = bool(
                (
                    (existing["日付"] == pd.Timestamp(date))
                    & (existing["店名"] == store)
                    & (existing["金額"] == int(amount))
                ).any()
            )
            append_records([{
                "日付": date.strftime("%Y-%m-%d"),
                "カテゴリ": category,
                "店名": store,
                "金額": int(amount),
                "カード利用額": int(card),
                "入力者": person or "",
                "購入場所": place,
                "メモ": memo.strip(),
                "品名": "",
            }])
            if person:
                st.session_state["last_person"] = person
            msg = f"家計簿に登録しました（{date:%m/%d} {store or '店名なし'} {int(amount):,}円）。"
            try:
                mark_imported(_creds(), st.secrets["INBOX_SHEET_ID"], iid)
            except Exception as e:
                msg += f" ⚠️ 受付箱の状態を「取込済」にできませんでした（{type(e).__name__}）。二重登録に注意してください。"
            if dup:
                msg += " ⚠️ 同じ日付・店名・金額の記録が、すでにありました。重複でないか確認してください。"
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
