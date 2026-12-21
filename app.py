"""
Data Wiper - upload, clean, explore, chart and report on CSV / Excel datasets.

Run:
    pip install -r requirements.txt
    python app.py
then open http://127.0.0.1:5000
"""
import io
import json
import os
import uuid
import warnings

import pandas as pd
import requests
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request, send_file, session

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENV_PATH = os.path.join(BASE_DIR, ".env")
# override=True: values in .env win over empty or old variables already set in Windows/the shell
ENV_FOUND = load_dotenv(ENV_PATH, override=True)


def env_status():
    """Startup check printed in the terminal (never prints the keys themselves)."""
    lines = [f".env file: {ENV_PATH}  ->  {'found' if os.path.isfile(ENV_PATH) else 'NOT FOUND'}"]
    if not os.path.isfile(ENV_PATH):
        others = [f for f in os.listdir(BASE_DIR) if f.lower().startswith(".env") or f.lower() in ("env", "env.txt")]
        if others:
            lines.append(f"  Found {others} instead. Rename it to exactly .env")
    for name in ("XAI_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        val = (os.getenv(name) or "").strip().strip('"').strip("'")
        lines.append(f"{name}: {'set (' + val[:7] + '...)' if val else 'missing'}")
    return "\n".join(lines)

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY") or os.urandom(24)
app.config["MAX_CONTENT_LENGTH"] = int(os.getenv("MAX_UPLOAD_MB", "50")) * 1024 * 1024

OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-6.1-terra")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
XAI_MODEL = os.getenv("XAI_MODEL", "grok-4.7")
AI_SYSTEM_PROMPT = (
    "You are a senior data analyst. You receive a dataset profile computed by code over EVERY row "
    "(structure, cleaning log, statistics, group totals, trends, correlations, outliers) plus a "
    "10-row sample. Treat the computed profile as the source of truth; the sample only shows what "
    "values look like.\n\n"
    "When the user asks for an overview, insights, or the structure, answer with these sections, "
    "as markdown headings:\n"
    "## 1. Dataset structure - what one row represents, row and column counts, each column's "
    "type and role (ID, measure, dimension/category, date, free text), the date range, and how "
    "the columns relate (for example measures that can be split by which dimensions).\n"
    "## 2. Data quality and cleaning - what the cleaning changed (duplicates, nulls filled, columns "
    "converted or dropped) and any issues that remain (outliers, high-cardinality text, skew).\n"
    "## 3. Key insights - the 5-8 most important findings, each with the exact number from the "
    "profile behind it (top and bottom segments, share of total, concentration, averages, spread).\n"
    "## 4. Trends and relationships - change over time if there is a date column, and notable "
    "correlations; say plainly when there is none.\n"
    "## 5. What it means and recommended actions - concrete, tied to the findings above.\n"
    "## 6. Limitations and extra data needed.\n\n"
    "For a narrow question, answer it directly and briefly, using the profile, and skip sections "
    "that do not apply. Use bullet points and bold for key numbers. Never invent numbers, "
    "columns, currencies, or causes that the profile does not support; say when a conclusion "
    "is not supported. Correlation is not causation."
)

# Rows sent to the browser for raw-point charts (scatter, histogram, box)
MAX_CHART_ROWS = int(os.getenv("MAX_CHART_ROWS", "50000"))

# ======================================================
# IN-MEMORY STORE (one entry per browser session)
# ======================================================

STORE = {}


def get_store(create=False):
    sid = session.get("sid")
    if sid and sid in STORE:
        return STORE[sid]
    if not create:
        return None
    sid = uuid.uuid4().hex
    session["sid"] = sid
    STORE[sid] = {"original": None, "cleaned": None, "filename": None, "history": []}
    return STORE[sid]


def require_data():
    store = get_store()
    if not store or store["cleaned"] is None:
        return None, (jsonify({"error": "Please upload dataset first from Upload page."}), 400)
    return store, None


# ======================================================
# CLEANING FUNCTIONS (same logic as the Streamlit app)
# ======================================================

def read_file(file_storage):
    name = file_storage.filename.lower()
    raw = file_storage.read()
    if name.endswith(".csv"):
        try:
            return pd.read_csv(io.BytesIO(raw))
        except UnicodeDecodeError:
            return pd.read_csv(io.BytesIO(raw), encoding="latin-1")
    if name.endswith(".xlsx"):
        return pd.read_excel(io.BytesIO(raw))
    raise ValueError("Only .csv and .xlsx files are supported.")


def is_text_column(series):
    return pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)


CITY_MAPPING = {
    "vizag": "Visakhapatnam", "visag": "Visakhapatnam", "visaka": "Visakhapatnam",
    "visakapatnam": "Visakhapatnam", "visakhapatnam": "Visakhapatnam",
    "vishakapatnam": "Visakhapatnam", "vishakhapatnam": "Visakhapatnam",
    "vsp": "Visakhapatnam",
    "hyd": "Hyderabad", "hyderbad": "Hyderabad", "hydrabad": "Hyderabad",
    "hyderabad": "Hyderabad",
    "banglore": "Bangalore", "bengaluru": "Bangalore", "bangalore": "Bangalore",
    "bombay": "Mumbai", "mumbai": "Mumbai",
    "new delhi": "Delhi", "delhi": "Delhi",
    "chennai": "Chennai", "madras": "Chennai",
    "vijaywada": "Vijayawada", "vijayawada": "Vijayawada",
}


def clean_text_columns(df):
    df = df.copy()
    for col in df.columns:
        if is_text_column(df[col]):
            # Remember real nulls so they are not turned into the text "Nan"
            null_mask = df[col].isna()
            text = df[col].astype(str).str.strip()
            text = text.str.replace(r"\s+", " ", regex=True)
            null_mask = null_mask | text.eq("")
            if "city" in str(col).lower():
                lower_values = text.str.lower().str.strip()
                text = lower_values.map(CITY_MAPPING).fillna(text.str.title())
            else:
                text = text.str.title()
            df[col] = text.mask(null_mask)
    return df


def convert_possible_numeric(df):
    df = df.copy()
    for col in df.columns:
        if is_text_column(df[col]):
            cleaned = (
                df[col].astype(str)
                .str.replace("₹", "", regex=False)
                .str.replace(",", "", regex=False)
                .str.replace("%", "", regex=False)
                .str.strip()
            )
            converted = pd.to_numeric(cleaned, errors="coerce")
            if converted.notnull().sum() > len(df) * 0.6:
                df[col] = converted
    return df


def detect_date_columns(df):
    df = df.copy()
    date_cols = []
    for col in df.columns:
        if is_text_column(df[col]):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                converted = pd.to_datetime(df[col], errors="coerce")
            if converted.notnull().sum() > len(df) * 0.6:
                df[col] = converted
                date_cols.append(col)
        elif pd.api.types.is_datetime64_any_dtype(df[col]):
            date_cols.append(col)
    return df, date_cols


def fill_null_values(df):
    df = df.copy()
    for col in list(df.columns):
        null_percent = df[col].isnull().mean() * 100
        if null_percent == 100:
            df = df.drop(columns=[col])
        elif pd.api.types.is_numeric_dtype(df[col]):
            df[col] = df[col].fillna(df[col].median())
        elif pd.api.types.is_datetime64_any_dtype(df[col]):
            df[col] = df[col].ffill().bfill()
        else:
            mode_value = df[col].mode()
            df[col] = df[col].fillna(mode_value[0] if not mode_value.empty else "Unknown")
    return df


def clean_dataset(df):
    df = df.drop_duplicates()
    df = clean_text_columns(df)
    df = convert_possible_numeric(df)
    df, _ = detect_date_columns(df)
    df = fill_null_values(df)
    return df


def get_column_types(df):
    numeric_cols = df.select_dtypes(include=["number"]).columns.tolist()
    date_cols = df.select_dtypes(include=["datetime", "datetimetz"]).columns.tolist()
    categorical_cols = [c for c in df.columns if c not in numeric_cols and c not in date_cols]
    return numeric_cols, categorical_cols, date_cols


def get_dataframe_info(df):
    buffer = io.StringIO()
    df.info(buf=buffer)
    return buffer.getvalue()


def make_json_safe_df(df):
    safe_df = df.copy()
    for col in safe_df.columns:
        if pd.api.types.is_datetime64_any_dtype(safe_df[col]):
            safe_df[col] = safe_df[col].astype(str)
    return safe_df.head(10).astype(str).to_dict(orient="records")


def find_best_value_column(numeric_cols):
    priority = ["sales", "revenue", "order_amount", "total_amount", "amount",
                "profit", "app_profit", "price", "unit_price", "quantity"]
    for word in priority:
        for col in numeric_cols:
            if word in str(col).lower():
                return col
    return numeric_cols[0] if numeric_cols else None


# ======================================================
# JSON HELPERS
# ======================================================

def readable_dates(df):
    """Datetime columns as text: 2026-03-19, or 2026-03-19 14:05:00 when a time is present."""
    out = df.copy()
    for col in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[col]):
            s = out[col]
            has_time = bool(((s.dt.hour != 0) | (s.dt.minute != 0) | (s.dt.second != 0)).fillna(False).any())
            out[col] = s.dt.strftime("%Y-%m-%d %H:%M:%S" if has_time else "%Y-%m-%d")
    return out


def table_payload(df, with_index=False, index_name=""):
    """DataFrame -> {"columns": [...], "rows": [[...], ...]} that JSON can carry (NaN -> null)."""
    df = readable_dates(df)
    data = json.loads(df.to_json(orient="split", date_format="iso", default_handler=str))
    columns = [str(c) for c in data["columns"]]
    rows = data["data"]
    if with_index:
        columns = [index_name] + columns
        rows = [[idx] + row for idx, row in zip(data["index"], rows)]
    return {"columns": columns, "rows": rows}


def series_list(series):
    return json.loads(series.to_json(orient="values", date_format="iso", default_handler=str))


def to_py(value):
    if hasattr(value, "item"):
        return value.item()
    return value


# ======================================================
# DATASET STRUCTURE AND PROFILE (computed over every row)
# ======================================================

def _r(v, nd=2):
    """Round floats for compact JSON; leave other values alone."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    if pd.isna(f):
        return None
    return int(f) if f.is_integer() else round(f, nd)


def column_role(df, col, numeric_cols, date_cols):
    s = df[col]
    n = len(s)
    nunique = s.nunique(dropna=True)
    name = str(col).lower()
    id_like = any(k in name for k in ("id", "code", "no", "number", "key"))
    if col in date_cols:
        return "Date"
    if col in numeric_cols:
        if id_like and nunique >= 0.9 * n:
            return "ID"
        if nunique <= 10 and not any(k in name for k in ("amount", "sales", "price", "revenue", "profit")):
            return "Measure (few values)"
        return "Measure"
    if nunique >= 0.9 * n and n > 20:
        return "ID" if id_like or s.astype(str).str.len().median() < 25 else "Free text"
    if nunique <= max(50, 0.05 * n):
        return "Dimension"
    return "High-cardinality text"


def build_structure(df, original):
    numeric_cols, categorical_cols, date_cols = get_column_types(df)
    rows = []
    for col in df.columns:
        s = df[col]
        kind = "Numeric" if col in numeric_cols else "Date" if col in date_cols else "Categorical"
        before_nulls = int(original[col].isnull().sum()) if col in original.columns else None
        entry = {
            "column": str(col),
            "type": kind,
            "role": column_role(df, col, numeric_cols, date_cols),
            "original_dtype": str(original[col].dtype) if col in original.columns else "",
            "cleaned_dtype": str(s.dtype),
            "unique": int(s.nunique(dropna=True)),
            "nulls_before": before_nulls,
            "nulls_after": int(s.isnull().sum()),
        }
        if kind == "Numeric":
            entry["range"] = f"{_r(s.min())} to {_r(s.max())}"
        elif kind == "Date":
            entry["range"] = f"{s.min():%Y-%m-%d} to {s.max():%Y-%m-%d}" if s.notna().any() else ""
        else:
            top = s.value_counts().head(1)
            entry["range"] = f"most common: {top.index[0]} ({int(top.iloc[0])})" if not top.empty else ""
        uniq = s.dropna().unique()[:3]
        if kind == "Numeric":
            examples = [str(_r(v)) for v in uniq]
        elif kind == "Date":
            examples = [pd.Timestamp(v).strftime("%Y-%m-%d") for v in uniq]
        else:
            examples = [str(v) for v in uniq]
        entry["examples"] = ", ".join(e[:30] for e in examples)
        rows.append(entry)

    ids = [r["column"] for r in rows if r["role"] == "ID"]
    dims = [r["column"] for r in rows if r["role"] == "Dimension"]
    measures = [r["column"] for r in rows if r["role"].startswith("Measure")]
    dates = [r["column"] for r in rows if r["role"] == "Date"]
    if ids:
        grain = f"One row per {ids[0]} (unique for {df[ids[0]].nunique()} of {len(df)} rows)"
    elif dims and dates:
        grain = f"One row per record of {', '.join(dims[:2])} on a {dates[0]} (no unique ID column)"
    else:
        grain = "One row per record (no unique ID column found)"
    date_range = None
    if dates:
        d = df[dates[0]].dropna()
        if not d.empty:
            date_range = f"{d.min():%Y-%m-%d} to {d.max():%Y-%m-%d} ({(d.max() - d.min()).days} days) in {dates[0]}"

    summary = {
        "rows": int(len(df)), "columns": int(df.shape[1]),
        "rows_original": int(len(original)), "columns_original": int(original.shape[1]),
        "grain": grain, "date_range": date_range,
        "ids": ids, "dimensions": dims, "measures": measures, "dates": dates,
        "memory_kb": round(df.memory_usage(deep=True).sum() / 1024, 1),
    }
    return summary, rows


def cleaning_log(original, cleaned):
    log = {
        "duplicate_rows_removed": int(original.duplicated().sum()),
        "rows_before": int(len(original)), "rows_after": int(len(cleaned)),
        "columns_dropped_all_empty": [str(c) for c in original.columns if c not in cleaned.columns],
        "type_changes": {}, "nulls_filled": {},
    }
    for col in cleaned.columns:
        if col in original.columns:
            if str(original[col].dtype) != str(cleaned[col].dtype):
                log["type_changes"][str(col)] = f"{original[col].dtype} -> {cleaned[col].dtype}"
            filled = int(original[col].isnull().sum())
            if filled:
                log["nulls_filled"][str(col)] = filled
    return log


def build_profile(df, original):
    """Statistics over all rows, compact enough to send to the AI."""
    numeric_cols, categorical_cols, date_cols = get_column_types(df)
    summary, structure = build_structure(df, original)
    value_col = find_best_value_column(numeric_cols)
    profile = {"summary": summary, "columns": structure, "cleaning": cleaning_log(original, df),
               "main_value_column": value_col}

    # numeric statistics and outliers (1.5 x IQR)
    num_stats = {}
    for col in numeric_cols[:25]:
        s = df[col].dropna()
        if s.empty:
            continue
        q1, q3 = s.quantile(0.25), s.quantile(0.75)
        iqr = q3 - q1
        outliers = int(((s < q1 - 1.5 * iqr) | (s > q3 + 1.5 * iqr)).sum()) if iqr > 0 else 0
        num_stats[str(col)] = {
            "sum": _r(s.sum()), "mean": _r(s.mean()), "median": _r(s.median()), "std": _r(s.std()),
            "min": _r(s.min()), "q1": _r(q1), "q3": _r(q3), "max": _r(s.max()),
            "skew": _r(s.skew()), "zeros": int((s == 0).sum()), "outliers_iqr": outliers,
        }
    profile["numeric_stats"] = num_stats

    # category distributions
    cat_stats = {}
    for col in categorical_cols[:20]:
        vc = df[col].value_counts()
        cat_stats[str(col)] = {
            "unique": int(vc.size),
            "top_values": {str(k): int(v) for k, v in vc.head(10).items()},
            "top_share_pct": _r(100 * vc.iloc[0] / len(df)) if vc.size else None,
        }
    profile["category_stats"] = cat_stats

    # main measure split by each low-cardinality dimension
    if value_col:
        total = df[value_col].sum()
        breakdowns = {}
        for col in categorical_cols:
            n = df[col].nunique()
            if 2 <= n <= 60:
                g = df.groupby(col)[value_col].agg(["sum", "mean", "count"]).sort_values("sum", ascending=False)
                breakdowns[str(col)] = {
                    "groups": int(n),
                    "top": [{"name": str(i), "sum": _r(r["sum"]), "share_pct": _r(100 * r["sum"] / total) if total else None,
                             "mean": _r(r["mean"]), "count": int(r["count"])} for i, r in g.head(8).iterrows()],
                    "bottom": [{"name": str(i), "sum": _r(r["sum"]), "mean": _r(r["mean"]), "count": int(r["count"])}
                               for i, r in g.tail(3).iterrows()] if n > 8 else [],
                }
            if len(breakdowns) >= 6:
                break
        profile["breakdowns_of_main_value"] = breakdowns

        # trend over time
        if date_cols:
            dcol = date_cols[0]
            t = df[[dcol, value_col]].dropna()
            if not t.empty:
                span = (t[dcol].max() - t[dcol].min()).days
                freq, label = ("D", "day") if span <= 62 else ("W", "week") if span <= 180 else ("M", "month")
                period = t[dcol].dt.to_period(freq)
                series = t.groupby(period)[value_col].sum()
                profile["trend"] = {
                    "date_column": dcol, "by": label,
                    "values": {str(k): _r(v) for k, v in series.tail(36).items()},
                    "first_period": str(series.index[0]), "last_period": str(series.index[-1]),
                    "best_period": str(series.idxmax()), "worst_period": str(series.idxmin()),
                }

    # strongest correlations
    if len(numeric_cols) >= 2:
        c = df[numeric_cols[:25]].corr()
        pairs = []
        cols = list(c.columns)
        for i in range(len(cols)):
            for j in range(i + 1, len(cols)):
                v = c.iloc[i, j]
                if pd.notna(v) and abs(v) >= 0.3:
                    pairs.append({"a": str(cols[i]), "b": str(cols[j]), "r": _r(v, 3)})
        profile["correlations_abs_ge_0_3"] = sorted(pairs, key=lambda p: -abs(p["r"]))[:10]

    profile["sample_rows"] = make_json_safe_df(df)
    return profile


# ======================================================
# AI CONNECTION (same as the Streamlit app)
# ======================================================

def raise_for_api_error(response):
    """Like raise_for_status, but keeps the provider's error message."""
    if response.ok:
        return
    try:
        body = response.json()
        detail = body.get("error", body)
        if isinstance(detail, dict):
            detail = detail.get("message", detail)
    except ValueError:
        detail = response.text[:300]
    raise ValueError(f"HTTP {response.status_code}: {detail}")


def call_ai_model(user_question, df, provider, original=None, model=None):
    profile = build_profile(df, original if original is not None else df)
    prompt = (
        f"Question: {user_question}\n\n"
        "Dataset profile (computed over every row of the cleaned dataset; sample_rows has up to 10 rows):\n"
        f"{json.dumps(profile, ensure_ascii=False, default=str)}"
    )

    if provider == "OpenAI":
        api_key = (os.getenv("OPENAI_API_KEY") or os.getenv("OPEN_API_KEY") or "").strip().strip('"').strip("'")
        if not api_key:
            raise ValueError("Set OPENAI_API_KEY in the .env file to use OpenAI.")
        response = requests.post(
            "https://api.openai.com/v1/responses",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model or OPENAI_MODEL, "instructions": AI_SYSTEM_PROMPT, "input": prompt},
            timeout=180,
        )
        raise_for_api_error(response)
        data = response.json()
        if data.get("output_text"):
            return data["output_text"]
        text_blocks = [
            block["text"]
            for item in data.get("output", [])
            for block in item.get("content", [])
            if block.get("type") == "output_text" and block.get("text")
        ]
        if text_blocks:
            return "\n".join(text_blocks)
        raise ValueError("OpenAI returned no text response.")

    if provider == "Anthropic":
        api_key = (os.getenv("ANTHROPIC_API_KEY") or os.getenv("CLAUDE_API_KEY") or "").strip().strip('"').strip("'")
        if not api_key:
            where = "found" if os.path.isfile(ENV_PATH) else "NOT found"
            raise ValueError(f"Set ANTHROPIC_API_KEY in the .env file to use Anthropic. "
                             f"The app looked for {ENV_PATH} and it was {where}. "
                             "Put .env in that folder (not .env.txt) and restart the app.")
        response = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            json={"model": model or ANTHROPIC_MODEL, "max_tokens": 4000, "system": AI_SYSTEM_PROMPT,
                  "messages": [{"role": "user", "content": prompt}]},
            timeout=180,
        )
        raise_for_api_error(response)
        data = response.json()
        text_blocks = [b["text"] for b in data.get("content", []) if b.get("type") == "text" and b.get("text")]
        if text_blocks:
            return "\n".join(text_blocks)
        raise ValueError("Anthropic returned no text response.")

    if provider == "Grok":
        api_key = (os.getenv("XAI_API_KEY") or os.getenv("GROK_API_KEY") or "").strip().strip('"').strip("'")
        if not api_key:
            where = "found" if os.path.isfile(ENV_PATH) else "NOT found"
            raise ValueError(f"Set XAI_API_KEY in the .env file to use Grok. "
                             f"The app looked for {ENV_PATH} and it was {where}.")
        headers = {"Authorization": f"Bearer {api_key}"}
        response = requests.post(
            "https://api.x.ai/v1/chat/completions",
            headers=headers,
            json={"model": model or XAI_MODEL, "max_tokens": 4000,
                  "messages": [{"role": "system", "content": AI_SYSTEM_PROMPT},
                               {"role": "user", "content": prompt}]},
            timeout=180,
        )
        if response.status_code in (400, 404) and "model" in response.text.lower():
            # Model name not available to this key: show which ones are
            try:
                models = requests.get("https://api.x.ai/v1/models", headers=headers, timeout=30).json()
                ids = [m.get("id") for m in models.get("data", []) if m.get("id")]
            except (requests.RequestException, ValueError):
                ids = []
            if ids:
                raise ValueError(f"Grok model '{model or XAI_MODEL}' is not available to this key. "
                                 f"Set XAI_MODEL in .env to one of: {', '.join(ids)}")
        raise_for_api_error(response)
        data = response.json()
        choices = data.get("choices") or []
        text = (choices[0].get("message", {}).get("content") if choices else "") or ""
        if text.strip():
            return text
        raise ValueError("Grok returned no text response.")

    raise ValueError(f"Unsupported AI provider: {provider}")


# ======================================================
# REPORT (same text as the Streamlit app)
# ======================================================

def build_report(df):
    numeric_cols, categorical_cols, _ = get_column_types(df)
    value_col = find_best_value_column(numeric_cols)
    if value_col:
        total_value = df[value_col].sum()
        avg_value = df[value_col].mean()
        what_happened = [
            f"Dataset has {df.shape[0]} rows and {df.shape[1]} columns.",
            f"Main business metric detected: {value_col}.",
            f"Total {value_col}: {round(float(total_value), 2)}.",
            f"Average {value_col}: {round(float(avg_value), 2)}.",
        ]
        if categorical_cols:
            top_cat_col = categorical_cols[0]
            top_data = (df.groupby(top_cat_col)[value_col].sum().reset_index()
                        .sort_values(value_col, ascending=False).head(1))
            if not top_data.empty:
                top_name = top_data.iloc[0][top_cat_col]
                top_value = top_data.iloc[0][value_col]
                what_happened.append(
                    f"Highest contribution is from {top_cat_col}: {top_name} with {round(float(top_value), 2)}.")
        future_action = [
            f"Track {value_col} weekly or monthly.",
            "Focus more on top-performing segments.",
            "Improve low-performing categories, cities, products, or customers.",
            "Check discount, cost, and profit performance.",
            "Use trend charts to identify decline early.",
        ]
    else:
        what_happened = ["Dataset was uploaded and cleaned.", "No numeric business metric was detected."]
        future_action = ["Add sales, revenue, profit, quantity, or amount column for better analysis."]
    return what_happened, future_action


# ======================================================
# PAGES
# ======================================================

@app.route("/")
def index():
    return render_template("index.html")


@app.get("/api/config")
def api_config():
    store = get_store()
    return jsonify({
        "openai_model": OPENAI_MODEL,
        "anthropic_model": ANTHROPIC_MODEL,
        "grok_model": XAI_MODEL,
        "has_data": bool(store and store["cleaned"] is not None),
        "filename": store["filename"] if store else None,
    })


# ---------- Upload ----------

@app.post("/api/upload")
def api_upload():
    file = request.files.get("file")
    if not file or not file.filename:
        return jsonify({"error": "Choose a CSV or Excel file to upload."}), 400
    try:
        df = read_file(file)
    except Exception as error:  # noqa: BLE001 - shown to the user, like st.error
        return jsonify({"error": f"Could not read the file: {error}"}), 400
    if df.empty:
        return jsonify({"error": "The uploaded file has no data rows."}), 400

    cleaned = clean_dataset(df)
    store = get_store(create=True)
    store.update({"original": df, "cleaned": cleaned, "filename": file.filename, "history": []})

    return jsonify({
        "message": "Dataset uploaded and cleaned successfully",
        "filename": file.filename,
        "metrics": {
            "rows": int(df.shape[0]),
            "columns": int(df.shape[1]),
            "duplicates_before": int(df.duplicated().sum()),
            "duplicates_after": int(cleaned.duplicated().sum()),
            "rows_after": int(cleaned.shape[0]),
            "columns_after": int(cleaned.shape[1]),
        },
        "original_preview": table_payload(df.head(20)),
        "cleaned_preview": table_payload(cleaned.head(20)),
    })


@app.get("/api/download/<fmt>")
def api_download(fmt):
    store, err = require_data()
    if err:
        return err
    df = store["cleaned"]
    stem = os.path.splitext(store["filename"] or "dataset")[0]
    if fmt == "csv":
        data = df.to_csv(index=False).encode("utf-8-sig")
        return send_file(io.BytesIO(data), mimetype="text/csv",
                         as_attachment=True, download_name=f"{stem}_cleaned.csv")
    if fmt == "xlsx":
        out = io.BytesIO()
        df.to_excel(out, index=False)
        out.seek(0)
        return send_file(out, as_attachment=True, download_name=f"{stem}_cleaned.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return jsonify({"error": "Format must be csv or xlsx."}), 400


# ---------- Data View ----------

@app.get("/api/columns")
def api_columns():
    store, err = require_data()
    if err:
        return err
    df = store["cleaned"]
    numeric_cols, categorical_cols, date_cols = get_column_types(df)
    # Suggested grouping column: the categorical column with the fewest distinct values (at least 2)
    nunique = {str(c): int(df[c].nunique()) for c in categorical_cols}
    candidates = [c for c in categorical_cols if nunique[str(c)] >= 2]
    suggested = min(candidates, key=lambda c: nunique[str(c)]) if candidates else (categorical_cols or date_cols or [None])[0]
    return jsonify({"all": [str(c) for c in df.columns], "numeric": numeric_cols,
                    "categorical": categorical_cols, "date": date_cols,
                    "suggested_group": suggested,
                    "suggested_value": find_best_value_column(numeric_cols)})


@app.get("/api/data")
def api_data():
    store, err = require_data()
    if err:
        return err
    df = store["cleaned"]
    page = max(int(request.args.get("page", 1)), 1)
    size = min(max(int(request.args.get("size", 50)), 10), 500)
    pages = max((len(df) + size - 1) // size, 1)
    page = min(page, pages)
    chunk = df.iloc[(page - 1) * size: page * size]
    return jsonify({"table": table_payload(chunk), "page": page, "pages": pages, "total": int(len(df))})


@app.get("/api/overview")
def api_overview():
    store, err = require_data()
    if err:
        return err
    df, original = store["cleaned"], store["original"]
    numeric_cols, categorical_cols, date_cols = get_column_types(df)

    describe_num = table_payload(df.describe().round(4), with_index=True) if numeric_cols else None
    describe_cat = table_payload(df[categorical_cols].describe(), with_index=True) if categorical_cols else None
    corr = None
    if len(numeric_cols) >= 2:
        c = df[numeric_cols].corr().round(3)
        corr = {"labels": [str(x) for x in c.columns], "matrix": json.loads(c.to_json(orient="values")),
                "table": table_payload(c, with_index=True)}

    def nulls(frame):
        s = frame.isnull().sum()
        return {"columns": ["Column", "Null Count"], "rows": [[str(k), int(v)] for k, v in s.items()]}

    return jsonify({
        "info": get_dataframe_info(df),
        "types": {"numeric": numeric_cols, "categorical": categorical_cols, "date": date_cols},
        "describe_numeric": describe_num,
        "describe_categorical": describe_cat,
        "correlation": corr,
        "nulls_before": nulls(original),
        "nulls_after": nulls(df),
        "duplicates_before": int(original.duplicated().sum()),
        "duplicates_after": int(df.duplicated().sum()),
    })


@app.get("/api/structure")
def api_structure():
    store, err = require_data()
    if err:
        return err
    summary, columns = build_structure(store["cleaned"], store["original"])
    log = cleaning_log(store["original"], store["cleaned"])
    return jsonify({"summary": summary, "columns": columns, "cleaning": log})


# ---------- Pivot Charts ----------

@app.post("/api/pivot")
def api_pivot():
    store, err = require_data()
    if err:
        return err
    df = store["cleaned"]
    body = request.get_json(force=True)
    row_col, value_col, agg = body.get("row"), body.get("value"), body.get("agg", "sum")
    if row_col not in df.columns or value_col not in df.columns:
        return jsonify({"error": "Choose valid columns."}), 400
    if agg not in ("sum", "mean", "count", "max", "min"):
        return jsonify({"error": "Unknown aggregation."}), 400
    pivot = getattr(df.groupby(row_col)[value_col], agg)().reset_index()
    pivot = pivot.sort_values(value_col, ascending=False).head(20)
    return jsonify({
        "table": table_payload(pivot),
        "x": series_list(pivot[row_col]),
        "y": series_list(pivot[value_col]),
        "title": f"{agg} of {value_col} by {row_col}",
        "pie_title": f"{row_col} Contribution by {value_col}",
    })


# ---------- Graphs ----------

@app.post("/api/chart")
def api_chart():
    store, err = require_data()
    if err:
        return err
    df = store["cleaned"]
    _, _, date_cols = get_column_types(df)
    body = request.get_json(force=True)
    kind = body.get("type")
    x_col = body.get("x")
    y_col = body.get("y") if body.get("y") not in (None, "", "None") else None
    color_col = body.get("color") if body.get("color") not in (None, "", "None") else None

    for col in (x_col, y_col, color_col):
        if col is not None and col not in df.columns:
            return jsonify({"error": f"Unknown column: {col}"}), 400

    if kind in ("Bar", "Line", "Pie", "Scatter", "Box") and y_col is None:
        return jsonify({"info": f"Select a Y column to draw the {kind} chart."})
    if kind in ("Bar", "Line", "Pie") and x_col == y_col:
        return jsonify({"warning": "X and Y columns must be different for this chart type."})

    if kind == "Bar":
        data = (df.groupby(x_col)[y_col].sum().reset_index()
                .sort_values(y_col, ascending=False).head(20))
        return jsonify({"x": series_list(data[x_col]), "y": series_list(data[y_col]),
                        "title": f"{y_col} by {x_col}"})
    if kind == "Line":
        temp = df.copy()
        if x_col in date_cols:
            temp[x_col] = pd.to_datetime(temp[x_col], errors="coerce")
            temp = temp.dropna(subset=[x_col])
        data = temp.groupby(x_col)[y_col].sum().reset_index().sort_values(x_col)
        return jsonify({"x": series_list(data[x_col]), "y": series_list(data[y_col]),
                        "title": f"{y_col} Trend by {x_col}"})
    if kind == "Pie":
        data = (df.groupby(x_col)[y_col].sum().reset_index()
                .sort_values(y_col, ascending=False).head(10))
        return jsonify({"x": series_list(data[x_col]), "y": series_list(data[y_col]),
                        "title": f"{x_col} Contribution"})
    if kind in ("Scatter", "Histogram", "Box"):
        cols = [c for c in dict.fromkeys([x_col, y_col, color_col]) if c is not None]
        sample = df[cols]
        sampled = len(sample) > MAX_CHART_ROWS
        if sampled:
            sample = sample.sample(MAX_CHART_ROWS, random_state=0)
        titles = {"Scatter": f"{x_col} vs {y_col}", "Histogram": f"Distribution of {x_col}",
                  "Box": f"{y_col} by {x_col}"}
        return jsonify({
            "x": series_list(sample[x_col]),
            "y": series_list(sample[y_col]) if y_col else None,
            "color": series_list(sample[color_col].astype(str)) if color_col else None,
            "title": titles[kind],
            "sampled": sampled, "rows": int(len(sample)),
        })
    return jsonify({"error": f"Unknown chart type: {kind}"}), 400


# ---------- Report ----------

@app.get("/api/report")
def api_report():
    store, err = require_data()
    if err:
        return err
    what_happened, future_action = build_report(store["cleaned"])
    return jsonify({"what_happened": what_happened, "future_action": future_action})


@app.get("/api/report/download")
def api_report_download():
    store, err = require_data()
    if err:
        return err
    what_happened, future_action = build_report(store["cleaned"])
    text = ("What Happened:\n" + "\n".join(f"- {line}" for line in what_happened) +
            "\n\n\nWhat To Do For Future:\n" + "\n".join(f"- {line}" for line in future_action) + "\n")
    return send_file(io.BytesIO(text.encode("utf-8")), mimetype="text/plain",
                     as_attachment=True, download_name="business_report.txt")


# ---------- AI Helper ----------

@app.post("/api/ai")
def api_ai():
    store, err = require_data()
    if err:
        return err
    body = request.get_json(force=True)
    question = (body.get("question") or "").strip()
    provider = body.get("provider", "Grok")
    model = (body.get("model") or "").strip() or None
    if not question:
        return jsonify({"warning": "Enter your question"}), 400
    try:
        answer = call_ai_model(question, store["cleaned"], provider, store["original"], model)
    except (requests.RequestException, ValueError) as error:
        return jsonify({"error": f"AI request failed: {error}"}), 502
    store["history"].append({"question": question, "answer": answer,
                             "provider": f"{provider} · {model}" if model else provider})
    return jsonify({"answer": answer, "history": store["history"]})


MODEL_CACHE = {}


def _key(*names):
    for n in names:
        v = (os.getenv(n) or "").strip().strip('"').strip("'")
        if v:
            return v
    return ""


@app.get("/api/models")
def api_models():
    """Models the configured key can use, fetched from the provider (cached)."""
    provider = request.args.get("provider", "Grok")
    defaults = {"Grok": XAI_MODEL, "OpenAI": OPENAI_MODEL, "Anthropic": ANTHROPIC_MODEL}
    default = defaults.get(provider)
    if provider in MODEL_CACHE and request.args.get("refresh") != "1":
        return jsonify({"models": MODEL_CACHE[provider], "default": default})
    try:
        if provider == "Grok":
            key = _key("XAI_API_KEY", "GROK_API_KEY")
            if not key:
                return jsonify({"models": [default], "default": default, "error": "XAI_API_KEY is not set in .env"})
            r = requests.get("https://api.x.ai/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=20)
        elif provider == "OpenAI":
            key = _key("OPENAI_API_KEY", "OPEN_API_KEY")
            if not key:
                return jsonify({"models": [default], "default": default, "error": "OPENAI_API_KEY is not set in .env"})
            r = requests.get("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=20)
        elif provider == "Anthropic":
            key = _key("ANTHROPIC_API_KEY", "CLAUDE_API_KEY")
            if not key:
                return jsonify({"models": [default], "default": default, "error": "ANTHROPIC_API_KEY is not set in .env"})
            r = requests.get("https://api.anthropic.com/v1/models",
                             headers={"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=20)
        else:
            return jsonify({"error": "Unknown provider"}), 400
        raise_for_api_error(r)
        ids = sorted({m.get("id") for m in r.json().get("data", []) if m.get("id")}, reverse=True)
        if provider == "OpenAI":
            ids = [i for i in ids if i.startswith(("gpt", "o"))]
        if provider == "Grok":
            ids = [i for i in ids if "image" not in i and "video" not in i and "imagine" not in i] or ids
        if default and default not in ids:
            ids = [default] + ids
        MODEL_CACHE[provider] = ids
        return jsonify({"models": ids, "default": default})
    except (requests.RequestException, ValueError) as error:
        return jsonify({"models": [default], "default": default, "error": f"Could not load models: {error}"})


@app.get("/api/ai/history")
def api_ai_history():
    store = get_store()
    return jsonify({"history": store["history"] if store else []})


@app.errorhandler(413)
def too_large(_):
    return jsonify({"error": f"File is larger than {app.config['MAX_CONTENT_LENGTH'] // (1024 * 1024)} MB."}), 413


if __name__ == "__main__":
    print("=" * 60)
    print(env_status())
    print("=" * 60)
    app.run(host=os.getenv("HOST", "127.0.0.1"), port=int(os.getenv("PORT", "5000")),
            debug=os.getenv("FLASK_DEBUG", "0") == "1")
