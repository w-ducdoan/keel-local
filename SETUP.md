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

## Install with an AI coding assistant

Use a coding-assistant mode that can access the relative's local terminal and files. A chat-only assistant can explain the steps but cannot clone or run software on that computer. The repository is public, so anyone can clone it without an invitation. GitHub sign-in may still be needed if they hit GitHub's unauthenticated download limits.

They can give the assistant this prompt (without pasting any credentials into the chat):

```text
Install and run the portfolio-free Keel app from https://github.com/w-ducdoan/keel-local on this computer. Use Python 3.12 or newer, create a local .venv, install requirements.txt, and run run.py from the repository folder. Keep it bound to localhost; do not expose it to the network. Do not connect Robinhood, import a portfolio, or add portfolio data. For SEC filings, explain that I must set my own contact email locally. A FRED API key is optional. Never ask me to paste an email or API key into this chat, and do not read, print, or commit values from .secrets/. If a credential is needed, pause and tell me how to enter it locally. After startup, open http://localhost:6870 and report whether it responds.
```

## Enter credentials on this computer

Do not send the SEC contact or FRED key to the assistant. In PowerShell, from the cloned repository folder, create the ignored secrets folder and open the files locally:

```powershell
New-Item -ItemType Directory -Force .secrets | Out-Null
Set-Content -Path .secrets\sec_user_agent -Value ""
notepad .secrets\sec_user_agent
```

Enter a descriptive application name and your contact email in Notepad, save, and close it. For example: `Keel local research Your Name you@example.com`. This contact string is required for SEC-powered data; it is not an SEC API key or account.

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

You can also store your own key locally instead of setting an environment variable:

```powershell
Set-Content -Path .secrets\fred_api_key -Value ""
notepad .secrets\fred_api_key
```

Paste the key into Notepad, save, and close it. Keel reads this ignored file. Do not paste the key into the coding-assistant chat or a tracked project file.

## Other data sources

- Yahoo Finance prices and company data use `yfinance`; no Yahoo API key is configured or required by Keel.
- SEC EDGAR uses the contact above, not an API key.
- News feeds and FINRA data do not require credentials in this edition.
- Robinhood, Alpha Vantage, and EIA credentials are not needed for this portfolio-free local edition.

Each relative should run their own local copy. Do not host one shared instance for others; the quote source's terms are described in the main README.
