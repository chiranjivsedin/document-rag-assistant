"""Sign-in and security: accounts, sessions, and what each role may do."""

from rag.api.architecture.models import Feature, Flow, Grid, Safeguard, Step

SECURITY = Flow(
    id="security", name="Sign-in and security",
    intro="How the app knows who is asking, and what they may do. The examples follow Sam, a new colleague who gets "
          "an ordinary user account.",
    steps=[
        Step(
            id="add-user", name="An account is created", tagline="With a temporary password", status="built",
            what="An administrator adds a person on the Users screen and gets a temporary password to pass on.",
            why="Nobody can register themselves, so only people we know get in.",
            how=[
                "The app makes the temporary password. The administrator can't choose it, and sees it only once.",
                "It works for 3 days, and only to choose a new password.",
                "A forgotten password is handled the same way: an administrator makes a new temporary one.",
                "The very first administrator is added with a script on the server.",
            ],
            receives="A username, a name and a role.",
            produces="An account and a temporary password.",
            example="An administrator adds Sam with the role User, and gives Sam the temporary password.",
            files=["src/rag/auth/manage.py", "src/rag/api/users.py", "scripts/create_user.py"],
        ),
        Step(
            id="check-password", name="The password is checked", tagline="Never stored as typed", status="built",
            what="Compares the typed password with the stored code for that account.",
            why="If someone stole the database, they still wouldn't have the passwords.",
            how=[
                "Passwords are stored as an Argon2id hash. This is a one-way code, and is slow to guess on purpose.",
                "A wrong username, a wrong password and a disabled account all give the same message.",
                "They also take about the same time, so nobody can find out which usernames exist.",
                "After 5 wrong passwords for a username within 15 minutes, further tries from the same place are "
                "refused for a while.",
                "Only 2 passwords are checked at the same moment, because each check needs a lot of memory.",
            ],
            receives="A username and password.",
            produces="Yes or no.",
            example="Sam types the temporary password, and it matches.",
            files=["src/rag/auth/passwords.py", "src/rag/auth/sessions.py", "src/rag/auth/attempts.py"],
        ),
        Step(
            id="start-session", name="A session starts", tagline="A token in a cookie", status="built",
            what="Gives the browser a random token that proves who is signed in.",
            why="The password is then needed only once, not with every click.",
            how=[
                "The token is in a cookie that scripts on the page can't read, and that other websites can't make "
                "the browser send.",
                "The database keeps only a hash of the token.",
                "A session lasts 8 hours by default, counted from signing in.",
            ],
            receives="A successful sign-in.",
            produces="A session row, and a cookie in the browser.",
            example="Sam signs in at 9:00. The session ends at 17:00.",
            files=["src/rag/auth/sessions.py", "src/rag/api/auth.py"],
        ),
        Step(
            id="new-password", name="A new password is chosen", tagline="Only after a temporary one",
            status="built",
            what="Asks the person to replace the temporary password before they can do anything else.",
            why="Two people have seen the temporary password. After this step, only one knows the real one.",
            how=[
                "Until it is done, the server refuses every other action.",
                "The new password needs at least 12 characters, and can't be the username.",
                "Changing a password signs the person out on their other devices.",
            ],
            receives="The temporary password and a new one.",
            produces="An account only its owner can use.",
            example="Sam chooses a new password and reaches the Chat screen.",
            files=["src/rag/api/auth.py", "src/rag/auth/passwords.py",
                   "frontend/src/features/auth/ChooseNewPasswordPage.tsx"],
        ),
        Step(
            id="check-session", name="Every request is checked", tagline="Refused unless signed in", status="built",
            what="Looks up the session before the request reaches any other part of the app.",
            why="One check in front of everything can't be forgotten when a new feature is added.",
            how=[
                "Without a valid session, only signing in or out, a basic health check and the web app's own files "
                "are open.",
                "The account is read again each time, so disabling someone works from their next click.",
                "If the check itself fails, the request is refused, not let through.",
            ],
            receives="Any request, with its cookie.",
            produces="The signed-in person, or a refusal.",
            example="Sam asks a question. The session is valid, so it goes on.",
            files=["src/rag/api/auth.py", "src/rag/auth/store.py"],
        ),
        Step(
            id="check-role", name="The role is checked", tagline="User or administrator", status="built",
            what="Decides whether this person may do this particular thing.",
            why="Everyone needs answers, but only a few people should change the library or the accounts.",
            how=[
                "There is a short list of what ordinary users may do. Everything else is for administrators.",
                "So a new feature is closed to ordinary users until someone adds it to the list.",
                "The web app hides buttons a person can't use, but the server makes the decision.",
            ],
            receives="The person's role and what they asked for.",
            produces="The action is done, or refused.",
            example="Sam opens the address of this page by hand. The server refuses to send its text.",
            files=["src/rag/api/auth.py", "frontend/src/App.tsx"],
        ),
        Step(
            id="end-session", name="The session ends", tagline="By choice, by time or by an administrator",
            status="built",
            what="Makes the token useless.",
            why="A forgotten browser shouldn't stay signed in for ever.",
            how=[
                "Signing out ends the session in that browser.",
                "After the set hours it ends by itself, even while someone is working.",
                "Disabling an account, or resetting its password, ends all of its sessions at once.",
            ],
            receives="A sign-out, the end of the time, or an administrator's change.",
            produces="The sign-in page.",
            example="At 17:00 Sam sees \"Your session has ended\" and signs in again.",
            files=["src/rag/auth/sessions.py", "src/rag/auth/store.py", "frontend/src/features/auth/useAuth.tsx"],
        ),
    ],
    safeguards=[
        Safeguard(problem="Someone steals a copy of the database",
                  handling="It holds no passwords or usable session tokens. The passages of our documents are "
                           "readable, so copies must still be kept safe."),
        Safeguard(problem="Someone keeps guessing passwords",
                  handling="Within 15 minutes, one internet address gets 5 wrong tries for a username and 20 in total. "
                           "One username gets 50 from all addresses together. After that, sign-in is refused until "
                           "enough time has passed. A password reset by an administrator lifts it for that username. "
                           "Change password has the same limits, counted separately."),
        Safeguard(problem="An administrator tries to disable their own account",
                  handling="It is refused. The last active administrator can't be removed either."),
        Safeguard(problem="An uploaded file has a dangerous name or is too large",
                  handling="It is refused. A file can only be saved inside the documents folder."),
        Safeguard(problem="Something fails inside the app",
                  handling="The user sees a short message. The technical details go only to the server's log."),
        Safeguard(problem="A document contains text written to mislead the model",
                  handling="The model can only write text. It can't search, change data or call other systems. The "
                           "answer itself could still be affected, so sources should be checked."),
    ],
    grids=[Grid(title="What each role can do", columns=["Action", "User", "Administrator"], rows=[
        ["Ask questions", "Yes", "Yes"],
        ["Read and download documents", "Yes", "Yes"],
        ["Change their own password", "Yes", "Yes"],
        ["Upload documents", "No", "Yes"],
        ["Delete documents", "No", "Yes"],
        ["Edit tags", "No", "Yes"],
        ["Start indexing", "No", "Yes"],
        ["Prepare release notes", "No", "Yes"],
        ["Manage users", "No", "Yes"],
        ["See this page", "No", "Yes"],
    ])],
    features=[
        Feature(name="Sign-in lockout", status="built",
                note="Repeated wrong passwords block further tries for up to 15 minutes."),
        Feature(name="Audit log", status="planned", note="There is no record of who changed what."),
        Feature(name="HTTPS", status="planned",
                note="The app doesn't encrypt traffic itself. This is needed before it is used over a network."),
    ],
)
