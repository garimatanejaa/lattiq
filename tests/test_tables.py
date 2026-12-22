import pytest

from conftest import write
from starchart.query import impact, tables
from starchart.query import graph as graph_query
from starchart.schema.replay import replay

MIGRATIONS = {
    "db/V1__init.sql": """-- users; with a ; in a comment
CREATE TABLE IF NOT EXISTS public.users (
  id INT PRIMARY KEY,
  name VARCHAR(20) DEFAULT 'a;b',
  price NUMERIC(10, 2),
  UNIQUE (id, name)
);
CREATE TABLE "Orders" (id INT, user_id INT REFERENCES users(id));
CREATE TABLE temp_x (id INT);
CREATE FUNCTION f() RETURNS void AS $$ BEGIN DROP TABLE users; END $$ LANGUAGE plpgsql;
""",
    "db/V2__change.sql": "ALTER TABLE users ADD COLUMN email TEXT, DROP COLUMN price;\nDROP TABLE IF EXISTS temp_x;\n",
    "db/V10__rename.sql": "ALTER TABLE users RENAME COLUMN name TO full_name;\nCREATE TABLE audit (id INT);\n",
    "db/V3__audit.sql": "CREATE TABLE audit_old (id INT);\nALTER TABLE audit_old RENAME TO audit;\n",
    "db/V2__change.down.sql": "DROP TABLE users;\n",
}


def test_replay_in_version_order():
    found = replay({p: t for p, t in MIGRATIONS.items()})
    assert sorted(found) == ["audit", "orders", "users"]
    assert [c["name"] for c in found["users"]["columns"]] == ["id", "full_name", "email"]
    assert [c["file"] for c in found["users"]["changes"]] == ["db/V1__init.sql", "db/V2__change.sql", "db/V10__rename.sql"]


APP = '''from fastapi import FastAPI
app = FastAPI()
def load_user(db, uid):
    return db.execute("SELECT id, full_name FROM users WHERE id = %s", uid)
def save_order(db):
    db.execute("""
        INSERT INTO orders (id) SELECT id FROM users
    """)
def rename(db):
    db.execute(f"UPDATE public.users SET full_name = {x} WHERE id = 1")
def help_text():
    # DELETE FROM users
    return "select a name from users list"
@app.get("/users")
def users(db):
    return load_user(db, 1)
'''


@pytest.fixture
def graph(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {**MIGRATIONS, "app.py": APP})
    pipeline.run("app")
    return graph


def names(items):
    return sorted({i["symbol"] for i in items})


def test_sql_in_code_gives_readers_and_writers(graph):
    users = tables.describe_table(graph, "app", "users")
    assert names(users["readers"]) == ["load_user", "save_order"]
    assert names(users["writers"]) == ["rename"]
    assert [e["path"] for e in users["endpoints"]] == ["/users"]
    assert names(tables.describe_table(graph, "app", "ORDERS")["writers"]) == ["save_order"]
    listed = {t["table"]: (t["readers"], t["writers"]) for t in tables.list_tables(graph, "app")["tables"]}
    assert listed == {"audit": (0, 0), "orders": (0, 1), "users": (2, 1)}
    with pytest.raises(ValueError):
        tables.describe_table(graph, "app", "nope")


def test_new_migration_in_a_diff_names_affected_code(graph):
    diff = ("--- /dev/null\n+++ b/db/V11__drop.sql\n@@ -0,0 +1 @@\n+ALTER TABLE users DROP COLUMN full_name;\n")
    result = impact.change_impact(graph, diff)
    (table,) = result["tables"]
    assert table["table"] == "users" and names(table["writers"]) == ["rename"]
    assert result["not_indexed"] == []


def test_changed_function_and_explain_show_tables(graph):
    diff = "--- a/app.py\n+++ b/app.py\n@@ -4 +4 @@\n-    x\n+    y\n"
    assert impact.change_impact(graph, diff)["tables"][0]["table"] == "users"
    assert graph_query.explain_symbol(graph, "save_order")["tables"] == [
        {"table": "orders", "mode": "write"}, {"table": "users", "mode": "read"}]


def test_jpa_entities_and_repositories(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {
        "schema.sql": "CREATE TABLE owners (id INT);\nCREATE TABLE pet_type (id INT);\n",
        "com/a/Owner.java": 'package com.a; @Entity @Table(name = "owners") public class Owner {}',
        "com/a/PetType.java": "package com.a; @Entity public class PetType {}",
        "com/a/OwnerRepository.java": "package com.a; public interface OwnerRepository extends JpaRepository<Owner, Integer> { Owner findByName(String n); }",
        "com/a/Types.java": 'package com.a; public interface Types extends Repository<PetType, Integer> {\n  @Query("SELECT p FROM PetType p ORDER BY p.name")\n  List<PetType> all();\n}',
        "com/a/Service.java": "package com.a; class Service { OwnerRepository owners; void read() { owners.findByName(\"x\"); } void write(Owner o) { owners.save(o); } void other() { owners.toString(); } }",
    })
    pipeline.run("app")
    owners = tables.describe_table(graph, "app", "owners")
    assert names(owners["readers"]) == ["Service.read"] and names(owners["writers"]) == ["Service.write"]
    assert names(tables.describe_table(graph, "app", "pet_type")["readers"]) == ["Types.all"]


def test_sqlalchemy_models(repo, stack):
    pipeline, graph, *_ = stack
    write(repo, {
        "s.sql": "CREATE TABLE items (id INT);",
        "models.py": "class Item(Base):\n    __tablename__ = 'items'\n",
        "crud.py": "from models import Item\ndef get(db):\n    return db.query(Item).all()\n"
                   "def add(db):\n    db.add(Item(id=1))\ndef wipe(db):\n    db.execute(delete(Item))\n",
    })
    pipeline.run("app")
    items = tables.describe_table(graph, "app", "items")
    assert names(items["readers"]) == ["get"] and names(items["writers"]) == ["add", "wipe"]


def test_schema_is_searchable_and_sql_passwords_masked(repo, stack):
    from starchart.query import search

    pipeline, graph, vectors, embedder = stack
    write(repo, {"s.sql": "CREATE USER bob IDENTIFIED BY 'hunter2';\nCREATE ROLE r PASSWORD 'hunter3';\nCREATE TABLE t (id INT);\n"})
    pipeline.run("app")
    (hit,) = search.find_code(graph, vectors, embedder, "t", kind="schema")
    assert hit["title"] == "table t"
    assert "hunter" not in pipeline.sources["app"].read("s.sql", 1, 5)


@pytest.mark.parametrize("text,is_sql", [
    ("SELECT u.id user_id FROM users u", True),
    ("select id, name as n from users", True),
    ("select count(*) from users", True),
    ("Select a name from users list", False),
    ("pick something from users", False),
])
def test_prose_is_not_sql(text, is_sql):
    from starchart.schema.access import looks_like_sql

    assert looks_like_sql(text) is is_sql


def test_queries_split_over_several_strings():
    from starchart.schema.access import strings

    python = 'q = (\n    "SELECT id"\n    f" FROM post p"\n)\nf("a", "b")\n'
    java = 'String q = "SELECT *"\n    + " FROM users";'
    assert list(strings(python, "python")) == [("SELECT id FROM post p", 2), ("a", 5), ("b", 5)]
    assert list(strings(java, "java")) == [("SELECT * FROM users", 1)]


def test_python_class_without_tablename_does_not_hang():
    import time

    from starchart import parsers
    from starchart.model import SourceFile
    from starchart.schema.access import find_access

    code = "class A:\n" + "    x = 1\n    \n" * 200 + "class B(Base):\n    name = 2\n\n    __tablename__ = 'items'\n"
    results = [parsers.parse(SourceFile("s", "m.py", "python", code, "h"))]
    started = time.perf_counter()
    from starchart.schema.access import _entities

    assert _entities(results, {"items": {}}) == {"B": "items"}
    assert find_access(results, {"items": {}}) == []
    assert time.perf_counter() - started < 1
