"""Overview: the main components and how they work together."""

from rag.api.architecture.models import Component, Connection, Feature, Layer, Overview

WEB_APP = Component(
    id="web-app", name="Web app", tagline="React, in the browser", status="built",
    what="The screens people use: Chat and Documents for everyone, and the Manage screens for administrators.",
    why="Anyone with a browser can use the assistant, with nothing to install.",
    how=[
        "It is a single page. The part of the address after # (such as #documents) chooses the screen.",
        "On load it asks the API who is signed in, and shows only the sign-in page until it knows.",
        "It hides what a user may not do, but only for convenience: the API makes the real decision.",
        "The current chat is kept only in the open browser tab. Closing the tab, New chat or signing out clears it.",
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
    what="Stores the passages, document records, tags, prepared changes, users, sessions and daily question counts.",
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
        Feature(name="Saved chats", status="planned", note="The open chat survives a reload, but there is no list of earlier chats."),
        Feature(name="Sign-in lockout", status="built",
                note="Repeated wrong passwords block further tries for up to 15 minutes."),
        Feature(name="Audit log", status="planned", note="There is no record of who changed what."),
        Feature(name="Chat limits", status="built",
                note="With Claude, each user can ask 50 questions a day and 5 a minute, one at a time. "
                     "Administrators have no daily limit."),
        Feature(name="Scanned PDFs", status="not_built", note="Only PDFs with selectable text can be indexed."),
        Feature(name="Vector index", status="not_built", note="Search may slow down as the library grows."),
    ],
)
