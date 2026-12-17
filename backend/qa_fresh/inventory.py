"""Pass the UTF-8 QA response JSONL trace; prints names, not synthetic response payloads."""
from collections import defaultdict
import ast
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
VERBS={"get","post","put","patch","delete","api_route"}
ROUTERS={"api_router","max_router","app"}
METHODS={}
HANDLERS=[]
for filename in ("api_router.py","main.py","max_router.py","handlers/main_bot.py","handlers/user_bot.py"):
    tree=ast.parse((ROOT/filename).read_text(encoding="utf-8-sig"))
    for entry in ast.walk(tree):
        if not isinstance(entry,ast.AsyncFunctionDef):
            continue
        for d in entry.decorator_list:
            if not isinstance(d,ast.Call) or not isinstance(d.func,ast.Attribute) or not isinstance(d.func.value,ast.Name):
                continue
            if d.func.value.id in ROUTERS and d.func.attr in VERBS and d.args and isinstance(d.args[0],ast.Constant):
                path=d.args[0].value
                options=[d.func.attr.upper()] if d.func.attr!="api_route" else next(
                    ast.literal_eval(x.value) for x in d.keywords if x.arg=="methods"
                )
                for m in options:
                    expr=re.escape(path)
                    for param in re.findall(r"\{[^}]+\}",path):
                        expr=expr.replace(re.escape(param), r"[^/]+")
                    METHODS[(m,path)] = re.compile(expr)
            elif d.func.value.id in {"user_bot_router","main_bot_router"}:
                HANDLERS.append((filename,entry.lineno,entry.name))
seen=defaultdict(set)
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    r=json.loads(line)
    matches=[(m,p) for (m,p),pattern in METHODS.items() if r["method"]==m and pattern.fullmatch(r["route"])]
    if not matches:
        continue
    chosen=next((key for key in matches if key[1]==r["route"]),matches[0])
    tag="inventory" if "test_anonymous_route_boundary_inventory" in r["test"] else "scenario"
    seen[chosen].add((r["status"],tag))
classified=defaultdict(int)
lines=[]
for key in sorted(METHODS):
    tags=seen[key]
    if any(200<=status<300 and tag=="scenario" for status,tag in tags):
        coverage="scenario success"
    elif any(tag=="scenario" for _,tag in tags):
        coverage="scenario negative only"
    elif any(status in (401,403) for status,_ in tags):
        coverage="anonymous denial only"
    elif tags:
        coverage="shape/opaque 404 only"
    else:
        coverage="not exercised"
    classified[coverage]+=1
    codes=",".join(str(code) for code in sorted({code for code,_ in tags}))
    lines.append(f"| {key[0]} | {chr(96)}{key[1]}{chr(96)} | {coverage} | {codes} |")
print(f"{len(METHODS)} HTTP method/path combinations; {len(set(HANDLERS))} decorated handlers")
print(dict(classified))
print("\n| HTTP | Route | Evidence | HTTP statuses |\n|---|---|---|---|")
print("\n".join(lines))
print("\n## Handler inventory")
for file,line,name in sorted(set(HANDLERS)):
    print(f"- {file}:{line} {name}")