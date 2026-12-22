import pytest

from conftest import write
from starchart.notes import NoteStore
from starchart.query import screen
from starchart.scan import rules

UI = {
    "web/Checkout.tsx": """export function Checkout({ name }) {
  return <div><h1>Review your order</h1><input placeholder="Promo code" />
    <button>Pay now</button><p>{t('delivery.note')}</p><p>{`Hello ${name}, almost done`}</p></div>
}
""",
    "web/Cart.tsx": "export const Cart = () => <button>Pay now</button>\n",
    "web/locales/en.json": '{"delivery": {"note": "Arrives in 10 minutes"}}',
    "app/strings.dart": "const texts = {\n  'emptyTitle': 'Nothing booked yet',\n};\n",
    "app/empty.dart": "class Empty {\n  build() => Text(loc.emptyTitle);\n}\n",
}


@pytest.fixture
def ui(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, UI)
    pipeline.run("app")
    return graph, pipeline.sources


def test_screen_with_most_and_rarest_texts_wins(ui):
    graph, sources = ui
    found = screen.find_screen(graph, sources, "app", ["Review your order", "PAY NOW", "Hello Asha, almost done"])
    first = found["screens"][0]
    assert first["path"] == "web/Checkout.tsx" and first["symbols"] == ["Checkout"]
    assert len(first["matched"]) == 3 and found["screens"][1]["path"] == "web/Cart.tsx"


def test_translation_keys_are_followed(ui):
    graph, sources = ui
    assert screen.find_screen(graph, sources, "app", ["Arrives in 10 minutes"])["screens"][0]["path"] == "web/Checkout.tsx"
    assert screen.find_screen(graph, sources, "app", ["Nothing booked yet"])["screens"][0]["path"] == "app/empty.dart"


def test_no_match_and_bad_input(ui):
    graph, sources = ui
    assert screen.find_screen(graph, sources, "app", ["completely absent words"])["screens"] == []
    for bad in ([], ["ab"], ["x" * 10] * 41):
        with pytest.raises(ValueError):
            screen.find_screen(graph, sources, "app", bad)


KEY = "AKIA" + "ABCDEFGHIJKLMNOP"
RISKY = f'''import os, subprocess, yaml, requests
API_KEY = "{KEY}"
db_password = "s3cretValue99"
token = os.environ["TOKEN"]
password = "changeme"
def run(cmd, db, uid, data):
    subprocess.run(cmd, shell=True)
    requests.get("https://x", verify=False)
    db.execute(f"SELECT * FROM users WHERE id = {{uid}}")
    db.execute("DELETE FROM users WHERE id = " + uid)
    db.execute("SELECT * FROM users WHERE id = ?", (uid,))
    yaml.load(data)
    yaml.load(data, Loader=yaml.SafeLoader)
    eval(data)
    model.eval()
    # eval(data) in a comment
'''


def test_scan_finds_risks_and_never_shows_secrets(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {"a.py": RISKY, "tests/test_a.py": "def t():\n    eval('1')\n",
                 "b.ts": "const agent = new Agent({ rejectUnauthorized: false })\nexport const el = <i/>\n"})
    pipeline.run("app")
    result = rules.scan(graph, pipeline.sources, "app")
    found = {(f["rule"], f["path"], f["line"]) for f in result["findings"]}
    assert found == {("secret", "a.py", 2), ("secret", "a.py", 3), ("shell", "a.py", 7), ("tls-off", "a.py", 8),
                     ("sql-built", "a.py", 9), ("sql-built", "a.py", 10), ("unsafe-load", "a.py", 12),
                     ("eval", "a.py", 14), ("tls-off", "b.ts", 1)}
    assert KEY not in str(result) and "s3cretValue99" not in str(result)
    assert result["findings"][0]["severity"] == "high"
    assert any(f["symbol"] == "run" for f in result["findings"])
    assert any(f["path"].startswith("tests/") for f in rules.scan(graph, pipeline.sources, "app", include_tests=True)["findings"])


def test_notes(tmp_path):
    notes = NoteStore(tmp_path)
    first = notes.add("app", "OrderService.create", "Retries are on purpose.", "a@x.com")
    notes.add("app", "", "Deploys on Fridays are fine.", "b@x.com")
    notes.add("web", "OrderService.create", "other source", "b@x.com")
    assert [n["text"] for n in notes.find("app", target="OrderService.create")] == ["Retries are on purpose."]
    assert [n["author"] for n in notes.find("app", query="friday")] == ["b@x.com"]
    assert len(notes.find("app")) == 2 and len(notes.find()) == 3
    with pytest.raises(ValueError):
        notes.delete(first["id"], "b@x.com")
    notes.delete(first["id"], "a@x.com")
    assert len(notes.find("app")) == 1
    for bad in ("", "   ", "x" * 2001):
        with pytest.raises(ValueError):
            notes.add("app", "", bad, "a")


@pytest.mark.parametrize("text,is_sql", [
    ("update keel to the latest version", False), ("delete the draft", False), ("insert coin here", False),
    ("update users set name = 1", True), ("delete from users", True), ("insert into users (id) values (1)", True)])
def test_sentences_starting_with_a_verb_are_not_sql(text, is_sql):
    from starchart.schema.access import looks_like_sql

    assert looks_like_sql(text) is is_sql


def test_html_templates_and_key_definers(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {
        "templates/login.html": "<form><h1>Welcome back</h1><input value='Sign in'></form>",
        "lib/l10n.dart": "const m = {\n  'login': 'Log in here',\n};\nString get login => get('login');\n",
        "lib/login_page.dart": "class LoginPage {\n  build() => Text(l.login);\n}\n",
        "lib/auth.dart": "class Auth {\n  run() => api.login();\n}\n",
        "a.py": "x = 1\n",
    })
    pipeline.run("app")
    found = screen.find_screen(graph, pipeline.sources, "app", ["Welcome back", "Sign in"])
    assert found["screens"][0]["path"] == "templates/login.html"
    paths = [s["path"] for s in screen.find_screen(graph, pipeline.sources, "app", ["Log in here"])["screens"]]
    assert paths == ["lib/login_page.dart"]


def test_template_tags_around_text(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {"t/new.html": "{% block title %}New Post{% endblock %}\n<a>{{ user }} signed in</a>\n", "a.py": "x=1\n"})
    pipeline.run("app")
    assert screen.find_screen(graph, pipeline.sources, "app", ["New Post"])["screens"][0]["matched"][0]["line"] == 1


def test_note_author_is_the_logged_in_person(tmp_path):
    from starlette.testclient import TestClient

    from starchart.config import AuthConfig, Config, SourceConfig
    from starchart.server.mcp import build_app

    class Verifier:
        def verify(self, token):
            return {"email": f"{token}@acme.com"}

    class Runtime:
        config = Config(sources=[SourceConfig("app", tmp_path)], host="127.0.0.1",
                        auth=AuthConfig("https://login.example", "x"), state_dir=tmp_path)
        verifier = Verifier()
        notes = NoteStore(tmp_path)
        sources = {"app": None}

        def source(self, name):
            return self.sources[name]

    with TestClient(build_app(Runtime()), base_url="http://127.0.0.1:8080") as client:
        def call(who, name, arguments):
            return client.post("/mcp", headers={"Authorization": f"Bearer {who}",
                                                "Accept": "application/json, text/event-stream"},
                               json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": name, "arguments": arguments}})

        for who in ("ann", "bob"):
            assert call(who, "add_note", {"source": "app", "text": f"by {who}"}).status_code == 200
        authors = {n["text"]: n["author"] for n in Runtime.notes.find("app")}
        assert authors == {"by ann": "ann@acme.com", "by bob": "bob@acme.com"}
        bobs = next(n["id"] for n in Runtime.notes.find("app") if n["author"].startswith("bob"))
        assert "no note of yours" in call("ann", "delete_note", {"note_id": bobs}).text


@pytest.mark.parametrize("language,line", [
    ("typescript", "spawnSync(command, { cwd, shell: true })"),
    ("javascript", "spawn('sh', ['-c', cmd])"),
    ("go", 'exec.Command("bash", "-c", input)'),
    ("java", 'new ProcessBuilder("sh", "-c", cmd)'),
    ("dart", "Process.run(cmd, [], runInShell: true);"),
])
def test_shell_use_in_other_languages(language, line):
    assert [r[0] for r in rules._check(line, language)] == ["shell"]
