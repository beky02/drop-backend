"""B13e criterion 5: B13d's selection (main's tools/selection.py) against B13e's, on the same tree and diffs."""
import importlib.util
import json
import pickle
import sys
import time
from pathlib import Path

from tools import selection as s

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location("selection_b13d", HERE / "selection_b13d.py")
old = importlib.util.module_from_spec(spec)
sys.modules["selection_b13d"] = old
spec.loader.exec_module(old)

cache = HERE / "tree.pickle"
if cache.exists() and "--reload" not in sys.argv:
    tree = pickle.loads(cache.read_bytes())
else:
    t = time.monotonic()
    tree = s.load_tree()
    cache.write_bytes(pickle.dumps(tree))
    print(f"load_tree {time.monotonic() - t:.0f} s", flush=True)
TOTAL = sum(tree.slow.values())
FILES = len(tree.slow)


def count(sel):
    if sel.full:
        return FILES, TOTAL
    return len(sel.files), sum(tree.slow.get(f, 0) for f in sel.files)


def show(label, changed, added, edits):
    t = time.monotonic()
    a = old.select(changed, tree, added=added)
    b = s.select(changed, tree, added=added, edits=edits)
    took = time.monotonic() - t
    fa, ta = count(a)
    fb, tb = count(b)
    print(f"\n## {label}\n{len(changed)} changed paths; B13d: {fa} files, {ta} tests; B13e: {fb} files, {tb} tests "
          f"(of {FILES} files, {TOTAL} tests); {took:.1f} s for both")
    if a.full or b.full:
        print("  full because:", *(a.full or b.full)[:3], sep="\n    ")
    changed_slow = [p for p in changed if p in tree.slow]
    lost_floor = [p for p in changed_slow if p not in b.files and not b.full]
    print(f"  changed slow test files: {len(changed_slow)}; dropped by B13e: {lost_floor or 'none'}")
    dropped = sorted(set(a.files) - set(b.files)) if not (a.full or b.full) else []
    added_files = sorted(set(b.files) - set(a.files)) if not (a.full or b.full) else []
    print(f"  dropped: {len(dropped)} files ({sum(tree.slow[f] for f in dropped)} tests); "
          f"added: {len(added_files)} files ({sum(tree.slow[f] for f in added_files)} tests)")
    graph = s.symbol_graph(tree)
    carriers = {s.module_of(p) for p in edits}
    for f in dropped:
        why = [w for w in a.files[f]]
        uses = sorted({s._label(sym) for sym, _ in graph.uses(f) if sym[0] in carriers})
        print(f"    - {f} [{tree.slow[f]}]: B13d: {why[0]}" + (f" (+{len(why) - 1})" if len(why) > 1 else ""))
        print(f"        uses of the changed files: {', '.join(uses) or 'none'}")
    for f in added_files:
        print(f"    + {f} [{tree.slow[f]}]: {b.files[f][0]}")
    return a, b


def replay(label, diff):
    changed = s.changed_paths(diff=diff)
    added = s.added_paths(diff=diff)
    edits = s.edits_of(changed, diff=diff)
    carriers = sorted(edits)
    print(f"\n# {label}: {diff}; carriers changed: {', '.join(carriers) or 'none'}")
    for path, edit in sorted(edits.items()):
        names, why = s.changed_symbols(s.module_of(path), edit)
        print(f"  {path}: " + (why if names is None else ", ".join(sorted(names)) or "no code change"))
    return show(label, changed, added, edits)


def one_symbol(path, old_text, new_text, label):
    after = tree.sources[path]
    assert after.count(new_text) >= 1, (path, new_text)
    before = after.replace(new_text, old_text, 1)
    edits = {path: s.Edit(before=before, after=after)}
    names, why = s.changed_symbols(s.module_of(path), edits[path])
    print(f"\n# one symbol: {label}: changed {sorted(names) if names is not None else why}")
    return show(label, [path], [], edits)


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else "all"
    if what in ("all", "b18a"):
        replay("B18a (paid bids only)", "afb6d7c^1..afb6d7c")
    if what in ("all", "b16"):
        replay("B16 (phone login, part 1)", "f42f3b7^1..f42f3b7")


def reach_table(paths):
    """Per carrier: the file-wide reach (B13d) and each top-level symbol's (B13e), in slow tests."""
    graph = s.symbol_graph(tree)
    print("\n# per-symbol reach (slow test files / tests); file-wide = B13d's rule for any change to the file")
    for path in paths:
        module = s.module_of(path)
        whole = old.select([path], tree)
        wf, wt = count(whole)
        rows = []
        for name in sorted(graph.modules[module].code):
            if name in graph.modules[module].imports:
                continue
            found = s.symbol_reasons({module: frozenset({name})}, tree)
            rows.append((sum(tree.slow.get(f, 0) for f in found if f in tree.slow), len([f for f in found if f in tree.slow]), name))
        rows.sort(reverse=True)
        tests = [r[0] for r in rows]
        median = sorted(tests)[len(tests) // 2] if tests else 0
        print(f"\n{path}: file-wide {wf} files, {wt} tests; {len(rows)} symbols; per symbol: max {tests[0] if tests else 0}, "
              f"median {median}, zero for {sum(1 for t in tests if t == 0)}")
        for t, f, name in rows[:6]:
            print(f"    {name}: {f} files, {t} tests")
        print("    …")
        for t, f, name in rows[-3:]:
            print(f"    {name}: {f} files, {t} tests")


if __name__ == "__main__":
    if what in ("all", "table"):
        reach_table(["tests/_db.py", "tests/_api.py", "tests/_bidders.py", "tools/dev_flags.py", "tests/_payments.py",
                     "tests/_drops.py", "tests/_keys.py"])
    if what in ("all", "one"):
        one_symbol(
            "tools/dev_flags.py",
            'raise ValueError(f"unknown flag: {sorted(unknown)}")',
            'raise ValueError(f"unknown flags: {sorted(unknown)}")',
            "tools/dev_flags.py set_flags (criterion 2)",
        )
        one_symbol(
            "tests/_bidders.py",
            '"INSERT INTO registrations (drop_id, user_id, registered_at) VALUES (:d, :u, :at) "',
            '"INSERT INTO registrations (drop_id, user_id, registered_at) VALUES (:d, :u, :at)"',
            "tests/_bidders.py register",
        )
        one_symbol(
            "tests/_api.py",
            "async def stop_api(rig: ApiRig, lifespan: Any) -> None:\n    pass\n",
            "async def stop_api(rig: ApiRig, lifespan: Any) -> None:\n",
            "tests/_api.py stop_api",
        )
        one_symbol(
            "tests/_db.py",
            '    "users",\n    "extra",\n)',
            '    "users",\n)',
            "tests/_db.py DATA_TABLES, one line (B13f changes this one)",
        )
