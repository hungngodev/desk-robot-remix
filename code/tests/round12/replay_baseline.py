"""Run from a repository with the pinned commits, using locked dev+lab Python 3.11."""

import csv
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = "d38096cc279665b5fb2019cc87660a3e2575c609"
SETS = [
    ("test_virtual_spatial_startup.py", "3417ef215f941828cb51f3fe2497265804d7f639",
     "approach_event_after_reopen or replayed_approach_during_new_job"),
    ("test_project_week.py", "53923aeb0c4e6aa8d9c602c9c33b1d3dae04016f",
     "rediscovered_project_keeps_owner_revision"),
    ("test_project_week.py", "968c3fc827723f7c1b17be799e1d03a8637676bb",
     "project_selects_one_observed_subject_from_a_survey or "
     "first_project_outcome_includes_sibling_recall or equal_revision_history_forks"),
    ("test_project_brain_tool_outcome.py", "968c3fc827723f7c1b17be799e1d03a8637676bb",
     "new_project_origin_must_exist"),
    ("test_bridge_timer_answer.py", "c9b4df76bd18c10e6b62149ef12e4a9a784a1719",
     "timer_question_channel or timer_question_through_routes"),
    ("test_investigation_order.py", "fa7331dac5b114b34bc77a9b98c585e4aa538012",
     "private_edit_after_look"),
    ("test_project_week.py", "c9ef80648322442934f6f890b7612ce1ba0c6e66",
     "delivery_claim_needs_an_actual_effect or approach_dispatch_is_not_arrival"),
    ("test_project_week.py", "c9ef80648322442934f6f890b7612ce1ba0c6e66",
     "desk_claims_are_independent_of_tool_batching"),
]
EXPECTED = {
    "test_approach_event_after_reopen[regrant-retry]",
    "test_replayed_approach_during_new_job[retry]",
    "test_rediscovered_project_keeps_owner_revision[hidden-corrected]",
    "test_rediscovered_project_keeps_owner_revision[visible-quiet]",
    "test_first_project_outcome_includes_sibling_recall[True]",
    "test_new_project_origin_must_exist_for_pet_but_existing_project_outlives_idea[changed-proposal]",
    "test_timer_question_channel[bridge-answer]",
    "test_timer_question_through_routes[bridge-answer]",
    "test_timer_question_through_routes[bridge-promise]",
    "test_private_edit_after_look[express-last]",
    "test_private_edit_after_look[inspect-last]",
    "test_private_edit_after_look[matched-last]",
    "test_delivery_claim_needs_an_actual_effect[delivered]",
    "test_delivery_claim_needs_an_actual_effect[brought]",
    "test_delivery_claim_needs_an_actual_effect[refused-delivery]",
    "test_approach_dispatch_is_not_arrival[at-mug-queued]",
    "test_approach_dispatch_is_not_arrival[at-mug-refused]",
    "test_desk_claims_are_independent_of_tool_batching[batches18-I see a blue key now.-True-False]",
    "test_desk_claims_are_independent_of_tool_batching[batches18-I see a blue key now.-True-True]",
}


def git(*args):
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output(["git", *args], env=env)


def check_sources():
    code = Path.cwd().resolve()
    for name, module in tuple(sys.modules.items()):
        if name.startswith(("desk_robot.", "test_")) or name in {"desk_robot", "conftest"}:
            source = getattr(module, "__file__", None)
            if source and not Path(source).resolve().is_relative_to(code):
                import pytest

                pytest.exit(f"Import outside isolated checkout: {name}", returncode=4)


def pytest_collection_finish(session):
    check_sources()


def pytest_sessionfinish(session, exitstatus):
    if exitstatus in (0, 1):
        check_sources()


def run_sets(base, out, groups):
    if sys.version_info[:2] != (3, 11) or not __debug__:
        raise SystemExit("Use the locked Python 3.11 Lab environment with assertions on")
    results = {}
    out.mkdir(exist_ok=False)
    seen = set()
    counts = (6, 8, 15, 5, 8, 8, 11, 66)
    with (out / "cases.tsv").open("w") as fp:
        writer = csv.writer(fp, delimiter="\t")
        writer.writerow(["set", "base", "donor", "node", "result", "first_error"])
        for i, (name, sha, expr) in enumerate(SETS, 1):
            if i not in groups:
                continue
            with tempfile.TemporaryDirectory() as root:
                subprocess.run(["tar", "-xf", "-", "-C", root], check=True,
                               input=git("archive", base))
                code = Path(root) / "code"
                path = "tests/" + name
                (code / path).write_bytes(git("show", sha + ":code/" + path))
                home = Path(root) / "home"
                home.mkdir()
                env = dict(PATH=os.environ["PATH"], HOME=str(home), TMPDIR=str(home),
                           PYTHONPATH=os.pathsep.join(str(code / p) for p in
                                                     [".", "laptop/src", "tests", "scripts",
                                                      Path(__file__).resolve().parent]),
                           PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                           MUJOCO_GL="egl", LIBGL_ALWAYS_SOFTWARE="1")
                args = [sys.executable, "-m", "pytest", "-p", "pytest_asyncio.plugin",
                        "-p", "no:cacheprovider", "-p", "replay_baseline", path, "-k", expr]
                def run(label, *flags, args=args, code=code, env=env, i=i):
                    p = subprocess.run(args + list(flags), cwd=code, env=env, text=True,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                       timeout=300)
                    (out / f"{i}.{label}").write_text(p.stdout)
                    if p.returncode not in ((0,) if label == "collect" else (0, 1)):
                        raise RuntimeError(p.stdout[-900:])
                    return p.stdout
                listing = run("collect", "--collect-only", "-q")
                nodes = [n for n in listing.splitlines() if n.startswith(path + '::')]
                assert len(nodes) == counts[i - 1], (i, len(nodes))
                xml = out / f"{i}.xml"
                run("run", "-vv", "--tb=short", "--junitxml", str(xml))
                cases = list(ET.parse(xml).iter("testcase"))
                assert nodes and nodes == [path + "::" + t.get("name") for t in cases]
                assert not seen.intersection(nodes) and len(nodes) == len(set(nodes))
                seen.update(nodes)
                for node, case in zip(nodes, cases, strict=True):
                    assert case.find("error") is None and case.find("skipped") is None
                    fail = case.find("failure")
                    results[node] = "PASS" if fail is None else "FAIL"
                    writer.writerow([i, base, sha, node, results[node],
                                     "" if fail is None else fail.get("message").splitlines()[0]])
                fp.flush()
                print(i, len(nodes), sum(t.find("failure") is not None for t in cases), flush=True)
    return results


def main():
    results = run_sets(BASE, Path(sys.argv[1]).resolve(), range(1, len(SETS) + 1))
    failures = {node.split("::", 1)[1] for node, result in results.items() if result == "FAIL"}
    print("failure ID delta:", sorted(EXPECTED ^ failures))
    assert len(results) == 127 and failures == EXPECTED
    print("Reproduced the expected red baseline; not a product pass.")


if __name__ == "__main__":
    main()

