# Running the service on a Windows server (next to the .NET portal)

The portal calls the service server-to-server. Keep the service on an internal address; never expose it to the internet.

## One-time setup
1. Install **Python 3.11 or 3.12** (64-bit) for all users.
2. Install **Tesseract OCR** (the UB Mannheim Windows installer). In the installer's language list tick **Hindi** and
   **Punjabi** next to English. Default path: `C:\Program Files\Tesseract-OCR\`.
3. Copy this folder to, say, `D:\samadhan-service`, then in a terminal there:
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
4. Copy the exported model folder to `D:\samadhan-service\models\status_onnx\` (config.json + seed0 seed1 seed2).
5. Check it: `python check_model.py`, then `python run.py` and open http://127.0.0.1:8000 for the demo page.

## Settings for production (environment variables)
```
SAMADHAN_API_KEY=<long random string, also given to the portal>
SAMADHAN_UI=0
SAMADHAN_DB_PATH=D:\samadhan-data\samadhan.sqlite3
SUPABASE_URL=https://YOUR_PROJECT_REF.supabase.co
SUPABASE_SECRET_KEY=<server-only Supabase secret key; never use the publishable key here>
TESSERACT_CMD=C:\Program Files\Tesseract-OCR\tesseract.exe      (only if it is not found automatically)
SAMADHAN_REVIEW_THRESHOLD=0.80
SAMADHAN_ATTACHMENT_REVIEW=1
```
A random key: `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

## Run as a Windows service (NSSM)
```
nssm install SamadhanService "D:\samadhan-service\.venv\Scripts\python.exe" "-m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1"
nssm set SamadhanService AppDirectory D:\samadhan-service
nssm set SamadhanService AppEnvironmentExtra SAMADHAN_API_KEY=... SAMADHAN_UI=0 SAMADHAN_DB_PATH=D:\samadhan-data\samadhan.sqlite3 SUPABASE_URL=... SUPABASE_SECRET_KEY=...
nssm set SamadhanService AppStdout D:\samadhan-service\logs\out.log
nssm set SamadhanService AppStderr D:\samadhan-service\logs\err.log
nssm start SamadhanService
```
Bind `127.0.0.1` if the portal is on the same machine. If the portal is on another machine, bind the internal IP and
allow only that machine in the Windows firewall.

## Optional: expose through IIS (TLS, one URL for the portal)
Install the **URL Rewrite** and **Application Request Routing** modules, enable the ARR proxy, then in the site's `web.config`:
```xml
<configuration><system.webServer><rewrite><rules>
  <rule name="samadhan" stopProcessing="true">
    <match url="^samadhan/(.*)" />
    <action type="Rewrite" url="http://127.0.0.1:8000/{R:1}" />
  </rule>
</rules></rewrite></system.webServer></configuration>
```
Raise IIS's `maxAllowedContentLength` to at least 50 MB (attachments travel as base64) and the ARR timeout to 120 s.

## Sizing
- Each worker loads the 3 models (about 0.5 GB of RAM). Start with **1 worker**; add a second only if the portal sends overlapping calls.
- About 0.15-0.5 s per remark on a CPU, plus 1-3 s per scanned page of OCR. Set `SAMADHAN_N_MODELS=1` to cut model time by about two thirds.
- OCR is limited to 2 files at a time (`SAMADHAN_OCR_CONCURRENCY`) so a burst of scans cannot freeze the server.

## Logs and privacy
The service logs only the method, path, status, time and request id; it never logs remarks, files or results. The
SQLite database stores grievance text, department remarks and assessment results, but not uploaded file bytes. Keep
the database and backups in a protected location, grant the service account access, and define retention/deletion.
