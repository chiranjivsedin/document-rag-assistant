"""Answering: from a question to a cited answer."""

from rag.api.architecture.models import Flow, Safeguard, Step

ANSWERING = Flow(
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
                "With Claude, it first checks the person's limits: 50 questions a day, 5 a minute, one at a time.",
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
                "Code then checks the result. It must be a question, keep the user's key words, and add no version or "
                "product nobody mentioned.",
                "If a check fails, the question is used as typed. A short one gets the earlier question added.",
                "The user sees the new question above the answer, as \"Searched for\", unless it is long.",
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
