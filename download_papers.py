"""
download_papers.py
==================
A production-ready script that accepts a plain-text file of APA-formatted
academic references (one per line), resolves each to a DOI via the Crossref
API, finds an open-access PDF via a cascade of strategies (Unpaywall →
DOI.org redirect → Google Scholar scrape), downloads each PDF to a local
folder, and writes a detailed CSV log of every outcome.

Usage
-----
    python download_papers.py
    python download_papers.py --input refs.txt --email you@uni.edu --delay 2

See the CONFIGURATION block below to set defaults without CLI flags.
"""

# =============================================================================
# DEPENDENCIES
# pip install habanero requests tqdm
# =============================================================================

import argparse
import csv
import difflib
import logging
import os
import re
import time
import urllib.parse
from typing import Optional

import requests

try:
    from habanero import Crossref
except ImportError:  # pragma: no cover
    raise SystemExit(
        "habanero is not installed.  Run:  pip install habanero requests tqdm"
    )

try:
    from tqdm import tqdm as _tqdm

    TQDM_AVAILABLE = True
except ImportError:
    TQDM_AVAILABLE = False

    # Minimal no-op shim so the rest of the code can call tqdm() unconditionally
    class _tqdm:  # type: ignore[no-redef]
        def __init__(self, iterable=None, **kwargs):
            self._it = iterable

        def __iter__(self):
            return iter(self._it)

        def set_postfix_str(self, *args, **kwargs):
            pass

        def update(self, *args, **kwargs):
            pass

        def close(self):
            pass


# =============================================================================
# CONFIGURATION — edit these values or override them via CLI flags
# =============================================================================
INPUT_FILE = "references.txt"          # path to plain-text APA reference list
OUTPUT_FOLDER = "./downloaded_papers"  # folder where PDFs will be saved
UNPAYWALL_EMAIL = "youremail@example.com"  # required by Unpaywall API
REQUEST_DELAY = 1.0                    # seconds between successive papers
MAX_RETRIES = 3                        # HTTP retry attempts per request
LOG_FILE = "download_log.csv"          # CSV log path
FUZZY_THRESHOLD = 0.6                  # minimum title-match score (0–1)
# =============================================================================

# ---------------------------------------------------------------------------
# Browser-like headers used for most requests
# ---------------------------------------------------------------------------
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "application/pdf,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
}

# Rotation pool for Google Scholar requests
USER_AGENT_POOL = [
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/17.4 Safari/605.1.15"
    ),
    (
        "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) "
        "Gecko/20100101 Firefox/125.0"
    ),
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/123.0.0.0 Safari/537.36 Edg/123.0.0.0"
    ),
]

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================


def sanitize_filename(text: str, max_len: int = 80) -> str:
    """
    Convert an arbitrary string into a safe filesystem filename.

    Steps
    -----
    1. Replace every run of non-word characters (anything except ``[A-Za-z0-9_]``)
       with a single underscore.
    2. Collapse consecutive underscores into one.
    3. Strip leading/trailing underscores.
    4. Truncate to *max_len* characters.

    Parameters
    ----------
    text : str
        The raw string to sanitize (e.g. an article title or DOI).
    max_len : int
        Maximum character length of the returned name (default 80).

    Returns
    -------
    str
        A filesystem-safe string suitable for use as a filename stem.
    """
    if not text:
        return "unknown"
    name = re.sub(r"[^\w]", "_", text)        # non-word chars → _
    name = re.sub(r"_+", "_", name)            # collapse multiple _
    name = name.strip("_")                     # strip edges
    return name[:max_len]


def parse_apa_reference(apa_string: str) -> dict:
    """
    Parse a single APA-formatted reference string into its components.

    The function uses the ``(YYYY)`` year block as a structural anchor:

    * **Authors** — everything before the opening parenthesis of the year.
    * **Year**    — the four-digit year inside the first ``(YYYY…)`` block.
    * **Title**   — the first sentence (up to the next ``.``) that immediately
      follows the year block.

    Parameters
    ----------
    apa_string : str
        A single APA reference line, e.g.::

            Vaswani, A., et al. (2017). Attention is all you need. NeurIPS.

    Returns
    -------
    dict
        Keys: ``title`` (str), ``authors`` (str), ``year`` (str).
        Any field that cannot be extracted is returned as an empty string.

    Notes
    -----
    The regex ``\\((\\d{4})[^)]*\\)\\.`` matches the year block *including*
    the trailing period that separates it from the title in standard APA
    format.  This mirrors the logic in the companion ``download_papers_ui.html``
    JavaScript parser.
    """
    apa_string = apa_string.strip()
    result = {"title": "", "authors": "", "year": ""}

    if not apa_string:
        return result

    # ------------------------------------------------------------------
    # Locate the year anchor: (YYYY…).
    # ------------------------------------------------------------------
    year_pattern = re.compile(r"\((\d{4})[^)]*\)\.")
    match = year_pattern.search(apa_string)

    if not match:
        # No year block found — treat the whole line as the title
        result["title"] = apa_string
        return result

    result["year"] = match.group(1)

    # Authors: everything before the opening parenthesis of the year block
    authors_raw = apa_string[: match.start()].strip().rstrip(",").strip()
    result["authors"] = authors_raw

    # Title: text after the year block up to the next period (or end of string)
    remainder = apa_string[match.end() :].strip()
    title_match = re.match(r"^([^.]+)\.?", remainder)
    if title_match:
        result["title"] = title_match.group(1).strip()
    else:
        result["title"] = remainder.strip()

    return result


# =============================================================================
# API / NETWORK FUNCTIONS
# =============================================================================


def get_doi_from_crossref(
    title: str,
    max_retries: int = MAX_RETRIES,
    delay: float = REQUEST_DELAY,
) -> Optional[str]:
    """
    Query the Crossref API to find the DOI for a given article title.

    Strategy
    --------
    1. Call ``Crossref().works(query_title=title, limit=5)`` via *habanero*.
    2. Score each returned item's title against the query using
       ``difflib.SequenceMatcher``.
    3. Return the DOI of the best-scoring item if its score meets or exceeds
       ``FUZZY_THRESHOLD`` (default 0.6).
    4. Retry up to *max_retries* times on transient errors with exponential
       backoff (``2^attempt * 0.5`` seconds).

    Parameters
    ----------
    title : str
        The article title extracted from the APA reference.
    max_retries : int
        Number of retry attempts on failure.
    delay : float
        Base delay (seconds) between retries; actual delay is ``2^n * delay``.

    Returns
    -------
    Optional[str]
        The best-matching DOI string, or ``None`` if no good match is found.
    """
    if not title:
        return None

    cr = Crossref()

    for attempt in range(max_retries):
        try:
            result = cr.works(query_title=title, limit=5)
            items = result.get("message", {}).get("items", [])

            best_doi: Optional[str] = None
            best_score: float = 0.0

            for item in items:
                # Crossref returns title as a list
                raw_titles = item.get("title", [])
                candidate = raw_titles[0] if raw_titles else ""
                score = difflib.SequenceMatcher(
                    None,
                    title.lower(),
                    candidate.lower(),
                ).ratio()

                if score > best_score:
                    best_score = score
                    best_doi = item.get("DOI")

            if best_doi and best_score >= FUZZY_THRESHOLD:
                logger.debug(
                    "Crossref match: score=%.2f  DOI=%s", best_score, best_doi
                )
                return best_doi

            logger.debug(
                "Crossref: best score %.2f below threshold %.2f for title '%s'",
                best_score,
                FUZZY_THRESHOLD,
                title,
            )
            return None

        except Exception as exc:
            wait = (2 ** attempt) * max(delay, 0.5)
            logger.warning(
                "Crossref attempt %d/%d failed: %s  (retrying in %.1fs)",
                attempt + 1,
                max_retries,
                exc,
                wait,
            )
            time.sleep(wait)

    return None


def get_pdf_url_from_unpaywall(
    doi: str,
    email: str,
    max_retries: int = MAX_RETRIES,
    delay: float = REQUEST_DELAY,
) -> Optional[str]:
    """
    Query the Unpaywall API to find a legal open-access PDF URL.

    Strategy
    --------
    1. Hit ``https://api.unpaywall.org/v2/{doi}?email={email}``.
    2. Check ``best_oa_location.url_for_pdf`` first.
    3. Fall back to iterating ``oa_locations`` for the first non-None
       ``url_for_pdf``.
    4. Handle ``404`` (DOI not found) and ``429`` (rate limit) gracefully.

    Parameters
    ----------
    doi : str
        A valid DOI string (e.g. ``"10.1038/nature14539"``).
    email : str
        A real e-mail address required by the Unpaywall API.
    max_retries : int
        Number of retry attempts on transient errors.
    delay : float
        Base delay for exponential backoff.

    Returns
    -------
    Optional[str]
        A direct PDF URL, or ``None`` if not found.
    """
    if not doi or not email:
        return None

    encoded_doi = urllib.parse.quote(doi, safe="")
    url = f"https://api.unpaywall.org/v2/{encoded_doi}?email={email}"

    for attempt in range(max_retries):
        try:
            response = requests.get(url, headers=BROWSER_HEADERS, timeout=15)

            if response.status_code == 404:
                logger.debug("Unpaywall: DOI not found (%s)", doi)
                return None

            if response.status_code == 422:
                logger.warning(
                    "Unpaywall: invalid request (422) — check your email address"
                )
                return None

            if response.status_code == 429:
                wait = (2 ** attempt) * max(delay, 1.0)
                logger.warning(
                    "Unpaywall: rate limited (429), waiting %.1fs", wait
                )
                time.sleep(wait)
                continue

            response.raise_for_status()
            data = response.json()

            # Primary: best_oa_location
            best = data.get("best_oa_location") or {}
            pdf_url = best.get("url_for_pdf")
            if pdf_url:
                return pdf_url

            # Fallback: first location with a PDF URL
            for loc in data.get("oa_locations", []):
                pdf_url = loc.get("url_for_pdf")
                if pdf_url:
                    return pdf_url

            return None  # No PDF URL in any location

        except requests.exceptions.RequestException as exc:
            wait = (2 ** attempt) * max(delay, 0.5)
            logger.warning(
                "Unpaywall attempt %d/%d failed: %s  (retrying in %.1fs)",
                attempt + 1,
                max_retries,
                exc,
                wait,
            )
            time.sleep(wait)

    return None


def get_pdf_url_from_doi_redirect(
    doi: str,
    max_retries: int = MAX_RETRIES,
) -> Optional[str]:
    """
    Attempt to find a direct PDF link by following the DOI.org redirect.

    Strategy
    --------
    1. GET ``https://doi.org/{doi}`` with browser-like headers.
    2. Follow redirects (``allow_redirects=True``).
    3. Accept the final URL if:
       - The response ``Content-Type`` contains ``application/pdf``, *or*
       - The final URL ends with ``.pdf``.

    Parameters
    ----------
    doi : str
        A valid DOI string.
    max_retries : int
        Number of retry attempts.

    Returns
    -------
    Optional[str]
        The PDF URL if detected, otherwise ``None``.
    """
    if not doi:
        return None

    url = f"https://doi.org/{doi}"

    for attempt in range(max_retries):
        try:
            response = requests.get(
                url,
                headers=BROWSER_HEADERS,
                timeout=20,
                allow_redirects=True,
            )
            final_url = response.url
            content_type = response.headers.get("Content-Type", "")

            if "application/pdf" in content_type:
                return final_url
            if final_url.lower().endswith(".pdf"):
                return final_url

            return None  # Resolved, but not a PDF

        except requests.exceptions.RequestException as exc:
            wait = 2 ** attempt
            logger.debug(
                "DOI redirect attempt %d/%d failed: %s  (retrying in %ds)",
                attempt + 1,
                max_retries,
                exc,
                wait,
            )
            time.sleep(wait)

    return None


def get_pdf_url_from_scholar(
    title: str,
    doi: str,
    max_retries: int = MAX_RETRIES,
) -> Optional[str]:
    """
    Attempt to find a PDF URL by scraping a Google Scholar search result page.

    Strategy
    --------
    1. Build a Google Scholar search URL using the article title and DOI.
    2. Rotate User-Agent strings to reduce block probability.
    3. Use a regex to find hyperlinks ending in ``.pdf`` within the response
       HTML.
    4. Abort immediately on HTTP 429 (rate-limited) or if a CAPTCHA challenge
       page is detected.

    .. warning::
       Google Scholar scraping may violate Google's Terms of Service and is
       unreliable.  Use this only as a last-resort fallback.

    Parameters
    ----------
    title : str
        Article title (used in the search query).
    doi : str
        DOI string (appended to the query for precision).
    max_retries : int
        Number of retry attempts.

    Returns
    -------
    Optional[str]
        A PDF URL found in the Scholar page, or ``None``.
    """
    if not title:
        return None

    query = title
    if doi:
        query = f"{title} {doi}"

    encoded_query = urllib.parse.quote(query)
    scholar_url = f"https://scholar.google.com/scholar?q={encoded_query}"

    for attempt in range(max_retries):
        ua = USER_AGENT_POOL[attempt % len(USER_AGENT_POOL)]
        headers = dict(BROWSER_HEADERS)
        headers["User-Agent"] = ua

        try:
            response = requests.get(scholar_url, headers=headers, timeout=15)

            if response.status_code == 429:
                logger.warning("Google Scholar: rate limited (429) — stopping Scholar attempts")
                return None

            if response.status_code != 200:
                wait = 2 ** attempt
                logger.debug(
                    "Scholar attempt %d/%d: HTTP %d (retrying in %ds)",
                    attempt + 1,
                    max_retries,
                    response.status_code,
                    wait,
                )
                time.sleep(wait)
                continue

            html = response.text

            # Detect CAPTCHA / access denied page
            if "captcha" in html.lower() or "unusual traffic" in html.lower():
                logger.warning("Google Scholar: CAPTCHA detected — stopping Scholar attempts")
                return None

            # Look for .pdf hrefs in the page
            pdf_links = re.findall(r'href=["\']([^"\']+\.pdf[^"\']*)["\']', html, re.IGNORECASE)
            if pdf_links:
                return pdf_links[0]

            return None  # No PDF links found

        except requests.exceptions.RequestException as exc:
            wait = 2 ** attempt
            logger.debug(
                "Scholar attempt %d/%d failed: %s  (retrying in %ds)",
                attempt + 1,
                max_retries,
                exc,
                wait,
            )
            time.sleep(wait)

    return None


def download_pdf(
    pdf_url: str,
    output_folder: str,
    filename_base: str,
    max_retries: int = MAX_RETRIES,
) -> bool:
    """
    Download a PDF from *pdf_url* and save it to *output_folder*.

    Validation
    ----------
    Before writing the file the function checks:

    1. **Content-Type header** — must contain ``application/pdf``.
    2. **Magic bytes** — the first four bytes of the response body must be
       ``%PDF`` (``0x25 0x50 0x44 0x46``).

    If either check fails the partially-read content is discarded and the
    function returns ``False``.

    Parameters
    ----------
    pdf_url : str
        The direct URL to the PDF file.
    output_folder : str
        Local directory where the PDF will be saved.
    filename_base : str
        Filename stem (without extension).  The ``.pdf`` extension is appended
        automatically.
    max_retries : int
        Number of retry attempts on transient network errors.

    Returns
    -------
    bool
        ``True`` if the file was saved successfully, ``False`` otherwise.
    """
    if not pdf_url:
        return False

    os.makedirs(output_folder, exist_ok=True)
    output_path = os.path.join(output_folder, filename_base + ".pdf")

    for attempt in range(max_retries):
        try:
            response = requests.get(
                pdf_url,
                headers=BROWSER_HEADERS,
                timeout=60,
                stream=True,
            )
            response.raise_for_status()

            content_type = response.headers.get("Content-Type", "")
            if "application/pdf" not in content_type:
                logger.debug(
                    "download_pdf: unexpected Content-Type '%s' for %s",
                    content_type,
                    pdf_url,
                )
                # Read first chunk to check magic bytes before giving up
                first_chunk = b""
                for chunk in response.iter_content(chunk_size=8):
                    first_chunk = chunk
                    break
                if not first_chunk.startswith(b"%PDF"):
                    logger.warning(
                        "download_pdf: response is not a PDF (bad magic bytes) — %s",
                        pdf_url,
                    )
                    return False

                # Content-Type wrong but magic bytes OK — continue writing
                with open(output_path, "wb") as fh:
                    fh.write(first_chunk)
                    for chunk in response.iter_content(chunk_size=8192):
                        if chunk:
                            fh.write(chunk)
                logger.info("Saved (magic-byte verified): %s", output_path)
                return True

            # Normal path — stream directly to disk
            with open(output_path, "wb") as fh:
                magic_checked = False
                for chunk in response.iter_content(chunk_size=8192):
                    if not chunk:
                        continue
                    if not magic_checked:
                        if not chunk[:4].startswith(b"%PDF"):
                            logger.warning(
                                "download_pdf: response does not start with %%PDF — %s",
                                pdf_url,
                            )
                            return False
                        magic_checked = True
                    fh.write(chunk)

            logger.info("Saved: %s", output_path)
            return True

        except requests.exceptions.RequestException as exc:
            wait = (2 ** attempt) * 1.0
            logger.warning(
                "download_pdf attempt %d/%d failed: %s  (retrying in %.1fs)",
                attempt + 1,
                max_retries,
                exc,
                wait,
            )
            time.sleep(wait)

        except OSError as exc:
            logger.error("download_pdf: could not write file: %s", exc)
            return False

    return False


# =============================================================================
# REPORTING
# =============================================================================


def print_final_table(results: list) -> None:
    """
    Print a Unicode box-drawing checklist table to stdout.

    The table has the following columns:

    +-------+------+------+--------+--------+--------+
    |   #   |Title |  DOI |Source  |Status  |   ✅/❌ |
    +-------+------+------+--------+--------+--------+

    Parameters
    ----------
    results : list of dict
        Each dict must contain the keys:
        ``idx``, ``title``, ``doi``, ``source``, ``status``.
    """
    COL_NUM = 4
    COL_TITLE = 38
    COL_DOI = 22
    COL_SOURCE = 14
    COL_STATUS = 10
    COL_CHECK = 3

    def _cell(text: str, width: int) -> str:
        text = str(text) if text else ""
        if len(text) > width:
            text = text[: width - 1] + "…"
        return text.ljust(width)

    top = (
        "┌"
        + "─" * (COL_NUM + 2)
        + "┬"
        + "─" * (COL_TITLE + 2)
        + "┬"
        + "─" * (COL_DOI + 2)
        + "┬"
        + "─" * (COL_SOURCE + 2)
        + "┬"
        + "─" * (COL_STATUS + 2)
        + "┬"
        + "─" * (COL_CHECK + 2)
        + "┐"
    )
    sep = (
        "├"
        + "─" * (COL_NUM + 2)
        + "┼"
        + "─" * (COL_TITLE + 2)
        + "┼"
        + "─" * (COL_DOI + 2)
        + "┼"
        + "─" * (COL_SOURCE + 2)
        + "┼"
        + "─" * (COL_STATUS + 2)
        + "┼"
        + "─" * (COL_CHECK + 2)
        + "┤"
    )
    bot = (
        "└"
        + "─" * (COL_NUM + 2)
        + "┴"
        + "─" * (COL_TITLE + 2)
        + "┴"
        + "─" * (COL_DOI + 2)
        + "┴"
        + "─" * (COL_SOURCE + 2)
        + "┴"
        + "─" * (COL_STATUS + 2)
        + "┴"
        + "─" * (COL_CHECK + 2)
        + "┘"
    )

    header_row = (
        "│ "
        + _cell("#", COL_NUM)
        + " │ "
        + _cell("Title", COL_TITLE)
        + " │ "
        + _cell("DOI", COL_DOI)
        + " │ "
        + _cell("Source", COL_SOURCE)
        + " │ "
        + _cell("Status", COL_STATUS)
        + " │ "
        + _cell(" ", COL_CHECK)
        + " │"
    )

    print("\n" + top)
    print(header_row)
    print(sep)

    success_count = 0
    for row in results:
        check = "✅" if row.get("status") == "success" else "❌"
        if row.get("status") == "success":
            success_count += 1

        line = (
            "│ "
            + _cell(str(row.get("idx", "")), COL_NUM)
            + " │ "
            + _cell(row.get("title", ""), COL_TITLE)
            + " │ "
            + _cell(row.get("doi", ""), COL_DOI)
            + " │ "
            + _cell(row.get("source", ""), COL_SOURCE)
            + " │ "
            + _cell(row.get("status", ""), COL_STATUS)
            + " │ "
            + _cell(check, COL_CHECK)
            + " │"
        )
        print(line)

    print(bot)
    total = len(results)
    print(
        f"\n  Summary: {success_count}/{total} papers downloaded successfully "
        f"({'%.0f' % (100 * success_count / total if total else 0)}%)\n"
    )


# =============================================================================
# MAIN PIPELINE
# =============================================================================


def main() -> None:
    """
    Orchestrate the full download pipeline.

    Steps
    -----
    1. Parse CLI arguments (override config-block defaults if supplied).
    2. Read ``references.txt`` line by line.
    3. For each reference:

       a. ``parse_apa_reference()`` → extract title, authors, year.
       b. ``get_doi_from_crossref()`` → resolve DOI.
       c. Try ``get_pdf_url_from_unpaywall()`` (Tier 1).
       d. Try ``get_pdf_url_from_doi_redirect()`` (Tier 2).
       e. Try ``get_pdf_url_from_scholar()`` (Tier 3).
       f. ``download_pdf()`` → stream to disk with zero-padded ref-number prefix.

    4. Append a row to ``download_log.csv`` for every paper.
    5. Print ``[N/Total]`` console progress for each paper.
    6. Sleep ``REQUEST_DELAY`` seconds between papers.
    7. Call ``print_final_table()`` with all results.
    """
    # ------------------------------------------------------------------
    # CLI argument parsing
    # ------------------------------------------------------------------
    parser = argparse.ArgumentParser(
        description="Download research paper PDFs from an APA reference list."
    )
    parser.add_argument(
        "--input", default=INPUT_FILE, help="Path to APA references text file"
    )
    parser.add_argument(
        "--output", default=OUTPUT_FOLDER, help="Output folder for downloaded PDFs"
    )
    parser.add_argument(
        "--email", default=UNPAYWALL_EMAIL, help="Email address for Unpaywall API"
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=REQUEST_DELAY,
        help="Delay in seconds between papers (default: 1.0)",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=MAX_RETRIES,
        help="Maximum HTTP retries per request (default: 3)",
    )
    parser.add_argument(
        "--log", default=LOG_FILE, help="Path for the CSV download log"
    )
    args = parser.parse_args()

    input_file: str = args.input
    output_folder: str = args.output
    email: str = args.email
    delay: float = args.delay
    max_retries: int = args.retries
    log_file: str = args.log

    # ------------------------------------------------------------------
    # Read reference list
    # ------------------------------------------------------------------
    if not os.path.exists(input_file):
        logger.error("Input file not found: %s", input_file)
        raise SystemExit(1)

    with open(input_file, "r", encoding="utf-8") as fh:
        raw_lines = fh.readlines()

    references = [ln.strip() for ln in raw_lines if ln.strip()]
    total = len(references)

    if total == 0:
        logger.warning("No references found in %s — exiting.", input_file)
        raise SystemExit(0)

    logger.info("Loaded %d reference(s) from '%s'", total, input_file)
    os.makedirs(output_folder, exist_ok=True)

    # ------------------------------------------------------------------
    # Prepare CSV log
    # ------------------------------------------------------------------
    csv_fieldnames = [
        "#",
        "apa_reference",
        "resolved_doi",
        "pdf_source",
        "status",
        "error_message",
    ]
    log_fh = open(log_file, "w", newline="", encoding="utf-8")
    csv_writer = csv.DictWriter(log_fh, fieldnames=csv_fieldnames)
    csv_writer.writeheader()

    # ------------------------------------------------------------------
    # Main loop
    # ------------------------------------------------------------------
    results = []
    pad_width = len(str(total))  # digits needed to zero-pad ref numbers

    bar = _tqdm(references, desc="Processing", unit="paper", disable=not TQDM_AVAILABLE)

    for idx, apa_ref in enumerate(bar, start=1):
        label = f"[{str(idx).zfill(len(str(total)))}/{total}]"

        # --- Parse APA reference ---
        parsed = parse_apa_reference(apa_ref)
        title = parsed["title"]
        authors = parsed["authors"]
        year = parsed["year"]

        if not title:
            logger.warning("%s Could not extract title — skipping: %s", label, apa_ref[:80])
            csv_writer.writerow({
                "#": idx,
                "apa_reference": apa_ref,
                "resolved_doi": "",
                "pdf_source": "",
                "status": "failure",
                "error_message": "Could not extract title from APA reference",
            })
            results.append({
                "idx": idx,
                "title": apa_ref[:40],
                "doi": "",
                "source": "",
                "status": "failure",
            })
            continue

        print(f"\n{label} Processing: \"{title}\"")
        if TQDM_AVAILABLE:
            bar.set_postfix_str(title[:40])

        # --- Resolve DOI via Crossref ---
        doi = get_doi_from_crossref(title, max_retries=max_retries, delay=delay)
        if doi:
            logger.info("%s DOI resolved: %s", label, doi)
        else:
            logger.warning("%s No DOI found for: %s", label, title)

        # --- Cascade: find PDF URL ---
        pdf_url: Optional[str] = None
        source: str = ""

        # Tier 1: Unpaywall
        if doi:
            pdf_url = get_pdf_url_from_unpaywall(doi, email, max_retries=max_retries, delay=delay)
            if pdf_url:
                source = "Unpaywall"
                logger.info("%s PDF found via Unpaywall: %s", label, pdf_url[:80])

        # Tier 2: DOI.org redirect
        if not pdf_url and doi:
            pdf_url = get_pdf_url_from_doi_redirect(doi, max_retries=max_retries)
            if pdf_url:
                source = "DOI.org redirect"
                logger.info("%s PDF found via DOI redirect: %s", label, pdf_url[:80])

        # Tier 3: Google Scholar scrape
        if not pdf_url:
            pdf_url = get_pdf_url_from_scholar(title, doi or "", max_retries=max_retries)
            if pdf_url:
                source = "Google Scholar"
                logger.info("%s PDF found via Scholar: %s", label, pdf_url[:80])

        # --- Download ---
        status = "failure"
        error_msg = ""

        if pdf_url:
            # Zero-padded index prefix so files sort in reference order
            filename_base = f"{str(idx).zfill(pad_width)}_{sanitize_filename(title)}"
            ok = download_pdf(pdf_url, output_folder, filename_base, max_retries=max_retries)
            if ok:
                status = "success"
                print(f"  → ✅ success via {source}")
            else:
                error_msg = f"PDF download failed from {source}: {pdf_url}"
                print(f"  → ❌ download failed ({source})")
        else:
            error_msg = "No PDF URL found after all cascade tiers"
            print(f"  → ❌ no PDF URL found")

        # --- Log row ---
        csv_writer.writerow({
            "#": idx,
            "apa_reference": apa_ref,
            "resolved_doi": doi or "",
            "pdf_source": source,
            "status": status,
            "error_message": error_msg,
        })
        log_fh.flush()

        results.append({
            "idx": idx,
            "title": title,
            "doi": doi or "",
            "source": source,
            "status": status,
        })

        # --- Rate-limit courtesy delay (skip after last item) ---
        if idx < total:
            time.sleep(delay)

    # ------------------------------------------------------------------
    # Cleanup and final report
    # ------------------------------------------------------------------
    log_fh.close()
    bar.close()

    logger.info("CSV log written to: %s", log_file)
    print_final_table(results)


# =============================================================================
# ENTRY POINT
# =============================================================================

if __name__ == "__main__":
    main()
