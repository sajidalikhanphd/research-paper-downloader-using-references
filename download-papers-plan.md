# Plan: Academic PDF Downloader Script (`download_papers.py`)

## Top-Level Overview

Produce a single, self-contained Python script (`download_papers.py`) that:
1. Reads APA-formatted references from a plain-text file.
2. Resolves each reference to a DOI via the Crossref API (using `habanero`).
3. Attempts to download the corresponding open-access PDF through a cascade of sources.
4. Saves each PDF to a local output folder with a sanitized filename.
5. Logs all outcomes to `download_log.csv` and prints a final checklist table to stdout.

No existing codebase — this is a greenfield script.

---

## Sub-Tasks

---

### Sub-Task 1 — Script Skeleton, Configuration Block, and CLI Entry Point

**Intent**
Establish the full file structure, imports, configuration block, and `argparse`-based CLI so that every subsequent function has a clear home and the script is runnable end-to-end from day one.

**Expected Outcomes**
- `download_papers.py` exists and is executable with `python download_papers.py`.
- A clearly marked `# ── CONFIGURATION ──` block at the top lets users set: input file path, output folder, Unpaywall email, request delay, max retries.
- `argparse` overrides those config values when CLI flags are passed.
- All required stdlib and third-party imports are present with a `# pip install ...` comment block above them.
- A `main()` stub exists that reads args and calls the (yet-to-be-written) processing pipeline.

**Todo List**
1. Create `download_papers.py` with the dependency comment block listing `habanero requests tqdm`.
2. Add all imports: `habanero`, `requests`, `difflib`, `csv`, `time`, `os`, `re`, `logging`, `argparse`, `tqdm`.
3. Write the `# ── CONFIGURATION ──` block with five named constants.
4. Write `main()` with `argparse` wiring that merges CLI flags into the config constants.
5. Add `if __name__ == "__main__": main()` entry point.

**Relevant Context**
- No existing files to reference.
- Config constants: `INPUT_FILE`, `OUTPUT_FOLDER`, `UNPAYWALL_EMAIL`, `REQUEST_DELAY`, `MAX_RETRIES`.

**Status** — `[ ] pending`

---

### Sub-Task 2 — `parse_apa_reference()` and `sanitize_filename()`

**Intent**
Parse the raw APA string to extract the article title (and optionally author/year), and provide a utility to turn any string into a safe filesystem filename.

**Expected Outcomes**
- `parse_apa_reference(apa_string) -> dict` returns at minimum `{"title": ..., "authors": ..., "year": ...}`.  
  - Title extraction strategy: APA titles typically appear after the author block and year, ending at a period before the journal name. Use a regex heuristic: after the year in parentheses, capture the next sentence-like segment up to the first period that is followed by an italicized journal cue or just take the first quoted/unquoted sentence after the year.
  - Gracefully returns `{"title": apa_string, ...}` as fallback if parsing fails.
- `sanitize_filename(text, max_len=80) -> str` replaces non-alphanumeric characters with underscores, collapses multiple underscores, strips leading/trailing underscores, and truncates to `max_len`.

**Todo List**
1. Write `parse_apa_reference()` with a docstring, regex logic for year + title extraction, and a plain fallback.
2. Write `sanitize_filename()` with a docstring, regex substitution, and truncation.
3. Handle edge cases: empty lines, lines that are only whitespace, lines without a year.

**Relevant Context**
- APA pattern example: `Author, A. B., & Author, C. D. (2020). Article title here. Journal Name, 10(2), 100–110. https://doi.org/...`
- Title is the first sentence after the `(YYYY)` group.

**Status** — `[ ] pending`

---

### Sub-Task 3 — `get_doi_from_crossref()`

**Intent**
Query the Crossref API with the extracted article title and return the best-matching DOI using fuzzy title comparison.

**Expected Outcomes**
- `get_doi_from_crossref(title, max_retries, delay) -> str | None`
- Uses `habanero.Crossref().works(query_title=title, limit=5)` to fetch candidates.
- Scores each result with `difflib.SequenceMatcher` comparing the returned title to the queried title (case-insensitive).
- Returns the DOI of the result whose score exceeds a threshold (0.6), or `None` if no good match.
- Implements retry with exponential backoff on network errors.
- Logs a warning and returns `None` if no DOI found.

**Todo List**
1. Write `get_doi_from_crossref()` with docstring.
2. Implement `habanero` query with `query_title` and `limit=5`.
3. Implement fuzzy scoring loop using `difflib.SequenceMatcher`.
4. Add retry loop with `time.sleep(2 ** attempt)` on exception.
5. Return the winning DOI or `None`.

**Relevant Context**
- `habanero` install: `pip install habanero`
- Crossref API is rate-limited; the `REQUEST_DELAY` config applies between successive calls in the main loop, not inside retries.

**Status** — `[ ] pending`

---

### Sub-Task 4 — `get_pdf_url_from_unpaywall()` and DOI.org direct resolution

**Intent**
Implement the first two tiers of the PDF-source cascade: Unpaywall API lookup and direct DOI.org redirect following.

**Expected Outcomes**
- `get_pdf_url_from_unpaywall(doi, email, max_retries, delay) -> str | None`
  - Hits `https://api.unpaywall.org/v2/{doi}?email={email}`.
  - Parses the JSON response for `best_oa_location.url_for_pdf` (or iterates `oa_locations` for the first non-null `url_for_pdf`).
  - Returns the PDF URL or `None`.
- A helper `get_pdf_url_from_doi_redirect(doi, max_retries) -> str | None`
  - Issues a GET to `https://doi.org/{doi}` with browser-like `User-Agent` header and `allow_redirects=True`.
  - Checks if the final URL ends in `.pdf` or the `Content-Type` header contains `application/pdf`.
  - Returns the resolved URL or `None`.
- Both functions implement retry with exponential backoff.

**Todo List**
1. Write `get_pdf_url_from_unpaywall()` with docstring and JSON parsing.
2. Write `get_pdf_url_from_doi_redirect()` with docstring, browser headers, and content-type check.
3. Define the shared `BROWSER_HEADERS` constant (User-Agent string).

**Relevant Context**
- Unpaywall docs: `https://unpaywall.org/data-format` — field `best_oa_location.url_for_pdf`.
- DOI redirect: some publishers serve PDF directly; most do not — this is a best-effort tier.

**Status** — `[ ] pending`

---

### Sub-Task 5 — Google Scholar Scrape Fallback (`get_pdf_url_from_scholar()`)

**Intent**
Implement the third-tier fallback: a best-effort Google Scholar scrape using `requests` and browser headers to find a PDF link for the article.

**Expected Outcomes**
- `get_pdf_url_from_scholar(title, doi, max_retries) -> str | None`
  - Constructs a Google Scholar search URL using the title (URL-encoded).
  - Issues a GET with browser-like headers (rotates User-Agent strings from a small pool).
  - Parses the HTML response with `re` to find links ending in `.pdf` or Scholar's `[PDF]` anchor pattern (`/scholar?...` links pointing to PDFs).
  - Returns the first candidate PDF URL, or `None`.
  - If a 429 or CAPTCHA-like response is detected (e.g., response contains "unusual traffic"), logs a warning and returns `None` immediately without retrying.

**Todo List**
1. Write `get_pdf_url_from_scholar()` with docstring.
2. Define a small `USER_AGENT_POOL` list (3–4 real browser UA strings) for rotation.
3. Build the Scholar query URL: `https://scholar.google.com/scholar?q={encoded_title}`.
4. Parse response HTML with `re.findall` for PDF href patterns.
5. Add CAPTCHA/429 detection guard.
6. Return first found PDF URL or `None`.

**Relevant Context**
- Google Scholar is not an official API; this tier is explicitly labeled "best-effort" in logs.
- No `BeautifulSoup` dependency — use `re` only to keep dependencies minimal.

**Status** — `[ ] pending`

---

### Sub-Task 6 — `download_pdf()`

**Intent**
Given a resolved PDF URL, download the content and save it to the output folder with a sanitized filename, verifying it is actually a PDF.

**Expected Outcomes**
- `download_pdf(pdf_url, output_folder, filename_base, max_retries) -> bool`
  - Issues a streaming GET request with browser headers.
  - Verifies the response `Content-Type` contains `application/pdf` OR the first 4 bytes of content are `%PDF`.
  - Saves the file as `{output_folder}/{filename_base}.pdf`.
  - Returns `True` on success, `False` on failure (wrong content type, network error, etc.).
  - Implements retry with exponential backoff.
  - Creates the output folder if it does not exist.

**Todo List**
1. Write `download_pdf()` with docstring.
2. Implement `os.makedirs(output_folder, exist_ok=True)`.
3. Implement streaming download with `requests.get(..., stream=True)`.
4. Add PDF magic-byte check (`content[:4] == b'%PDF'`).
5. Write file in binary chunks.
6. Return `True`/`False` with appropriate logging.

**Relevant Context**
- Some servers return HTML error pages with `200 OK` — the magic-byte check guards against saving junk.
- Filename: `sanitize_filename(title_or_doi)` from Sub-Task 2.

**Status** — `[ ] pending`

---

### Sub-Task 7 — Main Pipeline, CSV Logging, and Final Checklist Table

**Intent**
Wire all components together in `main()`: iterate references, run the full cascade, log each outcome to CSV, print per-paper progress, and print the final checklist table to stdout.

**Expected Outcomes**
- `main()` reads the input file line by line, skipping blank lines.
- For each reference:
  1. Calls `parse_apa_reference()` → title.
  2. Calls `get_doi_from_crossref()` → DOI (or skip/log if None).
  3. Runs the cascade: Unpaywall → DOI redirect → Google Scholar fallback.
  4. Calls `download_pdf()` if a URL was found.
  5. Appends a row to `download_log.csv`: `[apa_string, doi, source_used, status, error_message]`.
  6. Prints `[N/Total] Downloading: "Title" → ✅ success via Unpaywall` or `→ ❌ failed`.
- `tqdm` wraps the reference list for a live progress bar.
- After the loop, prints a formatted table to stdout:

  ```
  ┌──────────────────────────────────────────────────────────────────────┐
  │ #  │ Title (truncated)          │ DOI               │ Source      │ Status │
  ├────┼────────────────────────────┼───────────────────┼─────────────┼────────┤
  │  1 │ Article title here...      │ 10.xxxx/yyyy      │ Unpaywall   │  ✅    │
  │  2 │ Another paper title...     │ N/A               │ —           │  ❌    │
  └──────────────────────────────────────────────────────────────────────┘
  ```
- `download_log.csv` is flushed and closed cleanly.
- A final summary line prints: `Downloaded 15/20 papers successfully.`

**Todo List**
1. Open `download_log.csv` with `csv.writer` and write header row.
2. Implement the reference iteration loop with all cascade steps.
3. Implement per-paper console progress line.
4. Implement the final table renderer using only stdlib string formatting (no extra deps).
5. Print the summary count line.
6. Add `REQUEST_DELAY` sleep between papers.

**Relevant Context**
- CSV columns: `apa_reference`, `resolved_doi`, `pdf_source`, `status`, `error_message`.
- Table must be readable in a standard terminal (80-char minimum width).
- `tqdm` is optional — wrap with `tqdm` if installed, otherwise iterate normally.

**Status** — `[ ] pending`

---

## Dependencies Summary

```
pip install habanero requests tqdm
```
All other modules (`difflib`, `csv`, `time`, `os`, `re`, `logging`, `argparse`) are Python stdlib.

---

## Key Design Decisions Recorded

| Decision | Choice | Reason |
|---|---|---|
| Fallback tier 3 | Google Scholar scrape via `requests` + `re` | User requested; no scraping libs added |
| Console summary format | Formatted table with ✅/❌ per paper | User confirmed |
| PDF validation | Magic-byte check (`%PDF`) + Content-Type | Guards against HTML error pages saved as .pdf |
| Fuzzy match threshold | 0.6 similarity score | Balances precision vs. recall for title matching |
| No BeautifulSoup | `re` only for Scholar HTML parsing | Keeps dependencies minimal |
