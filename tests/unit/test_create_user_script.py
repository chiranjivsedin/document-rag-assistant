"""scripts/create_user.py with the database in memory: the password is asked twice, checked, and stored only as a
hash; mistakes change nothing."""

import importlib.util
from pathlib import Path

import psycopg
import pytest

from rag.auth.passwords import verify_password

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "create_user.py"
PASSWORD = "correct horse battery"


def load_script():
    spec = importlib.util.spec_from_file_location("create_user_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def database(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://rag:secret@127.0.0.1:5433/rag")


def run(fake_users, argv, answers):
    replies = iter(answers)
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return next(replies)

    code = load_script().main(argv, ask=ask, store_factory=lambda url: fake_users)
    return code, prompts


def test_adds_a_user_with_a_hashed_password(fake_users, capsys):
    code, prompts = run(fake_users, ["Asha.Rao", "--name", " Asha  Rao "], [PASSWORD, PASSWORD])
    assert code == 0
    user = fake_users.get_user("asha.rao")
    assert (user.username, user.display_name, user.role, user.active) == ("asha.rao", "Asha Rao", "user", True)
    assert user.password_hash != PASSWORD and verify_password(user.password_hash, PASSWORD)
    assert prompts == ["Password for asha.rao: ", "Type it again: "]
    out = capsys.readouterr()
    assert "Added user 'asha.rao' (Asha Rao)." in out.out
    assert PASSWORD not in out.out + out.err


def test_adds_an_admin(fake_users):
    assert run(fake_users, ["lead", "--name", "Team Lead", "--role", "admin"], [PASSWORD, PASSWORD])[0] == 0
    assert fake_users.get_user("lead").role == "admin"


@pytest.mark.parametrize("answers, message", [
    (["short", "short"], "at least 12"),
    ([PASSWORD, PASSWORD + "x"], "don't match"),
    (["asha.rao.2026", "asha.rao.2026"], None),
])
def test_password_mistakes_change_nothing(fake_users, capsys, answers, message):
    code, _ = run(fake_users, ["asha.rao.2026", "--name", "Asha"], answers)
    if message is None:  # the username as password
        message = "can't be the username"
    assert code == 1
    assert fake_users.users == {}
    assert message in capsys.readouterr().err


def test_a_taken_username_is_refused(fake_users, capsys):
    run(fake_users, ["asha", "--name", "Asha"], [PASSWORD, PASSWORD])
    code, _ = run(fake_users, ["ASHA", "--name", "Someone Else"], [PASSWORD, PASSWORD])
    assert code == 1
    assert "already exists" in capsys.readouterr().err
    assert fake_users.get_user("asha").display_name == "Asha"


def test_a_bad_username_is_refused_before_asking_for_a_password(fake_users, capsys):
    code, prompts = run(fake_users, ["a b", "--name", "Asha"], [])
    assert code == 1 and prompts == []
    assert "3 to 64 characters" in capsys.readouterr().err


def test_an_unknown_role_is_refused(fake_users):
    with pytest.raises(SystemExit):
        run(fake_users, ["asha", "--name", "Asha", "--role", "owner"], [])


def test_a_database_error_shows_no_details(fake_users, capsys):
    fake_users.fail_on["add_user"] = psycopg.OperationalError("password=hunter2 host=10.1.2.3")
    code, _ = run(fake_users, ["asha", "--name", "Asha"], [PASSWORD, PASSWORD])
    assert code == 1
    err = capsys.readouterr().err
    assert "OperationalError" in err and "hunter2" not in err and PASSWORD not in err


def test_without_a_database_url(fake_users, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setattr("rag.config.load_dotenv", lambda *a, **k: None)  # .env must not bring one back
    code, prompts = run(fake_users, ["asha", "--name", "Asha"], [])
    assert code == 1 and prompts == []
    assert "DATABASE_URL is not set" in capsys.readouterr().err
