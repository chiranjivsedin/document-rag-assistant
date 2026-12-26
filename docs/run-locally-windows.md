# Running the prototype manually on Windows

A step-by-step guide to running the local RAG prototype (branch `integration`) by hand, with what each command does: the command-line scripts, the HTTP API and the web app. For how the pieces fit together, see [langchain-ollama-rag-architecture.md](langchain-ollama-rag-architecture.md).

Commands are written for **PowerShell**. Steps 1–4 are one-time setup; after that you only need steps 5–13.

## Before you start: four programs

| Program | Why | Check it with |
|---|---|---|
| **Python 3.10+** | Runs the app | `python --version` |
| **Docker Desktop** | Runs the PostgreSQL database | Docker Desktop open, whale icon in the system tray |
| **Ollama** | Runs the AI models on your laptop | `ollama --version` |
| **Node.js 22.12+** | Runs the web app (step 9 only) | `node --version` |

## 1. Go to the project and the right branch

```powershell
cd <path-to-your-clone>\RAG
git switch integration
```

- `cd` moves into the project folder. Every later command assumes you are here.
- `git switch` selects `integration`, the branch with the complete working application: scripts, HTTP API and web app. (`main` only has the initial scaffold; the other branches are earlier steps, all included in `integration`.)

## 2. Create the Python environment (one-time)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[ollama,pgvector,dev,api]"
```

- `python -m venv .venv` creates a private Python environment in the `.venv` folder, so this project's packages don't mix with other projects. Skip it if `.venv` already exists.
- `pip install -e ".[ollama,pgvector,dev,api]"` installs the app and its libraries:
  - `-e` means "editable": your code changes take effect without reinstalling.
  - `[ollama,pgvector,dev,api]` adds the optional groups: the Ollama connection, the PostgreSQL vector store, pytest and httpx for tests, and FastAPI and uvicorn for the HTTP API.
  - If you installed before the API existed, run this line again to add the `api` group.

Every command calls `.\.venv\Scripts\python.exe` directly, so you never need to "activate" the environment. That avoids PowerShell's script-permission errors.

## 3. Create your settings file (one-time)

```powershell
Copy-Item .env.example .env
```

- This copies the settings template to `.env`, which the app reads at startup. The defaults already point at the local database and Ollama, so you don't need to edit anything.
- Skip it if `.env` already exists.

## 4. Download the two AI models (one-time)

```powershell
ollama pull gemma3:4b
ollama pull nomic-embed-text
```

- `gemma3:4b` is the chat model that writes answers (about 3.3 GB).
- `nomic-embed-text` turns text into 768 numbers so passages with similar meaning can be found (about 270 MB).
- If a model is already downloaded and up to date, `pull` just confirms that. `ollama list` shows what is installed.

> **Git Bash instead of PowerShell?** Use forward slashes (`.venv/Scripts/python.exe`) and `cp .env.example .env`. Everything else is the same.

## 5. Start the services (every session)

1. **Start Docker Desktop** and wait until it says it is running.
2. **Start Ollama** from the Start menu. It runs in the system tray.
3. Start the database:

```powershell
docker compose up -d
docker compose ps
```

- `docker compose up -d` starts the database defined in `docker-compose.yml`: PostgreSQL 18 with pgvector, reachable only from your laptop at `127.0.0.1:5433`. `-d` runs it in the background. Your data is kept between restarts.
- `docker compose ps` shows its status. Wait until it says `(healthy)`, usually within a few seconds.

**Memory:** the two models need about 5 GB of free RAM. After a question they stay loaded for 30 minutes (`OLLAMA_KEEP_ALIVE_MINUTES` in `.env`), so the next answer doesn't wait for them to load again; lower it if your laptop is short of memory. If you see "model requires more system memory", close some apps or restart Ollama.

## 6. Add documents and index them

Two ways: **upload them in the web app** (step 9, the **Documents** screen), which stores and indexes them for you, or **copy them into the folder** and index them as below.

Put files in `documents\<product>\<version>\<doc_type>\`, for example:

```
documents\documentum\16.2\release-notes\notes.pdf
```

- The folder names become the product, version and document type, which you can filter by when asking. Folder names that are codes in the tag lists (for example `content-management\24.4\release-notes`) show with their labels; others still work and are marked "not in master list".
- Supported files: PDF (with selectable text), `.md` and `.txt`. Scanned PDFs without a text layer are skipped.
- `documents/` is git-ignored, so client files never get committed. Three fictional "Acme DMS" sample files (versions 1.0 and 2.0) may already be there for testing.

Then:

```powershell
.\.venv\Scripts\python.exe scripts\ingest.py
```

- This reads every file, splits it into chunks, turns each chunk into numbers with `nomic-embed-text`, and stores everything in the database.
- It ends with a summary such as `Done in 5.5s: 3 added, 0 updated, 0 unchanged, 0 removed, 3 chunks stored.`
- Re-run it whenever you add, change or delete files. Unchanged files are skipped, changed ones are replaced and deleted ones are removed, so repeat runs are quick.
- After changing `EMBEDDING_MODEL`, `CHUNK_SIZE` or `CHUNK_OVERLAP`, or updating to a version that changes how text is chunked, the next run re-processes every file once (it reports them as updated), which takes a while for large guides.
- To index a different folder, add `--documents-dir D:\some\folder`.

## 7. Ask a question

```powershell
.\.venv\Scripts\python.exe scripts\ask.py "Which features are deprecated?" --version 1.0
```

- **The question** goes in quotes.
- **`--version 1.0`** (optional) only uses documents from that version's folder. `--product acme-dms` does the same for product. `--k 5` changes how many passages it retrieves (default 3).
- **What happens:** it finds the passages closest in meaning, together with passages that share the question's rarer words (issue IDs, product names, versions), sends them to `gemma3:4b` with strict instructions to answer only from them, and prints the answer as it is written. Then it lists the **Sources**, where `[1]` in the answer is `[1]` in the list, each with its distance and which search found it (`vector`, `keyword` or `both`).
- **Time on a laptop CPU:** about 20–65 seconds when the question needs new passages (the model reads them first), a few seconds when it reuses the previous question's passages, and 15–30 seconds more when the model has to load: the first question after Ollama starts, or after 30 idle minutes.
- **Unanswerable questions:** if the documents don't contain the answer, it replies `I don't know based on the available documents.` A reply that is only a citation such as `[1]`, or only says the passages don't state the answer, is treated the same way.

## 8. Run the HTTP API (optional)

The API does the same as steps 6 and 7, but over HTTP, so other programs (such as the web app in step 9) can use it. It also runs the document library: uploading, listing, opening and deleting documents. Docker and Ollama must be running as in step 5.

Once, before the first start, add yourself as the first administrator (it asks for the password twice; at least 12 characters):

```powershell
.\.venv\Scripts\python.exe scripts\create_user.py yourname --name "Your Name" --role admin
```

Everyone else is added later by an administrator on the web app's **Users** screen. Then start the server:

```powershell
.\.venv\Scripts\python.exe -m uvicorn rag.api.app:app --host 127.0.0.1 --port 8000
```

- `uvicorn` is the web server; `rag.api.app:app` points it at the FastAPI app in `src\rag\api\app.py`.
- `--host 127.0.0.1` accepts connections only from your own machine. Every request except sign-in and `/health` needs a signed-in user, but the session cookie is only safe over HTTPS on a network: keep `127.0.0.1` until the server has HTTPS.
- `--port 8000` is the port: the API is at `http://127.0.0.1:8000`.
- Start it from the project folder: `DOCUMENTS_DIR` (default `documents`) is looked up from where you start it.
- The window stays busy while the server runs and shows one line per request. Press **Ctrl+C** to stop it.
- Run **one** server only: don't add `--workers`, and don't start a second copy while one is running. Indexing jobs and the document library's statuses live in this one process; a second one would index at the same time and reset the first one's work.

Signed in as an administrator (through the web app in step 9, in the same browser), open **http://127.0.0.1:8000/docs** to see every endpoint and try it ("Try it out", then "Execute"). From a second PowerShell window you can also call it directly, after signing in once (`$s` keeps the session cookie; pass `-WebSession $s` to every call). Windows PowerShell won't send the session cookie over plain `http` while it is marked Secure (browsers make an exception for `127.0.0.1`, PowerShell doesn't), so for these calls put `SESSION_COOKIE_SECURE=false` in your `.env` and restart the server. Only on your own machine: never on a server.

```powershell
# Sign in (asks for your password without showing it)
$cred = Get-Credential -UserName yourname -Message "Docs Assistant"
$login = @{ username = $cred.UserName; password = $cred.GetNetworkCredential().Password } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/auth/login -ContentType "application/json" -Body $login -SessionVariable s

# Are Ollama and the database reachable? (status "ok", or an error listing the problems)
Invoke-RestMethod http://127.0.0.1:8000/health

# Ask a question (same filters as ask.py)
$body = @{ question = "Which features are deprecated?"; version = "1.0" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/chat -ContentType "application/json" -Body $body -WebSession $s

# Index documents\ in the background, then check on the job until its status is no longer "running"
$job = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/documents/ingest -WebSession $s
Invoke-RestMethod "http://127.0.0.1:8000/documents/ingest/$($job.job_id)" -WebSession $s

# The document library: list it, upload a file, then delete it (uploading and deleting: administrators)
(Invoke-RestMethod http://127.0.0.1:8000/documents -WebSession $s).documents | Format-Table filename, status, product, version
$form = @{ file = Get-Item C:\path\to\notes.pdf; product = "content-management"; version = "24.4"; doc_type = "release-notes" }
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/documents -Form $form -WebSession $s   # needs PowerShell 7
Invoke-RestMethod http://127.0.0.1:8000/tags -WebSession $s   # the tag lists the values must come from
Invoke-RestMethod -Method Delete "http://127.0.0.1:8000/documents/<id from the list>" -WebSession $s

# Sign out
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/auth/logout -WebSession $s
```

- **`/health`** returns `status`, the two model names and a list of `problems` (empty when all is well).
- **`/chat`** takes `question` (required), `product`, `version` and `k` (1–20, default 5). It returns `answer`, `no_answer` (true for "I don't know"), and `sources`, each with a `number` matching the `[n]` in the answer and an `excerpt` (the whole passage the model was given). The whole answer arrives at once, after the same time as in step 7.
- **`/documents/ingest`** always indexes `DOCUMENTS_DIR`; it doesn't take a folder from the request. It answers straight away with a `job_id`. Checking that job shows `running`, then `succeeded` with the same counts `ingest.py` prints, or `failed` with a reason. Only one job runs at a time: starting a second one returns an error naming the running job.
- **Job history is kept in memory only.** After you stop or restart the server, old job ids are unknown (404), and a job that was running when you stopped it never finishes. Files it had already indexed stay indexed; run ingestion again to finish the rest. (Documents that job was indexing show as *pending* again once the server is back.)
- **`/documents`** is the document library. An upload takes a `.pdf`, `.md` or `.txt` file of up to 50 MB (`MAX_UPLOAD_MB` in `.env`) with a product, version and document type from the tag lists (`/tags`), stores it at `documents\<product>\<version>\<doc_type>\` and starts indexing it when it can. `GET /documents/{id}/file` returns the original (`?download=true` to save it). Deleting removes the file, its passages and its record, and is refused while indexing runs. The full list of rules and errors is in the [architecture guide](langchain-ollama-rag-architecture.md#76-document-library).
- **Errors** come back as `{"detail": "..."}` and PowerShell shows them in red: 401 when you aren't signed in (or the session ended after 8 hours), 403 when an ordinary user calls an administrator's endpoint, 422 for a bad request (for example `k` above 20), 503 when Ollama or the database is down (same messages as step 11 below), 502 when the model itself fails (for example not enough memory), 500 for anything unexpected.

## 9. Run the web app (optional)

The web app is a browser interface over the HTTP API, so start the API first (step 8) and leave it running. In a second PowerShell window:

```powershell
cd frontend
npm install
npm run dev
```

- `npm install` downloads the web app's libraries into `frontend\node_modules`. It is needed once, and again after the app's dependencies change.
- `npm run dev` starts the development server. Open **http://localhost:5173** in a browser and sign in with the account from step 8. It forwards the app's requests to the API at `127.0.0.1:8000`, so no extra setup is needed.
- **Chat:** type a question, optionally choose a product, version and number of passages (and, under **Tags**, a document type and extra tags), and press Enter. Click a `[n]` citation or a source card to read the full passage it came from.
- **Sidebar:** New chat, this session's questions (click one to jump back to it) and, for administrators, a Manage group (Tags, Ingestion, Users). The open chat survives a page reload; closing the tab, New chat or Sign out clears it. Your name at the top right opens the account menu: theme, Change password and Sign out. When a service is down, a notice above the page says answers are unavailable; administrators can open its details to see which service and why.
- **Documents:** the document library.
  - **Upload** a file with its product, version and document type, picked from the tag lists (nothing is typed), plus any extra tags. Mistakes are shown on the form before anything is sent.
  - The list shows every document, including files copied into the folder by hand, with its status: *Pending*, *Processing*, *Indexed* (with its number of passages) or *Failed* (with the reason). While a document is waiting, the list checks again every few seconds.
  - **Search** by name, path, product, version or type, and **filter** by status or by any tag. Each document shows its tags; a retired value or one not in the lists is marked. **Edit tags** changes a document's extra tags.
  - **Open** shows the original in a new tab; **Download** saves it.
  - **Delete** asks for confirmation, then removes the file, its passages and its record.
  - **Index pending documents** starts indexing by hand, for example after Ollama was down.
- **Tags** (administrators): the tag lists. Add categories and values, rename, retire or delete them. Ordinary users only see the values in the filters.
- **Users** (administrators): add users, change a role, disable or enable someone (which signs them out at once), reset a password. Adding or resetting shows a temporary password **once**: copy it and pass it on privately. It works for 3 days, and the person must choose their own password when they first sign in with it. Everyone can change their own password with **Change password** under their name.
- **Indexing:** the same indexing as step 6, with progress and results. In Chat, the example questions follow the chosen Version.
- Press **Ctrl+C** in this window to stop the web app.

**Optional: the built web app, served by the API.** This is how a server runs it, without Node.js or Vite. Build it once, then start the API with `FRONTEND_DIST` pointing at the build:

```powershell
cd frontend
npm run build
cd ..
$env:FRONTEND_DIST = "frontend\dist"
.venv\Scripts\python.exe -m uvicorn rag.api.app:app --host 127.0.0.1 --port 8000
```

- Open **http://127.0.0.1:8000**. The app and the API now share one address.
- Rebuild after changing the web app; a reload then shows the new build.
- `$env:FRONTEND_DIST` lasts only for this PowerShell window. Remove it with `Remove-Item Env:FRONTEND_DIST`, or put `FRONTEND_DIST=frontend/dist` in `.env` instead.
- If the folder has no `index.html`, the API refuses to start and says how to fix it.

## 10. Compare versions (optional)

Chat can answer "What changed between 16.2 and 24.4?" from a change list that Claude extracts once from the release notes of `content-management` (other products' notes are not used). Extracting costs money (about $23 for all 36 notes with `claude-opus-5-5`; the 24.4 notes cost $0.88), so a person starts it; answering a comparison afterwards also works with Ollama (the items are then listed, not summarised).

**Settings (`.env`), then restart the API:**

- `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY=<your key>` are needed to prepare. Install the Claude library once: `.\.venv\Scripts\python.exe -m pip install -e ".[ollama,pgvector,dev,api,anthropic]"`. With this setting, ordinary Chat answers come from Claude too.
- `EXTRACTION_MODEL` (default `claude-opus-5-5`) is the model that reads the notes; `claude-sonnet-5-5` costs about half.
- The web app's **Prepare** button is shown to administrators only.

**Content Server release notes** have their own document type, `cs-release-notes`. A new database gets it automatically. An existing database was seeded before it existed (seeding only fills empty tables), so add it once on the **Tags** screen: Document type → add value, code `cs-release-notes`, label `Content Server release notes` (signed in as an administrator). Upload Content Server notes with that type to the versions `16.0`, `16.2`, `20.2`, `21.1` and `21.2`; ordinary release notes keep `release-notes`.

**Preview, then extract** (Docker must be running; Ollama isn't needed):

```powershell
.\.venv\Scripts\python.exe scripts\extract_changes.py                    # lists the notes to extract and the estimated cost; nothing is sent
.\.venv\Scripts\python.exe scripts\extract_changes.py --only 24.4 --yes  # try one release first
.\.venv\Scripts\python.exe scripts\extract_changes.py --limit 3 --yes    # the next three, in version order
.\.venv\Scripts\python.exe scripts\extract_changes.py --yes              # everything still waiting
```

- `--only` matches part of a note's path, e.g. `24.4` or `content-management\24.4\release-notes\notes.pdf` (either slash); repeat it for several. `--limit N` takes the first N waiting notes in version order. Both apply to the preview and the run.
- With `--yes` it prints, per note, the changes and platform rows stored, the rows dropped by validation and the tokens and dollars used, then a total.
- A note that fails keeps its earlier rows, and the line says why (for example `Claude's answer was cut off, even for a single page`); the details are in the console output above it. If Claude or the database can't be reached, or the key is rejected, the run stops there and lists the remaining notes as not attempted, so nothing more is paid for.
- Only one preparation runs at a time. If the Prepare button (or another window) is already running one, the script stops with `A preparation is already running (another process).`
- Run it again any time: unchanged notes are skipped and changed ones are extracted again (until then their old rows still answer).

**Or in the web app:** when notes are waiting, the Documents screen shows a **Prepare for comparison** banner with the estimated cost. **Prepare** asks you to confirm the cost, then shows progress and the result: changes found, rows dropped, failures and the Claude tokens used.

**Ask in Chat**, for example "What changed between 16.2 and 24.4?" or "What was removed since 23.4?". The answer says which releases it compared ("Compared 16.2 → 24.4 (22 releases), 2 not covered") and cites the release notes. A comparison ignores the Version and Document type filters and uses the Product filter (default `content-management`).

## 11. If something isn't running

Both scripts check the services first and stop with one clear line instead of a long error (the API returns the same lines with status 503):

| Message starts with | Meaning | Fix |
|---|---|---|
| `Can't reach Ollama at http://127.0.0.1:11434` | Ollama isn't running | Start Ollama |
| `Ollama model '...' is not installed` | A model is missing | Run the `ollama pull ...` command it prints |
| `Can't connect to the database at 127.0.0.1:5433` | Docker or the database container isn't running | Start Docker Desktop, then `docker compose up -d` |
| `... password authentication failed ...` | Wrong user or password | Check `DATABASE_URL` in `.env` |
| `DATABASE_URL is not set` | No `.env` file | Do step 3 |
| `Documents folder not found` | Wrong or missing folder | Create `documents\` or fix `--documents-dir` |

Fix what it names and run the command again.

Always write `127.0.0.1`, not `localhost`, in `.env` URLs: on Windows `localhost` tries IPv6 first, which stalls the database connection and slows down Ollama calls.

## 12. Run the tests (optional)

```powershell
.\.venv\Scripts\python.exe -m pytest -p no:warnings
.\.venv\Scripts\python.exe -m pytest -m integration -p no:warnings
cd frontend; npm run typecheck; npm test; npm run build; cd ..
```

- The first runs the **unit tests**, including the API's. They use stand-ins, so Docker and Ollama aren't needed, and they take well under a minute. Integration tests are skipped in this run.
- The second runs only the **integration tests** against the real database and Ollama. Expect a few minutes, mostly waiting for answers. They use their own temporary tables (and, for the API and document library tests, their own temporary documents folders), so your indexed data and document library aren't touched. If Docker or Ollama isn't running, they fail rather than skip.
- `-p no:warnings` hides a harmless warning from a LangChain dependency on Python 3.14.
- To run one test: `.\.venv\Scripts\python.exe -m pytest tests\unit\test_chunking.py::<test_name>`.
- The last line checks the web app: type check, its tests (no services needed) and a production build.

## 13. When you're done

```powershell
docker compose down
```

- If the web app or the API is running, stop them first with **Ctrl+C** in their windows.
- This stops the database and frees memory. Your indexed data is kept.
- `docker compose down -v` would delete the data too, and you'd need to re-run step 6.
- You can quit Ollama from its tray icon.

## Day to day

Start Docker Desktop and Ollama, run `docker compose up -d`, then use `ingest.py` and `ask.py`, or start the API (and the web app), as needed. Run `docker compose down` when finished.
