"""GET /architecture: how the application works, for the administrators' Architecture page.

Only administrators reach it (rag.api.auth.require_role: /architecture is not in USER_ROUTES), so the text is served
from here rather than built into the web app, whose files anyone can download. It is fixed text about the code: no
setting, address, key or document is read, and nothing here may name one of ours.

Say only what the code does. tests/unit/test_architecture_api.py checks that every file named exists and that every
connection leads somewhere; the words themselves have to be updated with the code.
"""

from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel

# built: works today. partial: works with a limit the note names. planned: decided on, no code yet.
# not_built: no code, and no decision to build it.
Status = Literal["built", "partial", "planned", "not_built"]


class Connection(BaseModel):
    to: str  # another component's id
    how: str


class Explained(BaseModel):
    """What the page tells about anything that can be selected."""
    id: str
    name: str
    tagline: str  # the few words in the diagram
    status: Status
    what: str
    why: str
    how: list[str]
    receives: str
    produces: str
    files: list[str]  # from the repository's root


class Component(Explained):
    connections: list[Connection]


class Step(Explained):
    example: str  # what this step does to the flow's one example


class Safeguard(BaseModel):
    problem: str
    handling: str


class Flow(BaseModel):
    """A section that explains a process step by step."""
    id: str
    name: str
    intro: str
    steps: list[Step]
    safeguards: list[Safeguard]


class Layer(BaseModel):
    """One row of the diagram, top to bottom."""
    name: str
    components: list[Component]


class Feature(BaseModel):
    name: str
    status: Status
    note: str


class Overview(BaseModel):
    summary: list[str]
    layers: list[Layer]
    outside: list[str]  # what is sent to services outside our server
    features: list[Feature]


class ArchitectureResponse(BaseModel):
    overview: Overview
    flows: list[Flow]


WEB_APP = Component(
    id="web-app", name="Web app", tagline="React, in the browser", status="built",
    what="The screens people use: Chat and Documents for everyone, and the Manage screens for administrators.",
    why="Anyone with a browser can use the assistant, with nothing to install.",
    how=[
        "It is a single page. The part of the address after # (such as #documents) chooses the screen.",
        "On load it asks the API who is signed in, and shows only the sign-in page until it knows.",
        "It hides what a user may not do, but only for convenience: the API makes the real decision.",
        "The current chat lives only in the open page. Reloading the page clears it.",
    ],
    receives="Clicks, questions and files from the user, and JSON answers from the API.",
    produces="Requests to the API, and answers shown with clickable citations.",
    connections=[Connection(to="api", how="Sends every request over HTTP, with the session cookie.")],
    files=["frontend/src/App.tsx", "frontend/src/api/client.ts", "frontend/src/features/chat/ChatPage.tsx"],
)

API = Component(
    id="api", name="API and sign-in", tagline="FastAPI, the only way in", status="built",
    what="Receives every request, checks who is asking and what they may do, and passes the work on.",
    why="One entry point means one place where access is decided.",
    how=[
        "A request without a valid session is refused, apart from signing in or out, the basic health check and the "
        "web app's own files.",
        "Ordinary users may call only a short list of addresses. Everything else, including anything added later, is "
        "for administrators.",
        "Before a question is answered it checks that the database and the models are set up, so an outage gives a "
        "clear message.",
        "It must run as a single process, because indexing jobs are tracked in its memory.",
    ],
    receives="HTTP requests from the web app.",
    produces="JSON answers and original files, or a refusal with a plain reason.",
    connections=[
        Connection(to="indexing", how="Passes on uploads, deletions and requests to index."),
        Connection(to="answering", how="Passes on ordinary questions."),
        Connection(to="comparison", how="Passes on questions about what changed between versions."),
        Connection(to="database", how="Looks up users and sessions."),
    ],
    files=["src/rag/api/app.py", "src/rag/api/auth.py", "src/rag/auth/sessions.py", "src/rag/health.py"],
)

INDEXING = Component(
    id="indexing", name="Documents and indexing", tagline="Makes files searchable", status="built",
    what="Stores uploaded documents, and turns their text into short passages that can be searched.",
    why="A question can't be compared with whole manuals. Short passages let the search find the exact part that "
        "answers it.",
    how=[
        "Accepts PDF, Markdown and text files, by upload or placed in the documents folder.",
        "Cuts the text into passages of about 1,000 characters by default, which overlap a little so a sentence at "
        "the edge isn't lost.",
        "Labels each passage with its product, version, document type and page.",
        "Skips files that haven't changed. A changed file's old passages are replaced only once the new ones are "
        "ready.",
    ],
    receives="Files, with their product, version and document type.",
    produces="Passages with their embeddings and labels, and a status for each document.",
    connections=[
        Connection(to="folder", how="Saves uploads there, and reads the files to index."),
        Connection(to="embeddings", how="Sends each passage's text and gets its numbers back."),
        Connection(to="database", how="Stores the passages and each document's status."),
    ],
    files=["src/rag/dms/library.py", "src/rag/ingestion/pipeline.py", "src/rag/ingestion/chunking.py",
           "src/rag/ingestion/passages.py"],
)

ANSWERING = Component(
    id="answering", name="Question answering", tagline="Finds passages, then answers", status="built",
    what="Finds the passages that best match a question and has a language model answer from them.",
    why="This is RAG (retrieval-augmented generation). The model answers from our documents instead of its general "
        "knowledge, so an answer can be checked against its source.",
    how=[
        "Works out the product and version from the filters, the question or the conversation, and searches only "
        "those documents.",
        "Can search in two ways, by meaning and by exact words, and merge the two lists.",
        "Gives the model the best passages, numbered: 8 with Claude or 3 with Ollama by default.",
        "Tells the model to use only those passages, cite them as [1], [2], and say \"I don't know\" when they don't "
        "hold the answer.",
    ],
    receives="A question, any filters, and up to 4 earlier turns of the chat.",
    produces="An answer with numbered citations and the passages behind them.",
    connections=[
        Connection(to="embeddings", how="Turns the question into numbers to search by meaning."),
        Connection(to="database", how="Searches the passages, limited to the product and version."),
        Connection(to="language-model", how="Sends the question and passages, and gets the answer."),
    ],
    files=["src/rag/service.py", "src/rag/retrieval/search.py", "src/rag/retrieval/scope.py",
           "src/rag/generation/prompts.py"],
)

COMPARISON = Component(
    id="comparison", name="Version comparison", tagline="What changed between versions", status="partial",
    what="Answers questions such as \"What changed between 23.4 and 24.4?\" from a prepared list of changes.",
    why="A few passages can't cover every change across several releases. A list prepared from the release notes can.",
    how=[
        "Claude reads each release note once and lists its changes. An administrator starts this, because it costs "
        "money.",
        "A change is kept only if its quote is really found on the page it names.",
        "A question then selects the changes between the two versions. Claude summarises them; with Ollama they are "
        "shown as a plain list.",
        "Limit: only Content Management release notes are prepared.",
    ],
    receives="A question naming two versions, or one asking what changed since a version.",
    produces="A summary or list of changes, citing the release notes, and which releases it covers.",
    connections=[
        Connection(to="folder", how="Reads the release notes while preparing them."),
        Connection(to="database", how="Stores the prepared changes, and selects from them."),
        Connection(to="language-model", how="Lists the changes once, then summarises them for each question."),
    ],
    files=["src/rag/comparison/extract.py", "src/rag/comparison/merge.py", "src/rag/comparison/answer.py"],
)

FOLDER = Component(
    id="folder", name="Documents folder", tagline="The original files", status="built",
    what="Holds the original files, arranged by product, version and document type.",
    why="The originals stay the source of truth. If the search index were lost, it could be built again from them.",
    how=[
        "A file's place gives its labels: product / version / document type / file name.",
        "An upload never overwrites a file that is already there.",
        "Links to files elsewhere are ignored, so nothing outside the folder can be read through it.",
    ],
    receives="Uploaded files, or files copied in by hand.",
    produces="Files to index, and the originals people open or download.",
    connections=[],
    files=["src/rag/dms/storage.py", "src/rag/ingestion/loaders.py"],
)

DATABASE = Component(
    id="database", name="PostgreSQL", tagline="With pgvector for search", status="built",
    what="Stores the passages, document records, tags, prepared changes, users and sessions.",
    why="With the pgvector extension, one database holds both ordinary records and embeddings. The search by meaning "
        "and the product and version filters then run in one query.",
    how=[
        "Each passage is a row with its text, its embedding and its labels, such as product and version.",
        "pgvector measures how close the question's embedding is to each passage's.",
        "PostgreSQL's own text search finds exact words, such as an issue number.",
        "Every search compares the question with all passages that pass the filters. There is no vector index yet.",
    ],
    receives="Rows to store, and searches.",
    produces="The closest passages, and the records behind each screen.",
    connections=[],
    files=["src/rag/providers.py", "src/rag/database.py", "src/rag/retrieval/keyword.py", "docker-compose.yml"],
)

EMBEDDINGS = Component(
    id="embeddings", name="Embedding model", tagline="Turns text into numbers", status="built",
    what="Turns a piece of text into a list of numbers, an embedding, that represents its meaning.",
    why="Texts with similar meaning get similar numbers. \"How do I remove a user?\" can then find a passage about "
        "deleting accounts.",
    how=[
        "A setting chooses one of three: FastEmbed inside the app, Ollama on the same machine, or Voyage AI's online "
        "service.",
        "Passages and questions must use the same model, or their numbers can't be compared.",
        "Changing the model therefore means indexing every document again.",
    ],
    receives="Text: a passage while indexing, or a question.",
    produces="A fixed-length list of numbers, for example 384 with the bge-small model.",
    connections=[],
    files=["src/rag/providers.py", "src/rag/local_embeddings.py", "src/rag/voyage.py"],
)

LANGUAGE_MODEL = Component(
    id="language-model", name="Language model", tagline="Writes the answer", status="built",
    what="Reads the question and the passages it is given, and writes the answer.",
    why="It can combine facts from several passages into one clear reply in plain language.",
    how=[
        "A setting chooses Claude, through Anthropic's online service, or a model run by Ollama on our own machine.",
        "It doesn't search or see the database. It sees only what the app sends it.",
        "It also rewrites follow-up questions, such as \"And in 23.4?\", into complete ones. With Claude, a smaller "
        "model does this.",
        "If the model can't be reached, the user sees an error rather than a guess.",
    ],
    receives="Instructions, numbered passages and the question.",
    produces="The answer's text, with citation numbers.",
    connections=[],
    files=["src/rag/claude.py", "src/rag/providers.py", "src/rag/generation/rewrite.py"],
)

OVERVIEW = Overview(
    summary=[
        "Docs Assistant answers questions about OpenText products from our own library of product documents, and shows "
        "which page each answer came from.",
        "It works in two stages. First, each document is cut into short passages and stored so it can be searched. "
        "Then, for each question, the app finds the best matching passages and a language model writes an answer from "
        "them.",
    ],
    layers=[
        Layer(name="In the browser", components=[WEB_APP]),
        Layer(name="Entry point", components=[API]),
        Layer(name="What the server does", components=[INDEXING, ANSWERING, COMPARISON]),
        Layer(name="Storage and AI models", components=[FOLDER, EMBEDDINGS, DATABASE, LANGUAGE_MODEL]),
    ],
    outside=[
        "Answering with Claude sends the question, recent turns of the chat and the chosen passages to Anthropic. "
        "Preparing release notes sends their text.",
        "Searching with Voyage AI sends the text of the documents and questions to Voyage AI.",
        "With Ollama for answers, and FastEmbed or Ollama for search, the text stays on our own machines.",
    ],
    features=[
        Feature(name="Answers with citations", status="built", note="Every source can be opened to check it."),
        Feature(name="Document library", status="built", note="Upload, index, tag, open, download and delete."),
        Feature(name="Follow-up questions", status="built", note="Uses the last 4 answered turns of the open chat."),
        Feature(name="Sign-in and roles", status="built", note="Users ask and read. Administrators also manage."),
        Feature(name="Version comparison", status="partial", note="Content Management release notes only."),
        Feature(name="Deployment", status="partial",
                note="The API can serve the web app on a server, but there is no automated deployment yet."),
        Feature(name="Saved chats", status="planned", note="A chat is lost when the page is reloaded."),
        Feature(name="Sign-in lockout", status="planned", note="Repeated wrong passwords don't block an account yet."),
        Feature(name="Audit log", status="planned", note="There is no record of who changed what."),
        Feature(name="Scanned PDFs", status="not_built", note="Only PDFs with selectable text can be indexed."),
        Feature(name="Vector index", status="not_built", note="Search may slow down as the library grows."),
    ],
)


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

ANSWERING_FLOW = Flow(
    id="answering", name="Answering",
    intro="What happens between a question and its answer. The examples follow one question: "
          "\"How do I upgrade Content Management to 24.4?\"",
    steps=[
        Step(
            id="ask", name="The question arrives", tagline="With filters and recent turns", status="built",
            what="The web app sends the question, the chosen filters and the last few turns of the chat.",
            why="Recent turns let the app understand a follow-up such as \"And in 23.4?\".",
            how=[
                "Up to 4 earlier turns are sent. They help to understand the question, and are never used as facts.",
                "The API checks the session, then checks that the database and models are set up.",
            ],
            receives="What the user typed and chose.",
            produces="A checked request, or a clear message about what is unavailable.",
            example="The question is sent with no filters and no earlier turns.",
            files=["frontend/src/features/chat/ChatPage.tsx", "src/rag/api/app.py", "src/rag/health.py"],
        ),
        Step(
            id="rewrite", name="Complete a follow-up", tagline="Only when there are earlier turns", status="built",
            what="Rewrites a follow-up into a question that makes sense on its own.",
            why="The search sees only the question's words. \"And in 23.4?\" alone would find nothing useful.",
            how=[
                "A language model does the rewriting. With Claude it is a smaller, cheaper model.",
                "Code then checks the result. If it adds a version or product nobody mentioned, the question is used "
                "as typed.",
                "The user sees the new question above the answer, as \"Searched for\".",
            ],
            receives="The question and the earlier turns.",
            produces="A complete question.",
            example="There are no earlier turns, so this step is skipped.",
            files=["src/rag/generation/rewrite.py", "src/rag/generation/conversation.py"],
        ),
        Step(
            id="route", name="Comparison or not?", tagline="Chooses one of two routes", status="built",
            what="Decides whether the question asks what changed between versions.",
            why="A comparison needs the full list of changes. A few passages would miss most of them.",
            how=[
                "Fixed rules decide this, not a language model, so the same question always takes the same route.",
                "\"What changed between 23.4 and 24.4?\" goes to version comparison.",
                "A question about how to upgrade stays here, because the guides hold those steps.",
            ],
            receives="The complete question.",
            produces="The route: version comparison, or the steps below.",
            example="It asks how to upgrade, so it continues here.",
            files=["src/rag/comparison/question.py", "src/rag/comparison/followup.py"],
        ),
        Step(
            id="scope", name="Find product and version", tagline="Metadata filtering", status="built",
            what="Works out which product and version the question is about, and limits the search to them.",
            why="Guides for different versions use nearly the same words. Without a limit, an answer about 24.4 could "
                "come from 16.2.",
            how=[
                "The product comes from the filter, then the question, then the conversation.",
                "The version comes from the filter, then the question. For an upgrade it is the version you upgrade "
                "to.",
                "If the answer depends on the product and none is named, the app asks which one.",
                "It never falls back to another product or version when it finds nothing.",
                "Limit: a version that isn't in the managed list isn't recognised, so it doesn't limit the search.",
            ],
            receives="The question, the filters and the managed lists.",
            produces="The product and version to search, or a question back to the user.",
            example="Product: Content Management. Version: 24.4. Both come from the question.",
            files=["src/rag/retrieval/scope.py", "src/rag/retrieval/version.py"],
        ),
        Step(
            id="search", name="Search two ways", tagline="By meaning and by words", status="built",
            what="Looks for matching passages by meaning (vector search) and by exact words (keyword search).",
            why="Meaning finds a passage worded differently. Exact words find names and numbers, such as an issue "
                "number. Each finds things the other misses.",
            how=[
                "The question becomes an embedding, made by the same model as the passages.",
                "PostgreSQL returns the passages whose embeddings are closest to it.",
                "The keyword search gives rare words more weight. A word found in nearly every passage counts for "
                "little.",
                "Each search returns four times as many passages as are needed, to leave room to choose.",
                "The keyword search is on by default, and a setting can turn it off.",
            ],
            receives="The question, the product and the version.",
            produces="Two ranked lists of passages.",
            example="With Claude, each search returns up to 32 passages, all from Content Management 24.4.",
            files=["src/rag/retrieval/search.py", "src/rag/retrieval/keyword.py"],
        ),
        Step(
            id="select", name="Choose the best passages", tagline="One list from two", status="built",
            what="Merges the two lists and keeps the best passages.",
            why="The model can read only so much, and weak passages distract it. Too few may miss the answer.",
            how=[
                "A passage scores by its position in each list, so one that ranks high in both comes first. This is "
                "called reciprocal rank fusion.",
                "With no version chosen, text repeated across versions is kept once, from the newest version.",
                "By default, 8 passages are kept with Claude and 3 with Ollama, which reads more slowly.",
            ],
            receives="Two ranked lists.",
            produces="The passages the model will read.",
            example="The best 8 passages are kept.",
            files=["src/rag/retrieval/search.py", "src/rag/config.py"],
        ),
        Step(
            id="prompt", name="Build the prompt", tagline="Rules, passages, question", status="built",
            what="Puts the instructions, the numbered passages and the question into one text for the model.",
            why="The model knows nothing about our library. Everything it may use has to be in this text, which must "
                "fit in its context window.",
            how=[
                "Each passage gets a number, with its file, version and page.",
                "The rules say: use only these passages, cite them by number, say which version a fact belongs to, and "
                "reply \"I don't know\" if the answer isn't there.",
            ],
            receives="The chosen passages and the question.",
            produces="The prompt.",
            example="Passages [1] to [8], followed by the question.",
            files=["src/rag/generation/prompts.py"],
        ),
        Step(
            id="write", name="Write the answer", tagline="Claude or Ollama", status="built",
            what="The language model reads the prompt and writes the answer.",
            why="It turns several technical passages into one direct reply.",
            how=[
                "If no passage was found, the model isn't called. The reply is \"I don't know\".",
                "The answer arrives all at once, not word by word.",
                "If Claude is too slow or can't be reached, the user sees an error and can ask again.",
            ],
            receives="The prompt.",
            produces="The answer's text, with citations such as [2].",
            example="A sentence about an upgrade step ends with the number of the passage it came from.",
            files=["src/rag/generation/llm.py", "src/rag/claude.py"],
        ),
        Step(
            id="check", name="Check the reply", tagline="Tidies the citations", status="built",
            what="Cleans up the citations and recognises a reply that isn't really an answer.",
            why="Models make small mistakes. A citation to a passage that doesn't exist would mislead the reader.",
            how=[
                "Citations to passages that don't exist are removed.",
                "A reply with no real content becomes \"I don't know\", and no sources are listed.",
                "Limit: the app can't tell whether a cited passage truly supports the sentence. That is why each "
                "source can be opened.",
            ],
            receives="The model's reply.",
            produces="The final answer and its sources.",
            example="With 8 passages given, a citation such as [9] would be removed.",
            files=["src/rag/generation/citations.py", "src/rag/service.py"],
        ),
        Step(
            id="show", name="Show it with its sources", tagline="Click a number to check", status="built",
            what="Shows the answer, what was searched, and the passages behind it.",
            why="People can judge an answer for themselves instead of trusting it blindly.",
            how=[
                "Clicking a citation opens the passage, with its document and page.",
                "A line says which product and version were searched.",
                "If a log file is set up, the question, the answer and the passages are recorded, so a wrong answer "
                "can be looked into.",
            ],
            receives="The answer, the sources and what was searched.",
            produces="The reply on the Chat screen.",
            example="The reply says that only Content Management documents, and only version 24.4, were searched.",
            files=["frontend/src/features/chat/ChatTurn.tsx", "frontend/src/features/chat/SourceList.tsx",
                   "src/rag/question_log.py"],
        ),
    ],
    safeguards=[
        Safeguard(problem="The documents don't hold the answer",
                  handling="The model is told to say \"I don't know\" instead of guessing."),
        Safeguard(problem="The question names no product, but the answer depends on it",
                  handling="The app asks which product is meant, and the user can reply with just its name."),
        Safeguard(problem="The question names a product we have no documents for",
                  handling="The app says so, and doesn't answer from another product's documents."),
        Safeguard(problem="A follow-up is rewritten wrongly",
                  handling="Checks compare it with what was asked. If they fail, the typed question is used."),
        Safeguard(problem="The database or the model is unavailable",
                  handling="The question isn't answered, and a notice says that answers are unavailable."),
    ],
)

FLOWS = [INGESTION, ANSWERING_FLOW]


def architecture_routes() -> APIRouter:
    router = APIRouter(tags=["architecture"])

    @router.get("/architecture", response_model=ArchitectureResponse)
    def architecture(response: Response) -> ArchitectureResponse:
        """How the application works: its components, how they connect, and what is built (administrators)."""
        response.headers["Cache-Control"] = "no-store"  # nothing left in the browser for the next person
        return ArchitectureResponse(overview=OVERVIEW, flows=FLOWS)

    return router
