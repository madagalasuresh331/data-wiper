# Data Wiper

A web app for cleaning CSV and Excel datasets, then exploring, charting and reporting on them.
Flask (Python) back end, plain HTML/CSS/JavaScript front end, Plotly charts (bundled, works offline).

## Run it

```bash
cd data_wiper
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env        # macOS/Linux: cp .env.example .env
python app.py
```

Open **http://127.0.0.1:5000** in your browser.

## Pages

| Page | What it does |
|---|---|
| 📤 Upload | Drag-and-drop or browse a `.csv` / `.xlsx`. Cleans it, shows rows, columns, duplicates before/after, original and cleaned previews, and lets you download the cleaned file as CSV or Excel. |
| 🧹 Data View | Tabs: Cleaned Data (paged), Structure (what one row is, each column's type and role, ranges, what the cleaning changed), Info, Describe, Correlation (table + heatmap), Null Values (before/after), Duplicates. |
| 📊 Pivot Charts | 1–5 pivots: rows, values, aggregation (sum/mean/count/max/min), Bar/Line/Pie, top 20. |
| 📈 Graphs | 1–5 charts: Bar, Line, Pie, Scatter, Histogram, Box, with optional colour column. |
| 📝 Report | "What Happened" and "What To Do For Future", downloadable as `business_report.txt`. |
| 🤖 AI Helper | One-click Full insight report, Dataset structure, Key insights, Trends, Data quality, or your own question to Grok (xAI), OpenAI or Anthropic; keeps a history for the session. |

## What the cleaning does

1. Removes duplicate rows.
2. Trims and collapses spaces in text, Title-cases text, and fixes city names
   (vizag/vsp → Visakhapatnam, hyd → Hyderabad, banglore/bengaluru → Bangalore,
   bombay → Mumbai, new delhi → Delhi, madras → Chennai, vijaywada → Vijayawada).
3. Turns text like `₹1,200`, `15%` into numbers when more than 60% of a column converts.
4. Detects date columns the same way (more than 60% parse as dates).
5. Fills nulls: numbers with the median, text with the most common value, dates forward/backward.
   Columns that are completely empty are dropped.

## AI Helper

Put `XAI_API_KEY` (Grok), `OPENAI_API_KEY` and/or `ANTHROPIC_API_KEY` in `.env`. Model names come from
`XAI_MODEL`, `OPENAI_MODEL` and `ANTHROPIC_MODEL`. Keys stay on the server and are never sent to the browser.

The AI does not get the whole file. It gets a profile that the server computes over **every row**:
the structure (what one row is, column types and roles, date range), the cleaning log, numeric
statistics with outlier counts, the top values of each category, the main measure split by each
category (totals, shares, averages), the trend over time, the strongest correlations, and a
10-row sample. That is what lets it explain real insights with real numbers.

## Notes

- Uploaded data is kept in the server's memory per browser session, and is lost when the
  server restarts. This suits one person or a small team on one server process.
- To share it on a network, set `HOST=0.0.0.0` and run behind a production server,
  for example `pip install waitress` then `waitress-serve --port=5000 app:app`.
  Use a single process, because the data lives in memory.
- Upload limit is `MAX_UPLOAD_MB` (default 50 MB).

## Files

```
data_wiper/
├── app.py                 Flask server: cleaning, API, AI calls
├── templates/index.html   Page layout
├── static/css/style.css   Dark / light theme and layout
├── static/js/app.js       Pages, tables, charts, uploads
├── static/vendor/plotly.min.js
├── requirements.txt
├── .env.example
└── README.md
```
