"""Run: python compare_repair.py NEW_OUTPUT FULL_CANDIDATE_SHA SET [SET ...].

Use the locked Lab Python and a repository containing the complete commits.
This deliberately refuses changed tests/locks or merge commits. Exit 1 for
any candidate failures, even if other failures were repaired. An all-green
pair alone cannot establish that a repair changed anything.
"""
import hashlib
import sys
from pathlib import Path

from replay_baseline import SETS, git, run_sets

# Ordered node IDs per pinned donor group, not expected pass/fail results.
GROUP_IDS = [
    "346a0b8d2627752199c82eca9f4179dec60113188d0f1247c01f74f89f8ac83b",
    "e13cac0653d4675c78008c620d6e865e2be8a39505b8b0b90cb1bdd256993a22",
    "719c88dda253006aa8387fd06f3a9eae3a976663afe398c5007f0faf678554da",
    "42981c7713a85034a73f37ae82eb42b41b56aea0441ac39d094d913dcb87462a",
    "f68100a24a6e49714c7066e9a8fea668d00d06463eaa5c01d47961861078a28a",
    "303ad01c8bcd14732cceeb6ee05d10e6d2eb98ea165cb894ea49035974140344",
    "510d24134b037bb3d69a16b47120af8cc33fa9f263f7cc423509ab89a7b439a0",
    "cea76eca3fd92520abb0518a60fb61b18b805e8794aaaf8ccd619230585d9c45",
]


def compare(out, candidate, groups):
    if not groups or not set(groups) <= set(range(1, len(SETS) + 1)):
        raise SystemExit("Select one or more group numbers from 1 to 8")
    if len(candidate) != 40 or any(c not in "0123456789abcdef" for c in candidate):
        raise SystemExit("A full lowercase commit SHA is required")
    parents = git("show", "-s", "--format=%P", candidate).decode().split()
    if len(parents) != 1:
        raise SystemExit("Need exactly one actual parent; check for shallow history or a merge")
    parent = parents[0]
    inputs = ["code/tests", "code/pyproject.toml", "code/uv.lock", "code/upstream-lock.json"]
    if git("diff", "--name-only", parent, candidate, "--", *inputs):
        raise SystemExit("Tests or environment changed: isolate these before overlaying donors")
    out.mkdir(exist_ok=False)
    print("parent", parent, "candidate", candidate, "groups", sorted(groups), flush=True)
    old = run_sets(parent, out / "parent", groups)
    for i in groups:
        rows = (out / "parent" / f"{i}.collect").read_text().splitlines()
        prefix = f"tests/{SETS[i - 1][0]}::"
        names = "\n".join(row for row in rows if row.startswith(prefix))
        if hashlib.sha256(names.encode()).hexdigest() != GROUP_IDS[i - 1]:
            raise SystemExit(f"Group {i} differs from frozen collection")
    new = run_sets(candidate, out / "candidate", groups)
    if not old or list(old) != list(new):
        raise SystemExit("Different collection: no valid comparison")
    for node in old:
        if old[node] != new[node]:
            print(old[node], "->", new[node], node)
    print("failures (parent, candidate):", list(old.values()).count("FAIL"),
          list(new.values()).count("FAIL"), "of", len(new))
    return int("FAIL" in new.values())


if __name__ == "__main__":
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    raise SystemExit(compare(Path(sys.argv[1]).resolve(), sys.argv[2],
                             {int(x) for x in sys.argv[3:]}))
