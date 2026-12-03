#!/usr/bin/env python3
"""静态自检：抓「引用了但没定义」这类静默失败。

教训来源：多次脚本替换锚点没对上、静默返回原串，导致函数/变量定义缺失，
而宽 except 把 AttributeError 吞成静默失败（_finale_round / _renew_cookie / artViewMode）。

用法：python3 scripts/selfcheck.py
退出码非 0 表示发现问题。
"""
import ast
import collections
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PKG = ROOT / "mp_hawk"
DIST = ROOT / "frontend" / "dist" / "index.html"
HTML = DIST if DIST.exists() else ROOT / "web" / "index.html"  # 优先 Vue dist，未构建回退旧 SPA

problems: list[str] = []


def targets_of(stmt):
    if isinstance(stmt, ast.Assign):
        return stmt.targets
    if isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
        return [stmt.target]
    return []


def check_backend():
    mods = {f.stem: ast.parse(f.read_text(encoding="utf-8")) for f in PKG.glob("*.py")}

    # 1) 类内 self.xxx 必须有定义（方法 / __init__ 赋值 / 类属性）
    for name, tree in mods.items():
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            defined = set()
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    defined.add(item.name)
                    for sub in ast.walk(item):
                        for t in targets_of(sub):
                            if (isinstance(t, ast.Attribute)
                                    and isinstance(t.value, ast.Name)
                                    and t.value.id == "self"):
                                defined.add(t.attr)
                else:
                    for t in targets_of(item):
                        if isinstance(t, ast.Name):
                            defined.add(t.id)
                        elif (isinstance(t, ast.Attribute)
                              and isinstance(t.value, ast.Name)
                              and t.value.id == "self"):
                            defined.add(t.attr)
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Attribute)
                        and isinstance(sub.value, ast.Name)
                        and sub.value.id == "self"
                        and sub.attr not in defined):
                    problems.append(f"{name}.py:{sub.lineno} self.{sub.attr} 未定义")

    # 2) 重复路由 / 重复函数（后定义静默覆盖前者）
    app_src = (PKG / "app.py").read_text(encoding="utf-8")
    routes = re.findall(r'@app\.(get|post|put|delete)\("([^"]+)"', app_src)
    for (meth, path), cnt in collections.Counter(routes).items():
        if cnt > 1:
            problems.append(f"app.py 路由重复 {meth.upper()} {path} ×{cnt}")
    for fname, tree in mods.items():
        names = collections.Counter(
            n.name for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
        for k, v in names.items():
            if v > 1:
                problems.append(f"{fname}.py 函数重复定义 {k} ×{v}")
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                mnames = collections.Counter(
                    n.name for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
                for k, v in mnames.items():
                    if v > 1:
                        problems.append(f"{fname}.py {node.name}.{k} 方法重复 ×{v}")

    # 3) 前端调用的 API 路径必须有后端路由
    html = HTML.read_text(encoding="utf-8")
    paths = set(re.findall(r"api\(['\"`]([^'\"`]+)['\"`]", html))
    route_paths = [p for _, p in routes]

    def matches(p: str) -> bool:
        p = re.sub(r"\$\{[^}]+\}", "{x}", p)
        p = re.sub(r"[?#].*$", "", p).rstrip("/") or "/"
        return any(re.fullmatch(re.sub(r"\{[^}]+\}", r"[^/]+", rp), p) for rp in route_paths)

    for p in sorted(paths):
        if not matches(p):
            problems.append(f"前端调用无对应后端路由: {p}")


def check_frontend():
    html = HTML.read_text(encoding="utf-8")
    js = html[html.find("<script>") + 8:html.rfind("</script>")]

    declared = set(re.findall(r"function\s+([A-Za-z_$][\w$]*)", js))
    for m in re.finditer(r"\b(?:let|const|var)\s+([^;=\n]+)", js):
        for part in m.group(1).split(","):
            nm = part.strip().split("=")[0].strip()
            if re.fullmatch(r"[A-Za-z_$][\w$]*", nm):
                declared.add(nm)

    # 内联事件里引用的函数必须存在（Vue dist 无内联事件，此段自动跳过）
    for attr in re.findall(r'on\w+="([^"]*)"', html):
        for fn in re.findall(r"\b([A-Za-z_$][\w$]*)\s*\(", attr):
            if fn in {"this", "event", "open", "remove", "stopPropagation", "preventDefault",
                      "if", "for", "while", "switch", "return", "typeof",
                      "function", "alert", "confirm", "location", "history",
                      "setTimeout", "clearTimeout", "setInterval", "clearInterval", "parseInt", "parseFloat", "encodeURIComponent", "decodeURIComponent", "JSON"}:
                continue
            if fn not in declared:
                problems.append(f"内联事件引用未定义函数: {fn}")

    # class 必须有 CSS 定义（bf-cb 仅作选择器用，白名单）
    style = html[html.find("<style>") + 7:html.find("</style>")]
    css_classes = set(re.findall(r"\.([A-Za-z][\w-]*)", style))
    used = set()
    for m in re.finditer(r'class="([^"$]*)(")', html):
        used |= {c for c in m.group(1).split() if c and not c.startswith("$")}
    for c in sorted(used - css_classes - {"bf-cb"}):
        problems.append(f"class 无 CSS 定义: {c}")


def main() -> int:
    check_backend()
    check_frontend()
    if problems:
        print(f"✗ 发现 {len(problems)} 个问题：")
        for p in sorted(set(problems)):
            print("  -", p)
        return 1
    print("✓ 自检通过：无缺失定义 / 重复路由 / 无对应接口")
    return 0


if __name__ == "__main__":
    sys.exit(main())
