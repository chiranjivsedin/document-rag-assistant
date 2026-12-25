"""Ingestion: how a document becomes searchable."""

from rag.api.architecture.models import Flow, Folder, FolderGuide, Safeguard, Step

INGESTION = Flow(
    id="ingestion", name="Ingestion",
    intro="How a document becomes searchable. It runs in the background after an upload, or when an administrator "
          "starts it on the Indexing screen. The examples follow one file, notes.pdf.",
    steps=[
        Step(
            id="arrive", name="A document arrives", tagline="Uploaded, or copied into the folder", status="built",
            what="An administrator uploads a file on the Documents screen, or someone copies files into the documents "
                 "folder on the server.",
            why="Upload suits a few files. Copying suits a large library that is already sorted into folders.",
            how=[
                "An upload needs a product, a version and a document type from the managed lists, so labels are "
                "spelled the same way everywhere.",
                "If the file's name or first pages point to a different product, version or type, the administrator is "
                "warned and decides.",
                "PDF, Markdown and text files are accepted, up to 50 MB each by default.",
            ],
            receives="A file and its labels.",
            produces="A file that is accepted, or a reason why not.",
            example="notes.pdf is uploaded as Content Management, version 24.4, release notes.",
            files=["frontend/src/features/library/UploadCard.tsx", "src/rag/api/documents.py",
                   "src/rag/dms/classification.py"],
        ),
        Step(
            id="save", name="Save the original", tagline="A file, and a record of it", status="built",
            what="Saves the file in the documents folder and adds a record for it in the database.",
            why="People can open the original to check an answer, and everything else can be built again from it.",
            how=[
                "The folders come from the labels: product / version / document type / file name.",
                "The file is written under a temporary name first, so a broken upload never looks like a finished one.",
                "A file already at that place is never overwritten.",
                "The record starts as Pending, and indexing starts by itself if nothing else is being indexed.",
            ],
            receives="The accepted file.",
            produces="The stored original, and a record in the documents table.",
            example="Saved as content-management/24.4/release-notes/notes.pdf, with the status Pending.",
            files=["src/rag/dms/storage.py", "src/rag/dms/library.py", "src/rag/dms/repository.py"],
        ),
        Step(
            id="scan", name="Find what changed", tagline="Skips files already done", status="built",
            what="Lists every file in the documents folder and decides which ones need work.",
            why="Indexing takes time. Skipping unchanged files makes it cheap to run again at any moment.",
            how=[
                "Each file's content gives a fingerprint (a SHA-256 hash). The same fingerprint means the same file.",
                "The embedding model and the way text is cut are part of the check, so changing either indexes every "
                "file again.",
                "Labels are read from the folder names, so copied files are labelled too.",
            ],
            receives="The documents folder, and the fingerprints stored last time.",
            produces="The files that are new or changed.",
            example="notes.pdf has no stored fingerprint, so it is new.",
            files=["src/rag/ingestion/loaders.py", "src/rag/ingestion/pipeline.py"],
        ),
        Step(
            id="extract", name="Read the text", tagline="Page by page", status="built",
            what="Takes the text out of the file and remembers which page it came from.",
            why="The search works on text, and the page number lets an answer point to the exact place.",
            how=[
                "PDFs are read with the pypdf library, one page at a time.",
                "Headers and footers repeated across pages are removed, because they would add noise to every passage.",
                "Limit: a scanned page is only a picture. It has no text to read, so it is skipped.",
            ],
            receives="A new or changed file.",
            produces="The text of each page, with its page number.",
            example="A line such as \"Release Notes 3\" at the foot of every page is dropped.",
            files=["src/rag/ingestion/loaders.py"],
        ),
        Step(
            id="chunk", name="Cut into passages", tagline="Chunking", status="built",
            what="Cuts the text into short passages. This is called chunking, and each passage is a chunk.",
            why="A passage about one thing is easier to match with a question than a whole manual, and the language "
                "model can only be given a limited amount of text.",
            how=[
                "A passage has up to about 1,000 characters, and shares up to 150 with the next one, so a sentence at "
                "the cut isn't lost.",
                "A passage can run across a page break. It keeps the number of the page it starts on.",
                "Its section headings are put in front, so a passage from the middle of a section still says what it "
                "is about.",
                "A setting can also put the document's name, product and version in front.",
                "Table-of-contents pages are left out. They name every topic but answer nothing.",
            ],
            receives="The text of each page.",
            produces="A list of passages, each with its labels and page.",
            example="A passage may start with \"Section: 2 New features > 2.1 Search\".",
            files=["src/rag/ingestion/chunking.py"],
        ),
        Step(
            id="embed", name="Create embeddings", tagline="Meaning as numbers", status="built",
            what="Sends each passage to the embedding model, which returns a list of numbers for its meaning.",
            why="Numbers can be compared quickly. Two texts about the same thing get close numbers, even when they use "
                "different words.",
            how=[
                "The whole file is processed before anything is stored.",
                "If one file fails, the app tests the model with a simple sentence. If that works, only this file is "
                "marked as failed. If not, the model is down and the run stops.",
            ],
            receives="Passages.",
            produces="One embedding for each passage.",
            example="With the bge-small model, each passage of notes.pdf becomes 384 numbers.",
            files=["src/rag/ingestion/pipeline.py", "src/rag/local_embeddings.py", "src/rag/providers.py"],
        ),
        Step(
            id="store", name="Store the passages", tagline="All of a document, or nothing", status="built",
            what="Writes the document's passages to the database: text, embedding and labels together.",
            why="Keeping the labels on every passage lets a search look only at the right product and version.",
            how=[
                "Old passages are removed and new ones added in one transaction, so a search never finds half a "
                "document.",
                "The labels are ordinary columns: product, version, document type, file and page.",
                "PostgreSQL also prepares each passage's words for searching by exact word.",
            ],
            receives="Passages with their embeddings.",
            produces="Rows in the passages table (named chunks by default).",
            example="Every row from notes.pdf has the product content-management and the version 24.4.",
            files=["src/rag/ingestion/passages.py", "src/rag/retrieval/keyword.py"],
        ),
        Step(
            id="finish", name="Report the result", tagline="Indexed, or failed with a reason", status="built",
            what="Updates each document's status and tidies up after files that are gone.",
            why="Administrators can see what is searchable and what needs attention.",
            how=[
                "A document becomes Indexed, with its number of passages, or Failed, with a reason in plain words.",
                "Failed documents are tried again on the next run.",
                "Files copied into the folder by hand now appear in the document list too.",
                "Documents uploaded during the run start another run.",
            ],
            receives="The run's results.",
            produces="Statuses on the Documents screen, and a report on the Indexing screen.",
            example="notes.pdf changes to Indexed and can be found in Chat.",
            files=["src/rag/dms/tracking.py", "src/rag/api/jobs.py"],
        ),
    ],
    folders=FolderGuide(
        title="How documents are organised",
        intro="The folders are not only for tidiness. The app reads a document's product, version and document type "
              "from them, and uses these labels to search only the right documents.",
        tree=[
            Folder(depth=0, name="documents/"),
            Folder(depth=1, name="content-management/", note="Product"),
            Folder(depth=2, name="24.4/", note="Version"),
            Folder(depth=3, name="release-notes/", note="Document type"),
            Folder(depth=4, name="notes.pdf"),
            Folder(depth=3, name="admin-guide/", note="Document type"),
            Folder(depth=4, name="guide.pdf"),
        ],
        lines=[
            "Uploading: you choose the labels, and the app puts the file in the matching folder.",
            "Copying files in by hand: you choose the folder, and the app reads the labels from it. In a wrong folder "
            "a file gets wrong labels, and its text can appear in answers about another version.",
            "A file placed higher up is still indexed, but some labels are missing. A search limited to a product or "
            "version it doesn't have won't find it.",
            "Extra tags that administrators add are kept in the database, not in folders. A document can have several, "
            "and changing them never moves the file.",
        ],
    ),
    safeguards=[
        Safeguard(problem="A file is damaged or protected by a password",
                  handling="Only that file fails. The others are still indexed."),
        Safeguard(problem="A changed file can't be processed",
                  handling="Its earlier passages stay searchable."),
        Safeguard(problem="The database or the embedding model stops",
                  handling="The run stops. Documents already stored stay complete, and the rest are tried next time."),
        Safeguard(problem="Two people start indexing at once",
                  handling="A lock in the database lets only one run work at a time."),
        Safeguard(problem="The documents folder is missing or can't be read",
                  handling="Nothing is removed from the search. A missing folder is more likely a fault than a wish to "
                           "delete everything."),
        Safeguard(problem="The server restarts during a run",
                  handling="Unfinished documents go back to Pending when the next run starts."),
    ],
)
