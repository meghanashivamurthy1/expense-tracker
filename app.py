import streamlit as st
import pandas as pd
from datetime import date
import os

from modules.db import get_session, Expense, Budget
from modules.ocr import extract_text
from modules.parsing import parse_fields
from modules.categorize import predict_category
from modules.alerts import category_budget_alerts, spike_alerts
from modules.utils import upsert_budgets, load_budgets

st.set_page_config(page_title="AI Expense Tracker", layout="wide")
st.title("🧠 AI Expense Tracker — OCR, Auto‑Categorize, Smart Alerts")

# --- DB session
session = get_session()

# --- Sidebar: budgets
st.sidebar.header("Monthly Budgets")
DEFAULT_BUDGETS = {
    "food": 4000,
    "grocery": 3000,
    "travel": 2000,
    "recharge": 500,
    "utilities": 2500,
    "shopping": 3000,
    "health": 1500,
}

loaded = load_budgets(session)
if not loaded:
    upsert_budgets(session, DEFAULT_BUDGETS)
    loaded = DEFAULT_BUDGETS

edited = {}
for cat, lim in loaded.items():
    edited[cat] = st.sidebar.number_input(f"{cat}", min_value=0.0, value=float(lim), step=100.0)
new_cat = st.sidebar.text_input("Add category name")
if new_cat:
    edited.setdefault(new_cat, 0.0)
if st.sidebar.button("💾 Save Budgets"):
    upsert_budgets(session, edited)
    st.sidebar.success("Budgets saved")

# --- Data loader
def load_expenses_df():
    rows = session.query(Expense).all()
    if not rows:
        return pd.DataFrame(columns=["id","tx_date","merchant","category","amount","currency","source"])  # empty
    df = pd.DataFrame([{
        "id": r.id,
        "tx_date": pd.to_datetime(r.tx_date),
        "merchant": r.merchant,
        "category": r.category,
        "amount": r.amount,
        "currency": r.currency,
        "source": r.source
    } for r in rows])
    return df

# --- Upload section
st.subheader("1) Upload receipts (JPG/PNG)")
files = st.file_uploader("Drop multiple images", type=["png", "jpg", "jpeg"], accept_multiple_files=True)

if files:
    to_insert = []
    for f in files:
        raw_bytes = f.read()
        text = extract_text(raw_bytes)
        fields = parse_fields(text)
        cat = predict_category(fields["merchant"], text, fields["amount"]) or "other"
        tx_date = fields["tx_date"] or date.today()
        to_insert.append(Expense(
            tx_date=tx_date,
            merchant=fields["merchant"],
            category=cat,
            amount=float(fields["amount"] or 0.0),
            currency="INR",
            source="receipt",
            raw_text=text
        ))
    if st.button("➕ Add to database"):
        for r in to_insert:
            session.add(r)
        session.commit()
        st.success(f"Inserted {len(to_insert)} expenses.")

# --- Data & charts
st.subheader("2) Dashboard")
df = load_expenses_df()
if df.empty:
    st.info("No data yet. Upload receipts above.")
else:
    df = df.sort_values("tx_date")
    c1, c2 = st.columns(2)
    with c1:
        st.caption("Spend by Category (current month)")
        current_month = pd.Timestamp.today().to_period('M')
        month_df = df[df.tx_date.dt.to_period('M') == current_month]
        by_cat = month_df.groupby('category')['amount'].sum().reset_index()
        st.bar_chart(by_cat, x='category', y='amount')
    with c2:
        st.caption("Daily Spend (all time)")
        daily = df.groupby('tx_date')['amount'].sum().reset_index()
        st.line_chart(daily, x='tx_date', y='amount')

    st.dataframe(df.tail(50), use_container_width=True)

# --- Alerts
st.subheader("3) Smart Alerts")
if not df.empty:
    budgets = load_budgets(session)
    alerts = []
    alerts += category_budget_alerts(df.assign(tx_date=pd.to_datetime(df.tx_date)), budgets, date.today())
    alerts += spike_alerts(df.assign(tx_date=pd.to_datetime(df.tx_date)))
    if alerts:
        for msg in alerts:
            if msg.startswith("🚨"):
                st.error(msg)
            elif msg.startswith("⚠"):
                st.warning(msg)
            else:
                st.info(msg)
    else:
        st.success("All good! No alerts right now.")

# --- Export for Power BI
st.subheader("4) Export for Power BI")
if not df.empty:
    export_name = f"data/expenses_export_{pd.Timestamp.today().strftime('%Y_%m')}.csv"
    if st.button("📤 Export current data to CSV"):
        df.to_csv(export_name, index=False)
        st.success(f"Exported to {export_name}")
        st.download_button("Download CSV", data=df.to_csv(index=False), file_name=os.path.basename(export_name), mime="text/csv")