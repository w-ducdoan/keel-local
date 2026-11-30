# First-run setup and data credentials

Keel runs on your computer and listens on `http://localhost:6870`. This portfolio-free edition has no connection to anyone's brokerage account or personal portfolio files.

## Required software

- Git
- Python 3.12 or newer
- Internet access for package installation and live data

From Windows PowerShell, in the cloned `keel-local` folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## SEC filings and financial statements

SEC data requires a descriptive contact in Keel's request `User-Agent`; **this is an email/contact string, not an API key or an EDGAR account**. Set your own name and email. The SEC's [automated access guidance](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) describes the contact requirement.

For the current PowerShell window, set it before starting Keel:

```powershell
$env:KEEL_SEC_CONTACT = "Keel local research Your Name you@example.com"
.\.venv\Scripts\python.exe run.py
```

To save it for future PowerShell windows, run this once with your own details, then open a new window:

```powershell
[Environment]::SetEnvironmentVariable("KEEL_SEC_CONTACT", "Keel local research Your Name you@example.com", "User")
```

Without this contact, Keel still runs, but SEC-powered financial statements, filings, segments, and 13F views may be unavailable.

## FRED economic data

A FRED API key is **optional**. Without one, Keel downloads its built-in FRED series through FRED's public CSV endpoint. If you want to use the FRED API, request your own key through [FRED's API key page](https://fred.stlouisfed.org/docs/api/fred/v2/api_key.html); FRED says API users need a registered key and should use their own key.

For the current PowerShell window:

```powershell
$env:FRED_API_KEY = "paste-your-own-FRED-key"
```

Or save it for future PowerShell windows:

```powershell
[Environment]::SetEnvironmentVariable("FRED_API_KEY", "paste-your-own-FRED-key", "User")
```

After setting it permanently, open a new PowerShell window. Keep your key out of Git; `.env`, `.secrets/`, and local `data/` are ignored by this repository.

## Other data sources

- Yahoo Finance prices and company data use `yfinance`; no Yahoo API key is configured or required by Keel.
- SEC EDGAR uses the contact above, not an API key.
- News feeds and FINRA data do not require credentials in this edition.
- Robinhood, Alpha Vantage, and EIA credentials are not needed for this portfolio-free local edition.

Each relative should run their own local copy. Do not host one shared instance for others; the quote source's terms are described in the main README.
