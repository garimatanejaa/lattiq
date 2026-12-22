import pytest

from starchart import parsers
from starchart.index.linker import link
from starchart.model import SourceFile
from starchart.sources.local import language_of


def build(files):
    results = [parsers.parse(SourceFile("s", p, language_of(p.rsplit("/", 1)[-1]), c, "h")) for p, c in files.items()]
    assert not [r.error for r in results if r.error]
    linked = link(results)
    names = {s.id: f"{s.path.rsplit('/', 1)[-1]}:{s.qualname}" for s in linked.symbols}
    calls = {(names[c.caller_id], names[c.callee_id], c.certainty) for c in linked.calls}
    endpoints = {(e.method, e.path, names.get(e.handler_id)) for e in linked.endpoints}
    return results, linked, calls, endpoints


JAVA = {
    "src/main/java/com/a/OrderController.java": '''package com.a;
import com.a.pay.Gateway;

@RestController
@RequestMapping("/orders")
public class OrderController {
    private final OrderService service;

    // Reads one order.
    @GetMapping("/{id}")
    public String get(String id) { check(); return service.find(id); }

    @RequestMapping(value = "/pay", method = RequestMethod.POST)
    public void pay() { Gateway.charge(); this.check(); System.out.println("x"); new Gateway(); }

    void check() {}
}
''',
    "src/main/java/com/a/OrderService.java": '''package com.a;
public class OrderService {
    public String find(String id) { return id; }
}
''',
    "src/main/java/com/a/pay/Gateway.java": '''package com.a.pay;
public class Gateway {
    public static void charge() {}
    public void println(String s) {}
}
''',
}


def test_java_calls_and_spring_endpoints():
    _, linked, calls, endpoints = build(JAVA)
    get, pay = "OrderController.java:OrderController.get", "OrderController.java:OrderController.pay"
    check = "OrderController.java:OrderController.check"
    assert {(get, check, "exact"), (get, "OrderService.java:OrderService.find", "exact"),
            (pay, "Gateway.java:Gateway.charge", "exact"), (pay, check, "exact"),
            (pay, "Gateway.java:Gateway", "exact")} == calls  # println on System.out is not ours
    assert endpoints == {("GET", "/orders/{id}", get), ("POST", "/orders/pay", pay)}
    (symbol,) = [s for s in linked.symbols if s.qualname == "OrderController.get"]
    assert symbol.doc == "Reads one order."


def test_java_http_clients():
    results, _, _, endpoints = build({"A.java": '''
@FeignClient(name = "pay")
interface PayClient { @PostMapping("/charges/{id}") void charge(String id); }
class A {
    RestTemplate rest;
    void f(String id) { rest.getForObject("http://orders/orders/" + id, String.class); }
}
'''})
    assert sorted((c.method, c.path) for c in results[0].http) == [("GET", "/orders/{}"), ("POST", "/charges/{}")]
    assert endpoints == set()


GO = {
    "cmd/main.go": '''package main

import (
    "fmt"
    "net/http"

    "example.com/shop/internal/orders"
)

func main() {
    r := gin.Default()
    v1 := r.Group("/v1")
    h := &orders.Handler{}
    v1.GET("/orders/:id", h.Get)
    r.POST("/ping", func(c *gin.Context) { orders.Save() })
    fmt.Println("x")
    http.Get(fmt.Sprintf("%s/pay/%d", base, 1))
    helper()
}
''',
    "cmd/util.go": "package main\n\nfunc helper() {}\nfunc Println() {}\n",
    "internal/orders/handler.go": '''package orders

type Handler struct{ repo *Repo }

// Get returns one order.
func (h *Handler) Get(c *gin.Context) { h.repo.Load(); Save(); h.log(); c.JSON(200, nil) }
func (h *Handler) log()              {}
func Save()                          {}
''',
    "internal/orders/repo.go": "package orders\n\ntype Repo struct{}\n\nfunc (r *Repo) Load() {}\nfunc (r *Repo) JSON() {}\n",
}


def test_go_calls_gin_endpoints_and_http():
    results, _, calls, endpoints = build(GO)
    get, save = "handler.go:Handler.Get", "handler.go:Save"
    literal = "main.go:POST /ping"
    assert {("main.go:main", "util.go:helper", "exact"), (literal, save, "exact"),
            (get, "repo.go:Repo.Load", "exact"), (get, save, "exact"),
            (get, "handler.go:Handler.log", "exact")} <= calls
    assert not [c for c in calls if c[1].endswith(("Println", "Repo.JSON"))]  # fmt and gin are not ours
    assert endpoints == {("GET", "/v1/orders/:id", get), ("POST", "/ping", literal)}
    main = next(r for r in results if r.file.path == "cmd/main.go")
    assert [(c.method, c.path) for c in main.http] == [("GET", "/pay/{}")]


DART = {
    "lib/api.dart": "class Api {\n  void fetch(String id) {}\n  static void ping() {}\n}\nvoid helper() {}\n",
    "lib/page.dart": '''import 'package:shop/api.dart';
import 'package:http/http.dart' as http;

/// Shows an order.
class OrderPage {
  final Api api;
  OrderPage(this.api);
  @override
  Future<void> load(String id) async {
    api.fetch(id);
    Api.ping();
    helper();
    render();
    await dio.get('/orders/$id');
    http.post(Uri.parse('$base/pay'));
    print(id);
  }
  void render() {}
}
''',
    "lib/other.dart": "void print(x) {}\nvoid post() {}\n",
}


def test_dart_calls_and_http():
    results, linked, calls, _ = build(DART)
    load = "page.dart:OrderPage.load"
    assert {(load, "api.dart:Api.fetch", "exact"), (load, "api.dart:Api.ping", "exact"),
            (load, "api.dart:helper", "exact"), (load, "page.dart:OrderPage.render", "exact")} <= calls
    assert not [c for c in calls if c[1].endswith(":post")]  # http.post is the library's
    page = next(r for r in results if r.file.path == "lib/page.dart")
    assert [(c.method, c.path) for c in page.http] == [("GET", "/orders/{}"), ("POST", "/pay")]
    assert next(s for s in linked.symbols if s.qualname == "OrderPage").doc == "Shows an order."


MANIFESTS = [
    ("pom.xml", '<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>com.a</groupId><artifactId>api</artifactId>'
                "<dependencies><dependency><groupId>com.a</groupId><artifactId>shared</artifactId></dependency></dependencies></project>",
     "mvn:com.a:api", "mvn:com.a:shared"),
    ("build.gradle", "group = 'com.a'\ndependencies {\n  implementation 'com.a:shared:1.0'\n  testImplementation(\"junit:junit:4\")\n}\n",
     None, "mvn:com.a:shared"),
    ("go.mod", "module example.com/shop\n\ngo 1.22\n\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.0 // indirect\n)\n",
     "go:example.com/shop", "go:github.com/gin-gonic/gin"),
    ("pubspec.yaml", "name: shop\ndependencies:\n  flutter:\n    sdk: flutter\n  dio: ^5.0.0\ndev_dependencies:\n  test: any\n",
     "pub:shop", "pub:dio"),
]


@pytest.mark.parametrize("name,text,provides,uses", MANIFESTS)
def test_manifests(name, text, provides, uses):
    result = parsers.parse(SourceFile("s", name, language_of(name), text, "h"))
    assert result.error is None
    assert result.provides == ([provides] if provides else [])
    assert uses in result.uses and result.sections[0].kind == "package"


def test_build_file_passwords_are_masked(repo, stack):
    from conftest import write

    write(repo, {
        "build.gradle": 'repositories { maven { credentials { username = "bob"; password = "hunter2" } } }\n',
        "pom.xml": "<project><servers><password>hunter3</password></servers></project>",
        "A.java": "class A {}", "x_test.go": "package x\n", "m.g.dart": "class Gen {}",
    })
    source = stack[0].sources["app"]
    assert "hunter" not in source.read("build.gradle", 1, 5) + source.read("pom.xml", 1, 5)
    assert "m.g.dart" not in {f.path for f in source.files()}


def test_xml_with_a_doctype_is_refused():
    bad = '<!DOCTYPE p [<!ENTITY a "x">]><project/>'
    assert parsers.parse(SourceFile("s", "pom.xml", "manifest", bad, "h")).error


def test_java_test_folder_is_the_same_package():
    _, _, calls, _ = build({
        "src/main/java/com/a/Owner.java": "package com.a; public class Owner { void rename() {} }",
        "src/test/java/com/a/OwnerTest.java": "package com.a; class OwnerTest { void t() { Owner o = new Owner(); o.rename(); } }",
    })
    assert {(c[1], c[2]) for c in calls} == {("Owner.java:Owner", "exact"), ("Owner.java:Owner.rename", "exact")}


def test_inherited_methods_are_followed():
    _, _, calls, _ = build({
        "com/a/Base.java": "package com.a; public class Base { boolean isNew() { return true; } }",
        "com/a/Named.java": "package com.a; public class Named extends Base { String name() { return null; } }",
        "com/a/Pet.java": "package com.a; public class Pet extends Named { void check() { isNew(); } }",
        "com/b/Use.java": "package com.b; import com.a.Pet; class Use { void f(Pet p) { p.name(); p.isNew(); } }",
        "lib/base.dart": "class Base {\n  void save() {}\n}\n",
        "lib/item.dart": "import 'base.dart';\nclass Item extends Base {\n  void go() { save(); this.save(); }\n}\n",
    })
    assert {("Pet.java:Pet.check", "Base.java:Base.isNew", "exact"),
            ("Use.java:Use.f", "Named.java:Named.name", "exact"),
            ("Use.java:Use.f", "Base.java:Base.isNew", "exact"),
            ("item.dart:Item.go", "base.dart:Base.save", "exact")} <= calls


def test_library_like_calls_and_test_helpers_are_not_guessed():
    _, _, calls, _ = build({
        "lib/theme.dart": "class Theme {\n  Theme copyWith() => this;\n  void close() {}\n  void shareBooking() {}\n}\n",
        "lib/client.dart": "class Client {\n  void f() {\n    final c = make();\n    c.close();\n    state.copyWith();\n    c.onlyInTests();\n    c.shareBooking();\n  }\n}\n",
        "test/fake.dart": "class Fake {\n  void onlyInTests() {}\n}\n",
    })
    assert {(c[1], c[2]) for c in calls} == {("theme.dart:Theme.shareBooking", "likely")}


def test_bare_call_never_guesses_a_method_of_another_class():
    _, _, calls, _ = build({
        "lib/loc.dart": "class Loc {\n  String when(d) => '';\n}\n",
        "lib/mocks.dart": "class Mocks {\n  void f() {\n    when(1);\n  }\n}\n",
    })
    assert calls == set()
