# User Manual — Research Paper Downloader

> **Version 1.0** · Companion to `download_papers.py` and `download_papers_ui.html`

---

## Table of Contents

1. [Overview](#1-overview)
2. [Prerequisites](#2-prerequisites)
3. [Installation & Setup](#3-installation--setup)
4. [Configuration — Section 1](#4-configuration--section-1)
5. [Inputting References — Section 2](#5-inputting-references--section-2)
6. [Running a Download Session — Section 3](#6-running-a-download-session--section-3)
7. [Reviewing Results — Section 4](#7-reviewing-results--section-4)
8. [Exporting & Reporting — Section 5](#8-exporting--reporting--section-5)
9. [Troubleshooting](#9-troubleshooting)
10. [FAQ](#10-faq)
11. [License](#11-license)

---

## 1. Overview

**Research Paper Downloader** is a two-part tool that takes a list of academic references in APA format and automatically locates and downloads the corresponding open-access PDF files.

The project consists of two components that can be used independently or together:

| Component | File | What it does |
|---|---|---|
| **Python Script** | `download_papers.py` | Runs in your terminal. Resolves DOIs, finds PDF URLs, downloads files to disk, and writes a CSV audit log. |
| **Browser UI** | `download_papers_ui.html` | Opens in any browser. Provides a visual interface for parsing references, resolving DOIs via the Crossref API, finding PDF links via Unpaywall, and exporting results as CSV. |

### Who is this for?

This tool is designed for researchers, academics, PhD students, librarians, and anyone who regularly needs to collect a batch of research papers and wants to automate the tedious process of finding, downloading, and organising them.

### What problem does it solve?

Manually searching for and downloading research papers one by one is time-consuming and error-prone. This tool accepts a plain list of APA-formatted references — the kind that appears at the end of any academic paper — and handles everything automatically: it resolves each reference to a DOI via the Crossref API, checks Unpaywall for a legal open-access PDF, falls back to DOI.org redirect detection and Google Scholar scraping if needed, and saves every PDF to a local folder named with the reference number so the files are always in the same order as your input list.

---

## 2. Prerequisites

### For the Browser UI (`download_papers_ui.html`)

- Any modern web browser: **Chrome 90+**, **Firefox 90+**, **Safari 15+**, or **Edge 90+**
- An internet connection (the UI calls the Crossref and Unpaywall APIs live)
- A valid **email address** to provide to the Unpaywall API (required by their Terms of Service — a real address, not a placeholder)
- No installation, no build step, no server required

### For the Python Script (`download_papers.py`)

- **Python 3.8 or later** — check with `python3 --version`
- **pip** — comes bundled with Python
- The following third-party Python packages (install with the single command below):

```bash
pip install habanero requests tqdm
```

| Package | Purpose |
|---|---|
| `habanero` | Python wrapper for the Crossref REST API |
| `requests` | HTTP client for downloading PDFs and querying APIs |
| `tqdm` | Progress bar displayed in the terminal |

All other modules used (`difflib`, `csv`, `os`, `re`, `time`, `argparse`, `logging`, `urllib.parse`) are part of the Python standard library and require no installation.

- A valid email address for the Unpaywall API (set in the configuration block or passed via `--email`)
- An internet connection

---

## 3. Installation & Setup

### Option A — Clone from GitHub (recommended)

```bash
git clone https://github.com/sajidalikhanphd/research-paper-downloader-using-references.git
cd research-paper-downloader-using-references
```

### Option B — Download a ZIP

1. Go to the repository page: `https://github.com/sajidalikhanphd/research-paper-downloader-using-references`
2. Click the green **Code** button → **Download ZIP**
3. Extract the ZIP to a folder of your choice

### Using the Browser UI

Once you have the files, open the UI in your browser:

```bash
# macOS
open download_papers_ui.html

# Windows
start download_papers_ui.html

# Linux
xdg-open download_papers_ui.html
```

> **Important for Chrome and Safari users:** Some browsers block `fetch()` calls to external APIs (`api.crossref.org`, `api.unpaywall.org`) when the page is opened directly from disk via a `file://` URL. If the Download All PDFs button produces CORS errors in the browser console, serve the file over a local HTTP server instead:
>
> ```bash
> python3 -m http.server 8080
> # Then open: http://localhost:8080/download_papers_ui.html
> ```

### Using the Python Script

Install dependencies (one time only):

```bash
pip install habanero requests tqdm
```

Run the script:

```bash
python3 download_papers.py
```

Or with your own references file and email:

```bash
python3 download_papers.py --input my_refs.txt --email you@university.edu
```

---

## 4. Configuration — Section 1

The **Configuration** panel is the first section of the browser UI and controls how the tool communicates with external APIs.

### Fields

| Field | Default | Description |
|---|---|---|
| **Unpaywall API Email** | *(empty)* | **Required.** A real, valid email address. The Unpaywall API Terms of Service require all requests to include a contact email. Using a fake or placeholder email (e.g. `example.com`) causes the API to return a `422 Unprocessable Entity` error and no PDF URLs will be found. |
| **Output Folder Label** | `./downloaded_papers` | A display label only. Because browsers cannot write files directly to your filesystem, this field is informational — it shows the folder path that the Python script will use. It has no effect on the browser UI's behaviour. |
| **Request Delay (seconds)** | `1` | The number of seconds to wait between processing each reference during a Download All PDFs run. Increasing this value reduces the risk of being rate-limited by Crossref or Unpaywall. The minimum recommended value is `1`. |
| **Max Retries per Request** | `3` | The number of times the UI will retry a failed API call (e.g. due to a timeout or a `5xx` server error) before giving up and marking the reference as Not Found. Retries use exponential backoff: the wait between each attempt doubles (600 ms, 1200 ms, 2400 ms). |

### Saving Configuration

Click the **Save Config** button. All four values are written to the browser's `localStorage` under the key `dpui_config`. The next time you open `download_papers_ui.html` in the same browser, the saved values are loaded automatically. A green "✓ Saved to localStorage" confirmation appears briefly below the button.

### Configuring the Python Script

For the Python script, set the same values in the `# ── CONFIGURATION ──` block near the top of `download_papers.py`, or pass them as command-line flags:

```bash
python3 download_papers.py \
  --input  references.txt \
  --output ./downloaded_papers \
  --email  you@university.edu \
  --delay  1.5 \
  --retries 3
```

---

## 5. Inputting References — Section 2

### Pasting References Manually

Click inside the large monospace textarea in Section 2 and paste your APA-formatted references, **one per line**. Blank lines are ignored automatically.

A typical APA reference looks like this:

```
LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature, 521(7553), 436–444.
```

The tool extracts three components from each reference using the same regex logic as the Python script:

- **Authors** — everything before the `(YYYY)` year block
- **Year** — the four-digit year in parentheses
- **Title** — the first sentence immediately following the year block, up to the next period followed by a space

If a reference does not contain a parseable year block (e.g. it is malformed or uses a non-standard format), the entire reference string is used as the title for the Crossref query, which serves as a best-effort fallback.

### Supported Reference Formats

The APA parser is optimised for standard APA 6th and 7th edition formatting. It will also produce a reasonable result for:

- **APA with DOI appended** — `… https://doi.org/10.xxxx/yyyy` — the DOI in the URL is not extracted by the parser, but Crossref will still find the correct DOI from the title
- **Shortened or informal citations** — e.g. `Vaswani et al. (2017). Attention is all you need.` — the parser extracts the title correctly as long as the `(YYYY).` pattern is present
- **References with subtitles** — the title extractor captures everything up to the first `. ` (period followed by space), so subtitles separated by a colon are preserved in full

The tool does **not** natively parse BibTeX (`.bib` files) or raw DOIs/arXiv IDs. If you have references in one of those formats, convert them to APA first using a reference manager (Zotero, Mendeley, EndNote) or an online converter.

### Live Line Counter

Below the textarea, a live counter updates as you type or paste: **"Lines: N non-empty references"**. This gives you an immediate count of how many references will be processed.

### Loading from a `.txt` File

Click the **Load from File** button. A native file picker opens. Select any plain-text file (`.txt`) containing your APA references, one per line. The file's contents replace the current textarea contents. The line counter updates immediately. The same file can be loaded again at any time by clicking the button again.

### Saving References to localStorage

Click **Save to localStorage** to persist the current textarea contents under the key `dpui_refs` in your browser's localStorage. The references will be reloaded automatically the next time you open the page.

### Clearing the Textarea

Click the **Clear** button to empty the textarea. This does not affect the localStorage copy.

---

## 6. Running a Download Session — Section 3

### Parse & Preview

Click **Parse & Preview** to run the APA parser on all references in the textarea **without making any API calls**. The Results Table (Section 4) is immediately populated with one row per reference, showing the extracted Title, Authors, and Year. All rows display a grey **Pending** status badge. This is useful for checking that the parser has correctly extracted titles before committing to a full download run.

### Download All PDFs

Click the green **Download All PDFs** button to start a full resolution and download run. The button is disabled for the duration of the run to prevent duplicate submissions.

For each reference, the following cascade of steps is executed in order:

1. **APA Parse** — Title, authors, and year are extracted from the reference string.
2. **Crossref DOI Lookup** — The title is sent to the Crossref API (`api.crossref.org`). Up to 5 candidate results are returned and scored for title similarity using a Dice-bigram coefficient. The best match above a 0.45 similarity threshold is accepted as the DOI.
3. **Unpaywall PDF Lookup** — The resolved DOI is sent to the Unpaywall API (`api.unpaywall.org/v2/{doi}`). Unpaywall checks its database of legal open-access copies and returns a direct PDF URL if one exists.
4. **Result** — If a PDF URL was found, the row receives a green **Found** badge and a clickable **Download PDF** link. If only a DOI was found but no PDF, the row receives a yellow **DOI Only** badge. If neither was found, the row receives a red **Not Found** badge.

### Progress Bar

A progress bar appears above the Results Table as soon as a run starts. It shows:
- The current paper number and total (e.g. `[3/10] "Deep learning…"`)
- A percentage completion figure
- The bar fills from left to right as each paper is processed
- On completion, the bar turns green and displays a summary (e.g. `Complete — 7 PDFs · 2 DOI-only · 1 not found`)

### Activity Log

Every action during a run is recorded in the **Activity Log** panel (Section 5) with a timestamp, including each API call, its result, and any errors. Messages are prefixed with `·` (info), `✓` (success), `⚠` (warning), or `✗` (error).

### Aborting a Run

Click the orange **Abort** button at any time to stop the run immediately after the current paper finishes its API calls. Papers that have not yet been processed retain their **Pending** status. Papers already processed retain their results. The abort uses the browser's native `AbortController` API to cancel all in-flight HTTP requests cleanly.

---

## 7. Reviewing Results — Section 4

### Results Table Columns

| Column | Description |
|---|---|
| **#** | The 1-based row number, matching the line number of the reference in the input |
| **Title** | The article title extracted from the APA reference by the parser |
| **Authors** | The author block extracted from the reference (truncated to 60 characters for display) |
| **Year** | The publication year extracted from the `(YYYY)` block |
| **DOI** | The resolved DOI, displayed as a clickable link to `https://doi.org/{doi}` |
| **PDF Link** | A **Download PDF** hyperlink that opens the open-access PDF in a new browser tab when clicked |
| **Status** | A colour-coded badge showing the outcome for this reference |

### Status Badge Meanings

| Badge | Colour | Meaning |
|---|---|---|
| **Pending** | Grey | This reference has been parsed but not yet processed by the API cascade |
| **⟳** (loading) | Blue | This reference is currently being processed |
| **Found** | Green | A DOI and a direct open-access PDF URL were both found |
| **DOI Only** | Yellow | A DOI was found via Crossref, but no open-access PDF was available on Unpaywall |
| **Not Found** | Red | No DOI could be matched with sufficient confidence, or all API calls failed |

### Opening a PDF

When a row shows a **Found** badge, click the **Download PDF** link in the PDF Link column. The PDF opens in a new browser tab. To save it to disk, press `Cmd+S` (macOS) or `Ctrl+S` (Windows/Linux) while viewing the PDF, or right-click the link and choose **Save Link As**.

### Results Summary

The header of the Results card displays a live summary count once processing is complete, for example: `7 PDFs found · 2 DOI-only · 1 not found`.

---

## 8. Exporting & Reporting — Section 5

### Export as CSV

Click the **Export CSV** button (top-right of the Actions panel) at any time after a parse or download run. A CSV file named `download_log_YYYY-MM-DD.csv` is immediately downloaded to your browser's default downloads folder.

The CSV contains one row per reference with the following columns:

| Column | Description |
|---|---|
| `#` | Reference index (1-based) |
| `original_reference` | The full APA reference string as entered |
| `parsed_title` | The title extracted by the APA parser |
| `parsed_authors` | The author block extracted by the parser |
| `parsed_year` | The year extracted by the parser |
| `doi_found` | The DOI resolved via Crossref (empty if not found) |
| `pdf_url` | The open-access PDF URL from Unpaywall (empty if not found) |
| `status` | `found`, `partial`, `notfound`, or `pending` |
| `error` | Any error message recorded during processing |

The CSV is UTF-8 encoded with a BOM (byte order mark) so it opens correctly in Microsoft Excel without encoding issues.

### Python Script CSV Log

When running `download_papers.py`, a CSV log file is written to `download_log.csv` (or the path specified with `--log`) in real time. It uses the same column structure as the browser UI export. This file persists after the script finishes and can be opened in any spreadsheet application.

### Activity Log

The **Activity Log** panel (Section 5 of the UI) contains a complete timestamped record of the session. To save it, click inside the dark textarea, select all text (`Cmd+A` / `Ctrl+A`), and paste it into any text editor. Click **Clear Log** to reset the log panel for a new session.

---

## 9. Troubleshooting

### Issue 1 — Buttons do not respond when using the chat/artifact preview

**Cause:** The chat interface that renders the HTML artifact strips all `<script>` tags and inline event handlers for security reasons. JavaScript does not execute inside the artifact preview panel.

**Fix:** Open `download_papers_ui.html` directly in your browser from disk, or serve it with a local HTTP server:
```bash
python3 -m http.server 8080
# Open: http://localhost:8080/download_papers_ui.html
```

---

### Issue 2 — CORS errors when clicking "Download All PDFs" from a `file://` URL

**Cause:** Chrome and Safari enforce strict Cross-Origin Resource Sharing (CORS) policies for pages loaded via `file://` URLs. The Crossref and Unpaywall APIs do allow browser requests, but some browser configurations block them from `file://` origins.

**Fix:** Serve the HTML file over localhost instead of opening it directly:
```bash
python3 -m http.server 8080
# Open: http://localhost:8080/download_papers_ui.html
```

---

### Issue 3 — Unpaywall returns no PDF URL (DOI Only result)

**Cause:** The paper exists in Crossref (so a DOI was found) but no open-access version is indexed by Unpaywall. This is common for papers published in paywalled journals that have no preprint, institutional repository copy, or author manuscript available.

**Fix:** This is a content availability issue, not a bug. For papers with a **DOI Only** result, try:
- Searching the DOI on [Sci-Hub](https://sci-hub.se) (check legal status in your jurisdiction)
- Searching the title on [Google Scholar](https://scholar.google.com) for a freely available version
- Emailing the corresponding author directly to request a copy

---

### Issue 4 — Unpaywall returns a `422 Unprocessable Entity` error

**Cause:** The Unpaywall API rejected the request because the email address provided is invalid, a known placeholder (e.g. `youremail@example.com`, `test@test.com`), or missing entirely.

**Fix:** Enter a real, valid email address in the **Unpaywall API Email** field in Section 1 of the UI (or in the `UNPAYWALL_EMAIL` constant in `download_papers.py`) and click **Save Config** before running a download session.

---

### Issue 5 — `localStorage` settings do not persist between sessions

**Cause:** `localStorage` is scoped to the origin (protocol + host + port). If you open the file as `file:///path/to/file.html` on one occasion and `http://localhost:8080/download_papers_ui.html` on another, they have different origins and do not share the same `localStorage`.

**Fix:** Always open the file consistently using the same method (always from disk, or always via the local server). If you clear your browser's site data or use private/incognito mode, `localStorage` is also cleared.

---

### Issue 6 — The APA parser extracts the wrong title

**Cause:** The parser uses the pattern `(YYYY).` (a four-digit year in parentheses followed by a period) as its anchor. References that use a non-standard year format (e.g. `(2015, January)`, `(n.d.)`, or no year at all) may not parse correctly. References where the title itself contains a period followed by a space (e.g. `A study of U.S. policy changes`) may have their title truncated at that point.

**Fix:** Check the parsed title shown in the Results Table after clicking **Parse & Preview**. If the title is wrong, manually edit the Crossref query is not possible in the UI — use the Python script instead, where you can pre-process your references file to standardise formatting.

---

### Issue 7 — The Python script fails with `Missing dependency: run pip install habanero`

**Cause:** The `habanero` package is not installed in the Python environment being used.

**Fix:**
```bash
pip install habanero requests tqdm
```
If you are using a virtual environment, make sure it is activated before running the install command and before running the script.

---

### Issue 8 — PDFs are downloaded but the files are corrupt or won't open

**Cause:** The server returned an HTML error page (e.g. a login wall or a 403 Forbidden page) with a `200 OK` status code. The script validated the content using the `%PDF` magic-byte check but the page content did not trigger this check.

**Fix:** The magic-byte check (`first_chunk[:4] == b'%PDF'`) combined with the `Content-Type: application/pdf` check should prevent most HTML pages from being saved. If a corrupt file appears, delete it and try accessing the DOI link manually at `https://doi.org/{doi}` to see what the publisher's page looks like.

---

## 10. FAQ

### Q1 — Is this tool legal to use?

The tool only downloads open-access papers — PDFs that the authors or publishers have made legally and freely available. Unpaywall, which is the primary PDF source, only indexes legal open-access copies. The Google Scholar scraping fallback is a best-effort tier and may surface links to papers that are freely accessible on authors' personal pages or institutional repositories. The tool does not access or bypass any paywalls.

---

### Q2 — How many references can I process at once?

There is no hard limit imposed by the tool itself. In practice, the Crossref and Unpaywall APIs are rate-limited. With the default 1-second delay between requests, processing 100 references takes approximately 3–5 minutes. For very large batches (500+ references), increase the `--delay` flag to 2 or 3 seconds to stay comfortably within the APIs' polite-pool rate limits.

---

### Q3 — Why does the script sometimes find the wrong paper?

The DOI resolution step uses fuzzy title matching with a Dice-bigram similarity score. If your reference has a very short or generic title (e.g. "Introduction", "Methods", "Deep learning"), Crossref may return a different paper with a similar title as the best match. The similarity threshold (0.6 in the Python script, 0.45 in the browser UI) is a balance between precision and recall. For best results, ensure your APA references contain the full, accurate title.

---

### Q4 — Can I use this tool offline?

No. Both the Python script and the browser UI require an internet connection to query the Crossref and Unpaywall APIs and to download PDF files. The only offline-capable function is **Parse & Preview** in the browser UI, which runs entirely in local JavaScript.

---

### Q5 — Where are the downloaded PDF files saved?

When using the Python script, PDFs are saved to the folder specified by `--output` (default: `./downloaded_papers/` relative to wherever you run the script). Each file is named with a zero-padded reference number followed by the sanitized article title, for example `01_Attention_is_all_you_need.pdf`. This ensures the files sort in the same order as your input reference list.

The browser UI cannot save files directly to your disk — it provides a clickable **Download PDF** link for each paper found, which you open in a new tab and save manually.

---

### Q6 — What happens if the same paper appears twice in my reference list?

The script processes every line independently. If a reference appears twice, it will be queried and downloaded twice, resulting in two identically named files (the second will overwrite the first since they will have the same sanitized title). Remove duplicates from your input file before running the script to avoid this.

---

### Q7 — Can I resume a partially completed download session?

The Python script does not currently support resuming a session. If you abort a run, re-running the script from the beginning will re-attempt all references. However, if a PDF file already exists on disk with the correct filename, it will be silently overwritten rather than skipped. Future versions may add a skip-if-exists option.

---

## 11. License

This project is released under the **MIT License**.

```
MIT License

Copyright (c) 2025 Sajid Ali Khan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
