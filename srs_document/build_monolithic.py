"""
build_monolithic.py — Generate main_monolithic.tex from main.tex and diagrams/.

main.tex is the source of truth. This inlines every \\input{diagrams/...} so the
single-file version (for a one-file Overleaf upload) can never drift from it,
then runs static checks that catch the usual compile breakers without a TeX
installation: unbalanced braces, unmatched \\begin/\\end, references without a
label, and duplicate labels.

    python srs_document/build_monolithic.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "main.tex"
OUT = HERE / "main_monolithic.tex"
INPUT = re.compile(r"^\\input\{(diagrams/[^}]+)\}\s*$", re.M)


def inline(text: str) -> str:
    def repl(m: re.Match) -> str:
        body = (HERE / m.group(1)).read_text(encoding="utf-8")
        return f"% ---- inlined from {m.group(1)} ----\n{body.rstrip()}\n"
    return INPUT.sub(repl, text)


def strip_comments(text: str) -> str:
    return re.sub(r"(?<!\\)%.*", "", text)


def check(name: str, text: str) -> list[str]:
    errs = []
    body = strip_comments(text)
    # Braces, ignoring escaped \{ \}
    depth = 0
    for i, line in enumerate(body.splitlines(), 1):
        for m in re.finditer(r"(?<!\\)[{}]", line):
            depth += 1 if m.group() == "{" else -1
            if depth < 0:
                errs.append(f"{name}:{i}: unmatched closing brace")
                depth = 0
    if depth:
        errs.append(f"{name}: {depth} unclosed brace(s)")
    # Environments
    stack = []
    for m in re.finditer(r"\\(begin|end)\{([^}]+)\}", body):
        kind, env = m.groups()
        line = body.count("\n", 0, m.start()) + 1
        if kind == "begin":
            stack.append((env, line))
        elif not stack or stack[-1][0] != env:
            errs.append(f"{name}:{line}: \\end{{{env}}} does not match "
                        f"{stack[-1] if stack else 'nothing open'}")
        else:
            stack.pop()
    errs += [f"{name}:{ln}: \\begin{{{env}}} never closed" for env, ln in stack]
    return errs


def main() -> int:
    main_tex = SRC.read_text(encoding="utf-8")
    mono = inline(main_tex)
    errs = check("main.tex", main_tex)
    for p in sorted((HERE / "diagrams").glob("*.tex")):
        errs += check(f"diagrams/{p.name}", p.read_text(encoding="utf-8"))
    body = strip_comments(mono)
    labels = re.findall(r"\\label\{([^}]+)\}", body)
    refs = set(re.findall(r"\\ref\{([^}]+)\}", body))
    errs += [f"duplicate label: {l}" for l in sorted({l for l in labels if labels.count(l) > 1})]
    errs += [f"\\ref{{{r}}} has no matching \\label" for r in sorted(refs - set(labels))]
    if INPUT.search(mono):
        errs.append("unresolved \\input left in monolithic output")
    if errs:
        print("\n".join(errs))
        return 1
    header = ("% GENERATED FILE -- do not edit. Source: main.tex + diagrams/; "
              "regenerate with build_monolithic.py\n")
    OUT.write_text(header + mono, encoding="utf-8")
    print(f"wrote {OUT.name}: {len(mono.splitlines())} lines, {len(labels)} labels, "
          f"{len(refs)} refs, all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
