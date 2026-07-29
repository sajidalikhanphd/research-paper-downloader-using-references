#!/usr/bin/env python3
"""
download_papers.py
==================
Reads APA-formatted references from a plain-text file and automatically
downloads the corresponding research paper PDFs into a local folder.

Required dependencies (install once):
    pip install habanero requests tqdm

Standard-library modules used (no install needed):
    difflib, csv, time, os, re, logging, argparse, urllib.parse
"""

# ── DEPENDENCIES ──────────────────────────────────────────────────────────────
# pip install habanero requests tqdm
# ─────────────────────────────────────────────────────────────────────────────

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
except ImportError:
    raise SystemExit("Missing dependency: run  pip install habanero")

try:
    from tqdm import tqdm
    TQDM_AVAILABLE = True
except ImportError:
    TQDM_AVAILABLE = False


# ── CONFIGURATION ─────────────────────────────────────────────────────────────
# Edit these values before running, or override them via CLI flags (see --help).
INPUT_FILE       = "references.txt"          # Path to APA references file
OUTPUT_FOLDER    = "./downloaded_papers"     # Folder where PDFs are saved
UNPAYWALL_EMAIL  = "youremail@example.com"  # Required by Unpaywall API ToS
REQUEST_DELAY    = 1.0                       # Seconds to wait between papers
MAX_RETRIES      = 3                         # HTTP retry attempts per request
LOG_FILE         = "download_log.csv"        # CSV log file path
FUZZY_THRESHOLD  = 0.6                       # Min similarity score for DOI match
# ─────────────────────────────────────────────────────────────────────────────


# ── CONSTANTS ─────────────────────────────────────────────────────────────────
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
}

# A small pool of UA strings rotated for Scholar requests to reduce fingerprinting
USER_AGENT_POOL = [
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_4) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) "
        "Version/16.4 Safari/605.1.15"
    ),
    (
        "Mozilla/5.0 (X11; Linux x86_64; rv:125.0) "
        "Gecko/20100101 Firefox/125.0"
    ),
    (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) "
        "Gecko/20100101 Firefox/125.0"
    ),
]
# ─────────────────────────────────────────────────────────────────────────────


# ── LOGGING SETUP ─────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s | %(message)s",
)
logger = logging.getLogger(__name__)
# ─────────────────────────────────────────────────────────────────────────────


# ══════════════════════════════════════════════════════════════════════════════
# UTILITY FUNCTIONS
# ══════════════════════════════════════════════════════════════════════════════

def sanitize_filename(text: str, max_len: int = 80) -> str:
    """
    Convert an arbitrary string into a safe filesystem filename.

    Replaces all non-alphanumeric characters with underscores, collapses
    consecutive underscores, strips leading/trailing underscores, and
    truncates to ``max_len`` characters.

    Parameters
    ----------
    text : str
        The raw string (e.g. an article title or DOI).
    max_len : int
        Maximum allowed filename length (excluding the ``.pdf`` extension).

    Returns
    -------
    str
        A sanitized filename string without extension.
    """
    safe = re.sub(r"[^\w]", "_", text)          # replace non-word chars
    safe = re.sub(r"_+", "_", safe)              # collapse consecutive underscores
    safe = safe.strip("_")                        # strip leading/trailing underscores
    return safe[:max_len]


def parse_apa_reference(apa_string: str) -> dict:
    """
    Parse a single APA-formatted reference string into its components.

    Extraction strategy:
    - Authors:  everything before the first ``(YYYY)`` year block.
    - Year:     the 4-digit number inside the first ``(YYYY)`` group.
    - Title:    the first sentence immediately following the ``(YYYY)`` block,
                terminated by a period followed by whitespace or end-of-string.
    - Fallback: if the pattern does not match, the entire ``apa_string`` is
                used as the title so that a Crossref query is still attempted.

    Parameters
    ----------
    apa_string : str
        A single APA reference line, e.g.:
        ``Author, A. B. (2020). Article title here. Journal, 10(2), 1–10.``

    Returns
    -------
    dict
        Keys: ``title`` (str), ``authors`` (str), ``year`` (str).
        All values default to empty string if not found.
    """
    result = {"title": "", "authors": "", "year": ""}

    if not apa_string or not apa_string.strip():
        return result

    apa_string = apa_string.strip()

    # Match the (YYYY) or (YYYY, Month DD) year block
    year_pattern = re.compile(r"\((\d{4})[^)]*\)\.")

    match = year_pattern.search(apa_string)
    if not match:
        # No year found — use the whole string as the title fallback
        result["title"] = apa_string
        return result

    result["year"]    = match.group(1)
    result["authors"] = apa_string[: match.start()].strip().rstrip(",").strip()

    # Everything after the closing ")." of the year block
    after_year = apa_string[match.end():].strip()

    # The title is the first sentence: up to the first ". " or end-of-string.
    # We look for a period followed by a space/newline or end, but not inside
    # common abbreviations handled by requiring the char after period to be
    # uppercase or end-of-string.
    title_match = re.match(r"^(.*?)\.\s", after_year)
    if title_match:
        result["title"] = title_match.group(1).strip()
    else:
        # No period+space found — take everything (possibly a title with no journal)
        result["title"] = after_year.rstrip(".").strip()

    return result


# ══════════════════════════════════════════════════════════════════════════════
# DOI RESOLUTION
# ══════════════════════════════════════════════════════════════════════════════

def get_doi_from_crossref(
    title: str,
    max_retries: int = MAX_RETRIES,
    delay: float = REQUEST_DELAY,
) -> Optional[str]:
    """
    Query the Crossref API to find the best-matching DOI for a given title.

    Uses ``habanero.Crossref().works()`` with ``query_title`` and fetches up
    to 5 candidates.  Each candidate title is compared to the query title
    using ``difflib.SequenceMatcher``; the candidate whose normalised
    similarity score exceeds ``FUZZY_THRESHOLD`` wins.

    Parameters
    ----------
    title : str
        The article title extracted from the APA reference.
    max_retries : int
        Number of retry attempts on network / API errors.
    delay : float
        Seconds to sleep between retry attempts (doubled each attempt).

    Returns
    -------
    str or None
        The DOI string (e.g. ``"10.1000/xyz123"``) or ``None`` if no
        sufficiently similar result was found.
    """
    if not title:
        logger.warning("get_doi_from_crossref: empty title — skipping")
        return None

    cr = Crossref()
    title_lower = title.lower().strip()

    for attempt in range(max_retries):
        try:
            response = cr.works(query_title=title, limit=5)
            items = response.get("message", {}).get("items", [])
            if not items:
                logger.warning("Crossref returned no results for: %s", title)
                return None

            best_doi   = None
            best_score = 0.0

            for item in items:
                # Crossref returns title as a list
                candidate_titles = item.get("title", [])
                if not candidate_titles:
                    continue
                candidate = candidate_titles[0].lower().strip()
                score = difflib.SequenceMatcher(
                    None, title_lower, candidate
                ).ratio()
                if score > best_score:
                    best_score = score
                    best_doi   = item.get("DOI")

            if best_score >= FUZZY_THRESHOLD and best_doi:
                logger.info(
                    "DOI found (score=%.2f): %s → %s", best_score, title, best_doi
                )
                return best_doi
            else:
                logger.warning(
                    "No DOI above threshold (best=%.2f) for: %s", best_score, title
                )
                return None

        except Exception as exc:
            wait = delay * (2 ** attempt)
            logger.warning(
                "Crossref attempt %d/%d failed: %s. Retrying in %.1fs…",
                attempt + 1, max_retries, exc, wait,
            )
            time.sleep(wait)

    logger.error("All Crossref retries exhausted for: %s", title)
    return None


# ══════════════════════════════════════════════════════════════════════════════
# PDF URL RESOLUTION — CASCADE OF SOURCES
# ══════════════════════════════════════════════════════════════════════════════

def get_pdf_url_from_unpaywall(
    doi: str,
    email: str = UNPAYWALL_EMAIL,
    max_retries: int = MAX_RETRIES,
    delay: float = REQUEST_DELAY,
) -> Optional[str]:
    """
    Query the Unpaywall API to find a legal open-access PDF URL for a DOI.

    Endpoint: ``https://api.unpaywall.org/v2/{doi}?email={email}``

    The response JSON is inspected for:
    1. ``best_oa_location.url_for_pdf``  (preferred)
    2. First non-null ``url_for_pdf`` in ``oa_locations`` list  (fallback)

    Parameters
    ----------
    doi : str
        The DOI string.
    email : str
        A valid e-mail address required by Unpaywall's Terms of Service.
    max_retries : int
        Number of retry attempts on network errors.
    delay : float
        Base sleep duration; doubles each retry.

    Returns
    -------
    str or None
        A direct PDF URL, or ``None`` if none found.
    """
    url = f"https://api.unpaywall.org/v2/{doi}?email={urllib.parse.quote(email)}"

    for attempt in range(max_retries):
        try:
            resp = requests.get(url, headers=BROWSER_HEADERS, timeout=15)
            if resp.status_code == 404:
                logger.info("Unpaywall: DOI not found — %s", doi)
                return None
            if resp.status_code == 429:
                logger.warning("Unpaywall: rate-limited; waiting 30 s…")
                time.sleep(30)
                continue
            resp.raise_for_status()

            data = resp.json()

            # 1. Preferred: best_oa_location
            best = data.get("best_oa_location") or {}
            pdf_url = best.get("url_for_pdf")
            if pdf_url:
                logger.info("Unpaywall: PDF found via best_oa_location → %s", pdf_url)
                return pdf_url

            # 2. Fallback: iterate oa_locations
            for loc in data.get("oa_locations", []):
                pdf_url = loc.get("url_for_pdf")
                if pdf_url:
                    logger.info("Unpaywall: PDF found via oa_locations → %s", pdf_url)
                    return pdf_url

            logger.info("Unpaywall: no PDF URL found for DOI %s", doi)
            return None

        except requests.exceptions.RequestException as exc:
            wait = delay * (2 ** attempt)
            logger.warning(
                "Unpaywall attempt %d/%d failed: %s. Retrying in %.1fs…",
                attempt + 1, max_retries, exc, wait,
            )
            time.sleep(wait)

    logger.error("All Unpaywall retries exhausted for DOI: %s", doi)
    return None


def get_pdf_url_from_doi_redirect(
    doi: str,
    max_retries: int = MAX_RETRIES,
) -> Optional[str]:
    """
    Attempt to resolve a PDF URL by following the DOI.org redirect chain.

    Issues a GET to ``https://doi.org/{doi}`` with browser-like headers and
    ``allow_redirects=True``.  The final URL is inspected:
    - If it ends with ``.pdf``, it is returned directly.
    - If the ``Content-Type`` response header contains ``application/pdf``,
      the final URL is returned.

    This is a best-effort heuristic; most publisher landing pages will NOT
    resolve to a PDF, in which case ``None`` is returned.

    Parameters
    ----------
    doi : str
        The DOI string.
    max_retries : int
        Number of retry attempts on network errors.

    Returns
    -------
    str or None
        A direct PDF URL, or ``None``.
    """
    doi_url = f"https://doi.org/{doi}"

    for attempt in range(max_retries):
        try:
            resp = requests.get(
                doi_url,
                headers=BROWSER_HEADERS,
                allow_redirects=True,
                timeout=15,
                stream=True,   # avoid downloading full page body
            )
            final_url    = resp.url
            content_type = resp.headers.get("Content-Type", "")

            resp.close()  # we only needed headers / redirect chain

            if final_url.lower().endswith(".pdf"):
                logger.info("DOI redirect: PDF URL detected → %s", final_url)
                return final_url
            if "application/pdf" in content_type:
                logger.info("DOI redirect: PDF Content-Type at → %s", final_url)
                return final_url

            logger.info("DOI redirect: landed on non-PDF page — %s", final_url)
            return None

        except requests.exceptions.RequestException as exc:
            wait = 2 ** attempt
            logger.warning(
                "DOI redirect attempt %d/%d failed: %s. Retrying in %ds…",
                attempt + 1, max_retries, exc, wait,
            )
            time.sleep(wait)

    return None


def get_pdf_url_from_scholar(
    title: str,
    doi: Optional[str] = None,
    max_retries: int = MAX_RETRIES,
) -> Optional[str]:
    """
    Best-effort Google Scholar scrape to find a PDF link for an article.

    Constructs a Scholar search URL using the article title (URL-encoded),
    then scans the HTML response for direct ``.pdf`` links or Scholar's
    ``[PDF]`` anchor pattern.

    **Important caveats**
    - Google Scholar is not an official API.  This tier is explicitly labelled
      ``"Scholar (scrape)"`` in the log.
    - If a 429 response or CAPTCHA-like page is detected, the function
      immediately returns ``None`` without further retries.
    - User-Agent strings are rotated from a small pool to reduce fingerprinting.

    Parameters
    ----------
    title : str
        The article title.
    doi : str or None
        Optionally appended to the query for better precision.
    max_retries : int
        Number of retry attempts on network errors (not on 429/CAPTCHA).

    Returns
    -------
    str or None
        The first candidate PDF URL found, or ``None``.
    """
    query = title
    if doi:
        query = f"{title} {doi}"

    encoded = urllib.parse.quote_plus(query)
    scholar_url = f"https://scholar.google.com/scholar?q={encoded}"

    for attempt in range(max_retries):
        ua = USER_AGENT_POOL[attempt % len(USER_AGENT_POOL)]
        headers = dict(BROWSER_HEADERS)
        headers["User-Agent"] = ua

        try:
            resp = requests.get(scholar_url, headers=headers, timeout=15)

            # CAPTCHA / rate-limit detection
            if resp.status_code == 429:
                logger.warning("Scholar: rate-limited (429) — aborting Scholar tier")
                return None
            if "unusual traffic" in resp.text.lower() or "captcha" in resp.text.lower():
                logger.warning("Scholar: CAPTCHA detected — aborting Scholar tier")
                return None

            resp.raise_for_status()

            html = resp.text

            # Pattern 1: direct .pdf href in the page
            pdf_links = re.findall(r'href="(https?://[^"]+\.pdf)"', html)
            if pdf_links:
                logger.info("Scholar scrape: direct PDF link → %s", pdf_links[0])
                return pdf_links[0]

            # Pattern 2: Scholar's [PDF] sidebar link pattern
            # Scholar wraps PDF links as /scholar?...&url=<encoded_pdf>
            gs_pdf = re.findall(
                r'href="(/scholar\?[^"]*(?:pdf|PDF)[^"]*)"', html
            )
            if gs_pdf:
                full_url = "https://scholar.google.com" + gs_pdf[0]
                logger.info("Scholar scrape: Scholar PDF sidebar → %s", full_url)
                return full_url

            logger.info("Scholar scrape: no PDF links found for: %s", title)
            return None

        except requests.exceptions.RequestException as exc:
            wait = 2 ** attempt
            logger.warning(
                "Scholar attempt %d/%d failed: %s. Retrying in %ds…",
                attempt + 1, max_retries, exc, wait,
            )
            time.sleep(wait)

    return None


# ══════════════════════════════════════════════════════════════════════════════
# PDF DOWNLOAD
# ══════════════════════════════════════════════════════════════════════════════

def download_pdf(
    pdf_url: str,
    output_folder: str,
    filename_base: str,
    max_retries: int = MAX_RETRIES,
) -> bool:
    """
    Download a PDF from ``pdf_url`` and save it to ``output_folder``.

    Validates that the downloaded content is actually a PDF by checking:
    1. The ``Content-Type`` response header contains ``application/pdf``.
    2. The first 4 bytes of the response body equal ``b'%PDF'`` (magic bytes).

    If neither check passes, the file is NOT saved and the function returns
    ``False`` to avoid silently saving HTML error pages.

    Parameters
    ----------
    pdf_url : str
        The direct URL to the PDF resource.
    output_folder : str
        Local directory where the PDF will be saved.
    filename_base : str
        Sanitized base name (without extension) for the saved file.
    max_retries : int
        Number of retry attempts on network errors.

    Returns
    -------
    bool
        ``True`` if the PDF was downloaded and saved successfully,
        ``False`` otherwise.
    """
    os.makedirs(output_folder, exist_ok=True)
    output_path = os.path.join(output_folder, f"{filename_base}.pdf")

    for attempt in range(max_retries):
        try:
            resp = requests.get(
                pdf_url,
                headers=BROWSER_HEADERS,
                timeout=30,
                stream=True,
                allow_redirects=True,
            )

            # Handle common HTTP error codes explicitly
            if resp.status_code == 403:
                logger.warning("download_pdf: 403 Forbidden — %s", pdf_url)
                return False
            if resp.status_code == 404:
                logger.warning("download_pdf: 404 Not Found — %s", pdf_url)
                return False
            if resp.status_code == 429:
                logger.warning("download_pdf: 429 Rate Limited — waiting 30 s")
                time.sleep(30)
                continue

            resp.raise_for_status()

            content_type = resp.headers.get("Content-Type", "")

            # Read first chunk to do magic-byte check
            first_chunk = next(resp.iter_content(chunk_size=1024), b"")
            is_pdf_content_type = "application/pdf" in content_type
            is_pdf_magic        = first_chunk[:4] == b"%PDF"

            if not is_pdf_content_type and not is_pdf_magic:
                logger.warning(
                    "download_pdf: response is not a PDF "
                    "(Content-Type=%s, magic=%s) — %s",
                    content_type, first_chunk[:8], pdf_url,
                )
                return False

            # Write to disk (first chunk already read)
            with open(output_path, "wb") as fh:
                fh.write(first_chunk)
                for chunk in resp.iter_content(chunk_size=8192):
                    if chunk:
                        fh.write(chunk)

            logger.info("download_pdf: saved → %s", output_path)
            return True

        except requests.exceptions.RequestException as exc:
            wait = 2 ** attempt
            logger.warning(
                "download_pdf attempt %d/%d failed: %s. Retrying in %ds…",
                attempt + 1, max_retries, exc, wait,
            )
            time.sleep(wait)

    logger.error("download_pdf: all retries exhausted for %s", pdf_url)
    return False


# ══════════════════════════════════════════════════════════════════════════════
# REPORTING
# ══════════════════════════════════════════════════════════════════════════════

def print_final_table(results: list) -> None:
    """
    Print a formatted checklist table to stdout summarising all download results.

    Each row contains: index, truncated title, DOI, PDF source, and status icon.
    A summary count line is printed below the table.

    Parameters
    ----------
    results : list of dict
        Each dict has keys: ``title``, ``doi``, ``source``, ``status`` (bool),
        ``error``.
    """
    # Column widths
    W_IDX    = 4
    W_TITLE  = 38
    W_DOI    = 22
    W_SOURCE = 14
    W_STATUS = 6

    sep_line = (
        "┼".join([
            "─" * (W_IDX    + 2),
            "─" * (W_TITLE  + 2),
            "─" * (W_DOI    + 2),
            "─" * (W_SOURCE + 2),
            "─" * (W_STATUS + 2),
        ])
    )
    top_line    = sep_line.replace("┼", "┬").replace("─", "─")
    bottom_line = sep_line.replace("┼", "┴")
    header_sep  = sep_line

    def row(idx, title, doi, source, status_icon):
        title  = (title  or "")[:W_TITLE ].ljust(W_TITLE )
        doi    = (doi    or "N/A")[:W_DOI].ljust(W_DOI   )
        source = (source or "—")[:W_SOURCE].ljust(W_SOURCE)
        idx_s  = str(idx).rjust(W_IDX)
        status_s = status_icon.center(W_STATUS)
        return f"│ {idx_s} │ {title} │ {doi} │ {source} │ {status_s} │"

    print("\n" + "┌" + top_line + "┐")
    print(row("#", "Title", "DOI", "Source", "Status"))
    print("├" + header_sep + "┤")

    success_count = 0
    for i, r in enumerate(results, start=1):
        icon = "✅" if r["status"] else "❌"
        if r["status"]:
            success_count += 1
        print(row(i, r["title"], r["doi"], r["source"], icon))

    print("└" + bottom_line + "┘")
    print(
        f"\nDownloaded {success_count}/{len(results)} papers successfully.\n"
    )


# ══════════════════════════════════════════════════════════════════════════════
# MAIN PIPELINE
# ══════════════════════════════════════════════════════════════════════════════

def main() -> None:
    """
    Entry point.  Reads APA references, resolves DOIs, downloads PDFs, and
    writes a CSV log plus a final checklist table.

    CLI flags (all optional — override the CONFIGURATION block above):
        --input        Path to the APA references file
        --output       Path to the output folder for PDFs
        --email        Unpaywall API e-mail
        --delay        Seconds between requests
        --retries      Max HTTP retry attempts
        --log          Path to the CSV log file
    """
    parser = argparse.ArgumentParser(
        description="Download research paper PDFs from APA references."
    )
    parser.add_argument("--input",   default=INPUT_FILE,      help="APA references file")
    parser.add_argument("--output",  default=OUTPUT_FOLDER,   help="Output folder for PDFs")
    parser.add_argument("--email",   default=UNPAYWALL_EMAIL, help="Unpaywall API e-mail")
    parser.add_argument("--delay",   default=REQUEST_DELAY,   type=float, help="Delay between requests (s)")
    parser.add_argument("--retries", default=MAX_RETRIES,     type=int,   help="Max retries per HTTP request")
    parser.add_argument("--log",     default=LOG_FILE,        help="CSV log file path")
    args = parser.parse_args()

    input_file    = args.input
    output_folder = args.output
    email         = args.email
    delay         = args.delay
    max_retries   = args.retries
    log_file      = args.log

    # ── Read references ───────────────────────────────────────────────────────
    if not os.path.isfile(input_file):
        raise SystemExit(
            f"Input file not found: '{input_file}'\n"
            f"Create it or pass a different path with --input"
        )

    with open(input_file, "r", encoding="utf-8") as fh:
        references = [line.strip() for line in fh if line.strip()]

    total = len(references)
    if total == 0:
        raise SystemExit("Input file is empty — nothing to download.")

    print(f"\n📚 Found {total} reference(s) in '{input_file}'")
    print(f"📂 Output folder : {output_folder}")
    print(f"📋 Log file      : {log_file}\n")

    # ── Open CSV log ──────────────────────────────────────────────────────────
    os.makedirs(os.path.dirname(log_file) if os.path.dirname(log_file) else ".", exist_ok=True)
    csv_fh  = open(log_file, "w", newline="", encoding="utf-8")
    writer  = csv.writer(csv_fh)
    writer.writerow(["#", "apa_reference", "resolved_doi", "pdf_source", "status", "error_message"])

    results = []  # collect for final table

    # ── Wrap iterable with tqdm if available ──────────────────────────────────
    ref_iter = (
        tqdm(references, desc="Processing", unit="paper")
        if TQDM_AVAILABLE
        else references
    )

    # ── Main loop ─────────────────────────────────────────────────────────────
    for idx, apa_string in enumerate(ref_iter, start=1):

        doi        = None
        pdf_url    = None
        source     = None
        status     = False
        error_msg  = ""

        # 1. Parse APA reference
        parsed = parse_apa_reference(apa_string)
        title  = parsed.get("title") or apa_string

        print(f"[{idx}/{total}] Processing: \"{title[:70]}\"")

        # 2. Resolve DOI via Crossref
        try:
            doi = get_doi_from_crossref(title, max_retries=max_retries, delay=delay)
        except Exception as exc:
            error_msg = f"Crossref error: {exc}"
            logger.error(error_msg)

        if not doi:
            if not error_msg:
                error_msg = "No DOI found via Crossref"
            print(f"  ↳ ❌ {error_msg}")
            writer.writerow([idx, apa_string, "", "", "failed", error_msg])
            results.append({"title": title, "doi": None, "source": None, "status": False, "error": error_msg})
            time.sleep(delay)
            continue

        # 3a. Try Unpaywall
        try:
            pdf_url = get_pdf_url_from_unpaywall(doi, email=email, max_retries=max_retries, delay=delay)
            if pdf_url:
                source = "Unpaywall"
        except Exception as exc:
            logger.warning("Unpaywall error: %s", exc)

        # 3b. Try DOI.org redirect
        if not pdf_url:
            try:
                pdf_url = get_pdf_url_from_doi_redirect(doi, max_retries=max_retries)
                if pdf_url:
                    source = "DOI redirect"
            except Exception as exc:
                logger.warning("DOI redirect error: %s", exc)

        # 3c. Try Google Scholar scrape (best-effort)
        if not pdf_url:
            try:
                pdf_url = get_pdf_url_from_scholar(title, doi=doi, max_retries=max_retries)
                if pdf_url:
                    source = "Scholar (scrape)"
            except Exception as exc:
                logger.warning("Scholar scrape error: %s", exc)

        # 4. Download PDF
        if pdf_url:
            # Zero-pad the index to match the total width (e.g. 01, 02 … 10 for 10 refs)
            pad = len(str(total))
            ref_prefix = str(idx).zfill(pad)
            title_part = sanitize_filename(title) or sanitize_filename(doi)
            filename_base = f"{ref_prefix}_{title_part}"
            try:
                status = download_pdf(
                    pdf_url,
                    output_folder,
                    filename_base,
                    max_retries=max_retries,
                )
                if not status:
                    error_msg = f"download_pdf returned False for {pdf_url}"
            except Exception as exc:
                error_msg = f"Download exception: {exc}"
                logger.error(error_msg)
        else:
            error_msg = "No PDF URL found across all sources"

        # 5. Log result
        status_str = "success" if status else "failed"
        icon       = "✅" if status else "❌"
        src_label  = source or "—"

        print(f"  ↳ {icon} {status_str} via {src_label}" + (f" | {error_msg}" if error_msg and not status else ""))

        writer.writerow([idx, apa_string, doi or "", src_label, status_str, error_msg])
        results.append({
            "title":  title,
            "doi":    doi,
            "source": src_label,
            "status": status,
            "error":  error_msg,
        })

        time.sleep(delay)

    # ── Close CSV ─────────────────────────────────────────────────────────────
    csv_fh.flush()
    csv_fh.close()

    # ── Final checklist table ─────────────────────────────────────────────────
    print_final_table(results)
    print(f"📋 Full log saved to: {log_file}")


# ── ENTRY POINT ───────────────────────────────────────────────────────────────
if __name__ == "__main__":
    main()
