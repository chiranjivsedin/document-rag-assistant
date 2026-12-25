"""Version comparison: from release notes to an answer about what changed."""

from rag.api.architecture.models import Flow, Safeguard, Step

COMPARISON = Flow(
    id="comparison", name="Version comparison",
    intro="How the app answers what changed between two versions. Steps 1 to 4 prepare the release notes, once. "
          "Steps 5 to 8 run for each question. The examples follow \"What changed between 23.4 and 24.4?\"",
    steps=[
        Step(
            id="choose-notes", name="Choose the release notes", tagline="An administrator starts it",
            status="partial",
            what="Finds the release notes that haven't been prepared yet, and shows what preparing them would cost.",
            why="Claude reads every page, which costs money. So it never starts by itself, not even after an upload.",
            how=[
                "The Documents screen shows how many notes are waiting, with an estimated cost to confirm.",
                "A note that was already prepared and hasn't changed is skipped.",
                "A script can do the same from the command line.",
                "Limit: only Content Management release notes can be prepared.",
            ],
            receives="The release notes in the documents folder.",
            produces="The list of notes to read, once an administrator confirms.",
            example="The release notes after 23.4, up to 24.4, need to be prepared once.",
            files=["src/rag/api/comparison.py", "src/rag/comparison/extract.py", "scripts/extract_changes.py"],
        ),
        Step(
            id="read-notes", name="Claude lists the changes", tagline="A few pages at a time", status="built",
            what="Claude reads each release note and lists every change it finds.",
            why="Release notes are written as text and tables. A model can turn both into one list with the same "
                "fields.",
            how=[
                "It reads 12 pages at a time. One page is repeated between parts, so a change at the edge isn't "
                "missed.",
                "Each change gets a kind: new, changed, deprecated (still there, but to be removed later) or "
                "discontinued.",
                "It must also copy a short quote from the page, and give the page number.",
                "Supported platforms, such as databases and browsers, are listed too.",
            ],
            receives="The text of each page.",
            produces="Changes and supported platforms, each with its page.",
            example="A new feature in the 24.4 notes becomes one entry, with its page and a quote.",
            files=["src/rag/comparison/extract.py", "src/rag/claude.py"],
        ),
        Step(
            id="check-changes", name="Check every change", tagline="The quote must be on the page", status="built",
            what="Compares each change with the original page, and drops those that don't fit.",
            why="A model can invent or misplace a detail. The app doesn't take its word for it.",
            how=[
                "The page must exist, and the quote must really be on it.",
                "A quote shorter than 20 characters is refused, because it proves too little.",
                "Dropped entries are counted in the report.",
                "Limit: this proves the quote is real, not that the summary describes it perfectly.",
            ],
            receives="Claude's list and the original text.",
            produces="Only the entries that passed.",
            example="An entry that quotes a sentence missing from its page is dropped.",
            files=["src/rag/comparison/extract.py"],
        ),
        Step(
            id="store-changes", name="Store the list", tagline="Ready for any question", status="built",
            what="Saves the changes in the database.",
            why="The notes are read once. After that, any two versions can be compared without reading them again.",
            how=[
                "A note's old entries are replaced in one transaction, so there is never half a list.",
                "The file's fingerprint is saved with it, so a changed note is offered for preparing again.",
            ],
            receives="The checked entries.",
            produces="Rows in release_changes and platform_support.",
            example="Each release after 23.4, up to 24.4, now has its own rows.",
            files=["src/rag/comparison/store.py"],
        ),
        Step(
            id="recognise", name="Recognise the question", tagline="Fixed rules, no model", status="built",
            what="Finds the two versions in the question.",
            why="Rules give the same result every time, and cost nothing.",
            how=[
                "It knows shapes such as \"between X and Y\", \"X vs Y\" and \"new since X\".",
                "With \"since\", the second version is the newest one in the managed Version list.",
                "Both versions must be in that list. Otherwise it is answered as an ordinary question.",
                "The Version and Document type filters are not used for a comparison.",
            ],
            receives="The question.",
            produces="The older version, the newer version, and whether only new or removed items are wanted.",
            example="Older version 23.4, newer version 24.4, all kinds of change.",
            files=["src/rag/comparison/question.py"],
        ),
        Step(
            id="choose-product", name="Choose the product", tagline="Asks when it isn't clear", status="built",
            what="Works out which product the question is about.",
            why="An answer about the wrong product would look convincing and be wrong.",
            how=[
                "The product comes from the Product filter, then the question. In a follow-up it can come from the "
                "conversation.",
                "If the question names none and the managed list has only one active product, that one is used.",
                "If two are named, or it isn't clear, the app asks which one.",
                "The answer always starts with the product's name.",
            ],
            receives="The question, the filter and the conversation.",
            produces="One product, or a question back to the user.",
            example="No product is named. With several products in the list, the app asks. The user replies "
                    "\"Content Management\".",
            files=["src/rag/comparison/product.py", "src/rag/comparison/followup.py"],
        ),
        Step(
            id="select-changes", name="Select the changes", tagline="After the old, up to the new", status="built",
            what="Picks the changes between the two versions, and merges repeats.",
            why="The same removal is often announced in several releases. The reader wants to see it once.",
            how=[
                "It takes everything after the older version, up to and including the newer one.",
                "For a repeated notice, the planned removal date comes from the latest release, because these dates "
                "move. Earlier dates are mentioned too.",
                "The platforms supported in the two versions are compared directly.",
            ],
            receives="The stored rows and the two versions.",
            produces="A numbered list of removed, deprecated, new and changed items.",
            example="Changes in 24.4 are included. Those already in 23.4 are not.",
            files=["src/rag/comparison/merge.py", "src/rag/comparison/model.py"],
        ),
        Step(
            id="write-comparison", name="Write the answer", tagline="A summary, or a plain list", status="built",
            what="Turns the selected changes into an answer, with a citation for each point.",
            why="Hundreds of changes are too many to read. A summary shows what matters, and the citations lead to "
                "the rest.",
            how=[
                "Claude summarises the list. With Ollama, the app shows the plain list instead.",
                "Above 500 items, new and changed ones outside the question's topic are sent by name only, to keep "
                "the cost down.",
                "The answer starts by saying how many releases it covers, and which are missing.",
            ],
            receives="The numbered list.",
            produces="The answer, with its sources in the release notes.",
            example="The reply covers the releases after 23.4 up to 24.4, grouped under headings.",
            files=["src/rag/comparison/answer.py", "src/rag/service.py"],
        ),
    ],
    safeguards=[
        Safeguard(problem="Some releases in the range aren't prepared",
                  handling="The answer names them, so nobody takes it as complete."),
        Safeguard(problem="None of them are prepared",
                  handling="A fixed message says so. No model is called."),
        Safeguard(problem="Reading a release note fails halfway",
                  handling="Its earlier entries are kept, and the report gives the reason."),
        Safeguard(problem="Two people start preparing at once",
                  handling="A lock in the database lets only one run, so nothing is paid for twice."),
        Safeguard(problem="Claude's summary is cut off because it is too long",
                  handling="The plain list is shown instead of half an answer."),
    ],
)
