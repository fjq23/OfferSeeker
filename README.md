# Admissions Monitor

This repository now contains:

- `admissions_monitor.py`: crawler and structuring pipeline
- `server.py`: backend service with daily scheduling and APIs
- `web/`: frontend dashboard

Run the crawler directly:

```bash
playwright install chromium
python admissions_monitor.py
```

Run the web service locally:

```bash
python server.py
```

Optional knobs:

```bash
SEARCH_RESULTS_LIMIT=8 BING_MAX_PAGES=3 python admissions_monitor.py
```

What it does:

- Collects Zhihu and Xiaohongshu posts about AI faculty groups recruiting interns / RAs / students at the target institutes.
- Uses Playwright headless Chromium to search Bing directly.
- Builds `site:`-restricted Bing queries for Zhihu and Xiaohongshu, then extracts titles, URLs, and snippets from the results page.
- Scores posts with institution + recruitment + faculty-group signals such as `老师` / `导师` / `课题组` / `实验室` / `实习生` / `科研助理` / `RA`.
- Opens matched result pages again and structures the extracted content into `老师` / `学校` / `联系方式` / `研究方向` / `其他说明`.
- Keeps the existing scoring, deduplication, history, and report generation pipeline.
- Maintains `今日新增` and `历史消息` views from the stored dataset.
- Provides search, school / platform classification, pagination, and manual refresh in the frontend.
- Runs one scheduled refresh per day in the backend.
- Ignores common `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` environment proxies by default.
- Stores history in `data/history.json`.
- Writes `output/all_items.csv`, `output/new_items.csv`, `output/report.html`, and `output/dashboard.json`.

Notes:

- The script runs headless by default and does not open an interactive browser window.
- If Chromium is not installed for Playwright yet, run `playwright install chromium`, or point `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to a system Chromium binary.
- If your VPN is system-wide at the OS level, the script cannot bypass it by itself.

Backend environment:

- `HOST`, `PORT`: bind address for `server.py`
- `ENABLE_SCHEDULER=1`: enable daily scheduled refresh
- `SCHEDULE_HOUR=9`, `SCHEDULE_MINUTE=0`: daily refresh time
- `AUTO_REFRESH_ON_START=1`: trigger one refresh when the service starts
- `APP_TIMEZONE=Asia/Shanghai`: timezone for today/history split and scheduler

Main API endpoints:

- `GET /api/status`: summary, categories, scheduler state
- `GET /api/items?view=today|history|all&q=...&platform=...&school=...&teacher=...`
- `POST /api/refresh`: start a background refresh immediately

Docker deployment in mainland China:

Build and run:

```bash
docker compose up --build -d
```

If your server uses the legacy Compose binary instead of the plugin:

```bash
docker-compose up --build -d
```

The provided `Dockerfile`:

- uses Tsinghua Debian / PyPI mirrors
- installs system `chromium` instead of downloading a Playwright browser bundle
- exposes the dashboard on port `8000`
- persists crawler data with mounted `data/` and `output/` directories

Open:

```text
http://your-server-ip:8000
```

Google Sites:

- New Google Sites is not a good direct publish target from script.
- The script can optionally sync to Google Sheets.
- Then you embed that sheet into Google Sites once.

Google Sheets setup:

1. Create a Google Sheet.
2. Create a Google service account JSON key.
3. Share the sheet with the service-account email as editor.
4. Create a sheet tab named `Results`.
5. Run:

```bash
export GOOGLE_SHEET_ID="your-sheet-id"
export GOOGLE_SERVICE_ACCOUNT_JSON="/absolute/path/to/service_account.json"
python admissions_monitor.py
```
