"""Database: the tables, how they are linked, and how labels reach a search."""

from rag.api.architecture.models import Database, Notes, Table, TableColumn, TableGroup, TableLink


def _columns(**notes: str) -> list[TableColumn]:
    return [TableColumn(name=name, note=note) for name, note in notes.items()]


DATABASE = Database(
    intro="Everything the app needs to remember is in one PostgreSQL database, in eleven tables. The app creates them "
          "itself when it first needs them. Some links are foreign keys, which PostgreSQL enforces. Others only "
          "share a value, which the app keeps in step.",
    groups=[
        TableGroup(name="Documents and search", tables=[
            Table(
                name="tag_categories", tagline="Kinds of label",
                what="The kinds of label a document can have, such as Product, Version and Document type.",
                why="Administrators can add their own kinds of label without a change to the code.",
                columns=_columns(key="The short name used by the app, such as product.",
                                 label="The name people see.",
                                 builtin="True for Product, Version and Document type.",
                                 multiple="Whether a document may have several."),
                links=[],
                written_by="The Tags screen.", read_by="Upload, Documents, the Chat filters and every question.",
                files=["src/rag/dms/tags.py"],
            ),
            Table(
                name="tag_values", tagline="The allowed labels",
                what="The labels to choose from, for example the version 24.4.",
                why="A managed list avoids two spellings of the same thing. It is also how the app recognises a "
                    "product or version named in a question.",
                columns=_columns(category_id="The kind of label it belongs to.",
                                 code="The fixed form stored with documents. It never changes.",
                                 label="The name people see. It can be changed.",
                                 active="False when retired: no longer offered for new uploads, but still "
                                        "searchable."),
                links=[TableLink(to="tag_categories", kind="foreign_key", how="Each label belongs to one kind.")],
                written_by="The Tags screen.", read_by="Upload, Documents, the Chat filters and every question.",
                files=["src/rag/dms/tags.py"],
            ),
            Table(
                name="document_tags", tagline="Extra labels per document",
                what="Which of the administrators' own labels each document has.",
                why="One document can have many labels, and one label many documents. That needs a table in between.",
                columns=_columns(document_id="The document.", value_id="The label."),
                links=[
                    TableLink(to="tag_values", kind="foreign_key",
                              how="A label that a document uses can't be deleted, only retired."),
                    TableLink(to="documents", kind="foreign_key",
                              how="Deleting a document also removes these rows."),
                ],
                written_by="Uploading, or editing a document's tags.",
                read_by="Documents, and Chat when a tag filter is set.",
                files=["src/rag/dms/tags.py"],
            ),
            Table(
                name="documents", tagline="One row per file",
                what="A record of every file in the library, with its labels and status.",
                why="The Documents screen needs to list files that aren't searchable yet, or that failed.",
                columns=_columns(source="The file's path in the documents folder. No two rows have the same one.",
                                 product="From the file's folder.", version="From the file's folder.",
                                 doc_type="From the file's folder.",
                                 file_hash="The fingerprint of the file's content.",
                                 status="pending, processing, indexed or failed.",
                                 error="The reason, when it failed.",
                                 chunk_count="How many passages it has."),
                links=[],
                written_by="Uploads, and each indexing run.", read_by="The Documents screen, and opening a source.",
                files=["src/rag/dms/repository.py", "src/rag/dms/tracking.py"],
            ),
            Table(
                name="chunks", tagline="The searchable passages",
                what="Every passage of every document, with its embedding and labels.",
                why="This is the table each question searches. The labels are repeated on every row, so one query "
                    "can filter and compare at the same time.",
                columns=_columns(content="The passage's text.",
                                 embedding="Its meaning, as a list of numbers.",
                                 content_tsv="Its words, prepared for keyword search. PostgreSQL fills this in.",
                                 source="The file it came from.", product="Copied from the file's folder.",
                                 version="Copied from the file's folder.", page="The page it starts on.",
                                 file_hash="The file's fingerprint when it was indexed."),
                links=[TableLink(to="documents", kind="same_value",
                                 how="Both hold the file's path in source. There is no foreign key, so the search "
                                     "works without the document list.")],
                written_by="Indexing. Deleting a document removes its rows.", read_by="Every ordinary question.",
                files=["src/rag/providers.py", "src/rag/ingestion/passages.py", "src/rag/retrieval/keyword.py"],
            ),
        ]),
        TableGroup(name="Version comparison", tables=[
            Table(
                name="release_changes", tagline="What changed, and when",
                what="One row for each change found in a release note.",
                why="A comparison can select changes by version, instead of searching through text.",
                columns=_columns(product="The product.", version="The release the change belongs to.",
                                 kind="new, changed, deprecated or discontinued.",
                                 subject="What it is about.", summary="The change in a sentence or two.",
                                 page="Where it is in the note.", quote="The words copied from that page.",
                                 removed_in="The version it is, or will be, removed in, if stated."),
                links=[TableLink(to="prepared_files", kind="same_value",
                                 how="Both hold the release note's path in source.")],
                written_by="Preparing release notes.", read_by="Comparison questions.",
                files=["src/rag/comparison/store.py"],
            ),
            Table(
                name="prepared_files", tagline="Which notes were read",
                what="One row for each release note that has been prepared.",
                why="It shows what still has to be prepared, so nothing is paid for twice.",
                columns=_columns(source="The release note's path.",
                                 file_hash="Its fingerprint, to notice when it changes.",
                                 extracted_with="The model and rules that were used.",
                                 prepared_at="When it was done."),
                links=[],
                written_by="Preparing release notes.",
                read_by="The Prepare notice on the Documents screen, and comparison questions.",
                files=["src/rag/comparison/store.py"],
            ),
            Table(
                name="platform_support", tagline="Supported platforms",
                what="The databases, browsers and other platforms each release supports.",
                why="Comparing two releases shows which platforms were added or dropped.",
                columns=_columns(version="The release.", category="Such as database or browser.",
                                 product_name="The platform's name.", product_version="The platform's version.",
                                 page="Where it is in the note."),
                links=[TableLink(to="prepared_files", kind="same_value",
                                 how="Both hold the release note's path in source.")],
                written_by="Preparing release notes.", read_by="Comparison questions.",
                files=["src/rag/comparison/store.py"],
            ),
        ]),
        TableGroup(name="People", tables=[
            Table(
                name="sessions", tagline="Who is signed in now",
                what="One row for each browser that is signed in.",
                why="Because it is kept on the server, an administrator can end someone's access at once.",
                columns=_columns(token_hash="A one-way code made from the browser's token.",
                                 user_id="Who it belongs to.", expires_at="When it stops working."),
                links=[TableLink(to="users", kind="foreign_key", how="Each session belongs to one user.")],
                written_by="Signing in and out.", read_by="Every request.",
                files=["src/rag/auth/store.py", "src/rag/auth/sessions.py"],
            ),
            Table(
                name="users", tagline="Who may sign in",
                what="One row for each person, with their role.",
                why="The app needs to know who is asking before it answers anything.",
                columns=_columns(username="The name used to sign in.", display_name="The name shown on screen.",
                                 role="user or admin.",
                                 password_hash="A one-way code made from the password. The password isn't stored.",
                                 active="False when the account is disabled.",
                                 temporary_password_expires_at="Set while the password is a temporary one."),
                links=[],
                written_by="The Users screen, changing a password, and the script that adds the first "
                           "administrator.",
                read_by="Sign-in, and every request.",
                files=["src/rag/auth/store.py", "src/rag/auth/manage.py"],
            ),
            Table(
                name="chat_usage", tagline="Questions asked per day",
                what="How many questions each person asked on each day.",
                why="It limits what one person can spend on Claude, and a restart doesn't reset it.",
                columns=_columns(user_id="Who asked.", day="The day, from midnight to midnight in India.",
                                 questions="How many questions reached Claude that day."),
                links=[TableLink(to="users", kind="foreign_key", how="Each count belongs to one user.")],
                written_by="Every question answered with Claude, except administrators' questions.",
                read_by="The daily limit, before a question is answered.",
                files=["src/rag/chat_limits.py"],
            ),
        ]),
    ],
    notes=[
        Notes(title="How labels reach a search", lines=[
            "A file's folders give its product, version and document type. Indexing copies them onto every passage.",
            "When a question is about Content Management 24.4, the search looks only at rows with that product and "
            "that version.",
            "Tags that administrators add are not copied onto passages. The app first finds the files with the tag, "
            "then searches only those files. That is why changing such a tag needs no new indexing.",
        ]),
        Notes(title="What is not in the database", lines=[
            "Chats. The open chat is kept only in the browser tab. Saving chats per user is planned.",
            "The original files. They stay in the documents folder.",
            "The question log. It is a separate file, and is off unless a setting names one.",
            "The progress of a running job. It is kept in memory and lost if the server restarts.",
        ]),
    ],
)
