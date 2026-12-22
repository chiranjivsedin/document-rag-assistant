# Loading the document library

How the OpenText documents get into the app, how to back them up, and how to move them to another machine. For
one-off documents, use **Upload** on the Documents screen instead: it files and indexes a single PDF for you.

## What the library holds

The app reads documents only from `DOCUMENTS_DIR` (`documents/` in the repository folder, git-ignored), laid out as
`<product>/<version>/<doc_type>/<file>.pdf`. The folder names are the tags: `content-management/24.4/admin-guide/`
gives every passage of those files Product `content-management`, Version `24.4` and Document type `admin-guide`.
The document types come from the Tags screen's master list. A new database starts with all of them; on a database made before December 2026, an administrator adds any missing type there (Add value, under Document type):

| Document type | What it holds |
| --- | --- |
| `release-notes` | Platform release notes, one per version |
| `cs-release-notes` | Content Server release notes (folders 16.0, 16.2, 20.2, 21.1, 21.2; each covers several versions) |
| `installation-guide`, `upgrade-guide` | Installation and upgrade guides |
| `admin-guide` | System Administration, module administration and Directory Services guides |
| `user-guide`, `config-guide` | User guides; configuration and customisation guides |
| `deployment-guide`, `security-guide` | Cloud deployment and security hardening guides |

The PDFs themselves are never in the database or in git: the database holds the text passages, their
embeddings, the tags, and the change lists prepared for version comparison.

## 1. Sort the downloads into that layout

The downloads come from the OpenText portal (a login is needed), saved one folder per version with guides named
`Content Server <version> - <title> Guide.pdf`, plus a `content-server-release-notes/` folder. Sort them into a
staging folder:

```bash
.venv/Scripts/python.exe scripts/sort_library.py <downloads> <staging>          # only lists what it would do
.venv/Scripts/python.exe scripts/sort_library.py <downloads> <staging> --copy   # copies, never overwriting
```

It classifies each PDF by its folder and file name (rules in `TITLE_RULES`), cleans file names the way uploads
are cleaned (no commas), writes `<staging>/manifest.csv`, and fails if a PDF fits no rule, so nothing is filed
under a wrong type. On the 275 PDFs of December 2026 it reproduces the hand-sorted library exactly.

## 2. Index them

1. Copy the contents of the staging folder into `documents/`. Copying alone starts nothing, but **any** indexing
   run afterwards (an Upload, the Index button, `scripts/ingest.py`) processes every new file in the folder.
2. Choose the embeddings in `.env` (the "Search" block) **before** indexing: each embedding model has its own
   table, so switching later means indexing everything again.
   - Voyage AI (`EMBEDDING_PROVIDER=voyage`, `VECTOR_TABLE=chunks_voyage`, `HYBRID_SEARCH=false`): the 275 PDFs
     (about 33,000 pages) took about 1 h 45 min and 15.7 million of the 200 million free `voyage-4` tokens.
   - Ollama (`nomic-embed-text`): free and local, but about 8 hours on the laptop for the same library, and
     weaker search (see `CLAUDE.md`).
3. Start indexing from the app (Index button, or `POST /documents/ingest`), so every file is also listed on the
   Documents screen with its status. `scripts/ingest.py` indexes the same way but does not update that list; the
   app's next indexing run adopts the files.

## 3. Prepare the release notes for version comparison (Claude, paid)

Never automatic. With `LLM_PROVIDER=anthropic` and a key, preview then run:

```bash
.venv/Scripts/python.exe scripts/extract_changes.py                       # files to prepare and estimated cost
.venv/Scripts/python.exe scripts/extract_changes.py --only "24.4/release-notes" --yes   # one file first
```

The 24.4 notes (63 pages) cost $0.88; all 36 notes about $23 (the calibrated estimate, which errs high: most of the older notes are short). Or, signed in as an administrator, press **Prepare** on the Documents screen.

### Without the API: a Claude subscription (development only)

The same extraction can be done in a Claude session instead of through the paid API, for example Claude Code on a
team plan (this is how the library's 36 notes were prepared on 2026-12-18). The app does everything except the
model's part: it writes the same 12-page tasks the API route would send, and reads the answers back through the
same checks and storage.

```bash
# 1. Export: one task per 12-page batch (one page of overlap), plus SYSTEM_PROMPT.md and schema.json.
.venv/Scripts/python.exe scripts/prepare_offline.py export ../offline-extraction --only "24.4/release-notes"
# 2. Answer: for each <folder>/pages-NNNN-NNNN.txt, write pages-NNNN-NNNN.json beside it: the JSON object that
#    schema.json describes, following SYSTEM_PROMPT.md, with the model EXTRACTION_MODEL names (claude-opus-5-5).
# 3. Import: checks every row exactly as the API route does and stores the file's rows in one transaction.
.venv/Scripts/python.exe scripts/prepare_offline.py import ../offline-extraction --only "24.4/release-notes"
```

- **Step 2 in Claude Code:** give one subagent one release-note folder, telling it to read `SYSTEM_PROMPT.md` and
  `schema.json`, then answer every `.txt` task in its folder as a `.json` file. Four at a time worked well; all 36
  notes took about 4.8M tokens of the plan's usage, and no row was dropped.
- **Missing or broken answers:** a file with a missing answer, or one that isn't the JSON object the schema
  describes (both lists present), is reported as failed and keeps its old rows; answer the batch again and re-run
  `import`. A release note replaced after its export is refused too (`file.json` records the file's hash): export
  it again. `import` prints each file's changes, platform rows and dropped
  rows (rows whose quote isn't on its page, and the other checks in step 3 of the API route).
- **No preview needed:** without `--only`, both steps take every note still to prepare (as `extract_changes.py`
  lists them). Rows are stamped as if the API had extracted them, so `extract_changes.py` then shows 0 files.
- **Keep the export folder outside the repository and off shared drives:** the tasks hold licensed release-note
  text. It is not needed after the import.
- **Subscription terms:** a personal or team Claude plan is for people working interactively. Use this route for
  development and preparation by the team, not as the production service; the deployed app's Chat still calls the
  API.

### Copying prepared notes to another database

Only three tables hold the prepared notes, so a server that already has the documents needs just these:

```bash
export MSYS_NO_PATHCONV=1
docker exec rag-postgres pg_dump -U rag -d rag -Fc -t release_changes -t platform_support -t prepared_files -f /tmp/comparison.dump
docker cp rag-postgres:/tmp/comparison.dump comparison.dump
# on the server, after a backup of the same three tables:
pg_restore --clean --if-exists --no-owner --single-transaction -d rag comparison.dump
```

`GET /comparison/status` on the server should then list nothing to prepare. No restart is needed.

## 4. Back up, and move to another machine

The documents folder and the database belong together: the database refers to each file by its path, and
indexing treats a missing file as deleted. Back up both after every big change (above all after preparing the
release notes, which are paid for):

```bash
# PDFs: zip the documents folder (or the staging folder) and keep it on a restricted drive.
# Database (Git Bash: MSYS_NO_PATHCONV=1 stops it rewriting /tmp):
export MSYS_NO_PATHCONV=1
docker exec rag-postgres pg_dump -U rag -d rag -Fc -Z 6 -f /tmp/rag.dump
docker cp rag-postgres:/tmp/rag.dump rag-db-backup.dump
docker exec rag-postgres rm /tmp/rag.dump
```

To restore on another machine (its PostgreSQL needs pgvector): copy the PDFs into its `DOCUMENTS_DIR` at the same
relative paths, then `createdb` an empty database and `pg_restore --no-owner -d <database> rag-db-backup.dump`. Set
its `.env` search block to the same embeddings and table. Nothing has to be indexed or prepared again. Test a
backup by restoring it into a scratch database and comparing row counts.

Both backups contain the documents' text: keep them where only the team can open them.

## 5. Check search quality

`scripts/score_retrieval.py` scores the passage search on a test set of questions, each naming the guide that
answers it and words from the answering passage (format in the script's docstring):

```bash
.venv/Scripts/python.exe scripts/score_retrieval.py <test-set.json>               # with the set's version filter
.venv/Scripts/python.exe scripts/score_retrieval.py <test-set.json> --no-version  # across all versions
.venv/Scripts/python.exe scripts/score_retrieval.py <test-set.json> --set DEDUPE_VERSIONS=false   # compare a setting
```

Test sets quote the documents, so keep them out of this repository. Results on the full library (December 2026,
28 questions on the 24.4 guides): with the 24.4 filter, the right passage is in the top 3 / 5 / 10 for
26 / 28 / 28 questions; across all versions 20 / 24 / 27.
