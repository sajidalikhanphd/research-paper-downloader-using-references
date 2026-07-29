# Research Paper Downloader using References

> Paste a list of APA-formatted academic references — get the PDFs automatically.

[![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## What it does

This tool accepts a plain-text list of APA-formatted academic references, resolves each one to a DOI via the [Crossref API](https://www.crossref.org/documentation/retrieve-metadata/rest-api/), finds a legal open-access PDF via [Unpaywall](https://unpaywall.org/), and downloads each paper to a local folder — named and numbered in the same order as your reference list.

It ships as two components you can use independently:

| Component | File | Use case |
|---|---|---|
| **Python script** | `download_papers.py` | Terminal — bulk-downloads PDFs to disk |
| **Browser UI** | `download_papers_ui.html` | Browser — visual interface, no install needed |

---

## Quick start

### Python script

```bash
# 1. Install dependencies (one time)
pip install habanero requests tqdm

# 2. Edit references.txt with your APA references (one per line)

# 3. Run
python3 download_papers.py --email you@university.edu
```

PDFs are saved to `./downloaded_papers/` named `01_Title.pdf`, `02_Title.pdf`, …

### Browser UI

```bash
# Serve locally to avoid CORS issues
python3 -m http.server 8080
# Open: http://localhost:8080/download_papers_ui.html
```

---

## Files in this repository

| File | Description |
|---|---|
| `download_papers.py` | Main Python script — full cascade: Crossref → Unpaywall → DOI redirect → Scholar |
| `download_papers_ui.html` | Self-contained browser UI — zero dependencies, pure HTML/CSS/JS |
| `references.txt` | Sample APA references (10 landmark AI/ML papers) |
| `USER_MANUAL.md` | Complete user manual covering all features, troubleshooting, and FAQ |
| `download-papers-plan.md` | Architecture and implementation plan |

---

## Output

```
downloaded_papers/
├── 01_Attention_is_all_you_need.pdf
├── 02_Deep_learning.pdf
├── 03_BERT_Pre_training_of_deep_bidirectional_transformers.pdf
└── ...

download_log.csv        ← full audit trail for every reference
```

---

## CLI flags

```
python3 download_papers.py [OPTIONS]

  --input    Path to APA references file       (default: references.txt)
  --output   Output folder for PDFs            (default: ./downloaded_papers)
  --email    Unpaywall API email  [required]
  --delay    Seconds between requests          (default: 1.0)
  --retries  Max HTTP retries per request      (default: 3)
  --log      CSV log file path                 (default: download_log.csv)
```

---

## PDF source cascade

```
1. Unpaywall API          — legal open-access PDFs
2. DOI.org redirect       — direct PDF links via publisher redirect
3. Google Scholar scrape  — best-effort fallback (may be blocked by CAPTCHA)
```

---

## Requirements

- Python 3.8+
- `pip install habanero requests tqdm`
- A real email address for the Unpaywall API

---

## Documentation

See **[USER_MANUAL.md](USER_MANUAL.md)** for full setup instructions, configuration reference, troubleshooting guide, and FAQ.

---

## License

MIT © 2025 Sajid Ali Khan
