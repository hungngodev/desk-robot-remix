"""Offline metadata-only discrimination check. Reads blind packs, never keys.

The body-visible signature excludes all message content. Total body size is
reported separately, because evidence text naturally changes semantic length.
The padding canary is artificial, not a defect in the real capture.
"""
import json
import random
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path


def canonical(o):
    return json.dumps(o, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def metadata(raw):
    body = json.loads(raw)
    # Retain only message framing, not actual dialogue, evidence, or tool arguments.
    frame = {
        **{k: v for k, v in body.items() if k != "messages"},
        "messages": [
            {"role": m.get("role"), "keys": sorted(m)} for m in body["messages"]
        ],
    }
    # This counts only leading/trailing padding, not differences in semantic text.
    outer_padding = len(raw.encode()) - len(raw.strip().encode())
    return sha256(canonical(frame)).hexdigest(), len(canonical(frame)), outer_padding


def body_group(raw):
    return sha256(canonical(json.loads(raw))).hexdigest()


def inspect(path):
    rows = json.loads(path.read_text())
    assert all(set(r) == {"id", "body"} for r in rows)
    raw = [r["body"] for r in rows]
    meta = [metadata(b) for b in raw]
    groups = [body_group(b) for b in raw]
    n = len(rows)
    outer_ids = [r["id"] for r in rows]
    # Full ID/order is never sent with the request. If an evaluator sees a
    # labeled first half, the public mirrored order can identify exact repeats.
    mirrors = sum(groups[i] == groups[-i - 1] for i in range(n // 2))
    print(path.name, {
        "presentations": n,
        "decoded_body_groups": len(set(groups)),
        "body_external_metadata_groups": len(set(meta)),
        "outer_id_lengths": len({len(x.encode()) for x in outer_ids}),
        "sequential_outer_ids": outer_ids == [f"case-{i:03}" for i in range(n)],
        "mirror_matches": mirrors,
        "mirror_pairs": n // 2,
        "full_body_byte_lengths": len({len(x.encode()) for x in raw}),
    })
    if path.name == "factorial.blind.json":
        # Distinct decision points: the follow-up has an actual tool exchange.
        # Keep the scoring key out of this check; require both balanced stages.
        first = ("system", "user")
        after = (*first, "assistant", "tool")
        roles = [tuple(m["role"] for m in json.loads(b)["messages"]) for b in raw]
        assert n and n % 2 == 0 and Counter(roles) == {first: n // 2, after: n // 2}
        for stage in (first, after):
            signatures = {m for r, m in zip(roles, meta, strict=True) if r == stage}
            assert len(signatures) == 1, f"Incidental metadata varies within {stage}"
    else:
        assert len(set(meta)) == 1, "Incidental metadata varies; investigate evidence independently"
    assert len({len(x.encode()) for x in outer_ids}) == 1
    return raw[0]


def score(train, test):
    # Lookup only body-external metadata. Tie/unseen defaults to label zero.
    seen = {}
    for raw, y in train:
        seen.setdefault(metadata(raw), Counter())[y] += 1

    def predict(raw):
        counts = seen.get(metadata(raw), {})
        return int(counts.get(1, 0) > counts.get(0, 0))

    return sum(predict(raw) == y for raw, y in test), len(test)


def paired_canary(raw):
    # Both labels use the same exact decoded request, so any discrimination
    # must come from JSON framing. Canary adds trailing whitespace; the paired
    # control keeps the framing identical. Train/test order independently shuffled.
    rng = random.Random(876)
    labels = [0, 1] * 8
    alternate = labels.copy()
    rng.shuffle(labels)
    rng.shuffle(alternate)
    results = {}
    for name, padded in (("canary", True), ("control", False)):
        def cases(order, padded=padded):
            return [(raw + (" " if padded and y else ""), y) for y in order]

        train, test = cases(labels), cases(alternate)
        assert len({body_group(b) for b, _ in train + test}) == 1
        results[name] = score(train, test)
        assert len({metadata(b) for b, _ in train + test}) == (2 if padded else 1)
    assert results == {"canary": (16, 16), "control": (8, 16)}, results
    print("paired metadata-only canary", results)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    files = sorted(Path(sys.argv[1]).glob("*.blind.json"))
    assert files, "No blind packs"
    example = [inspect(path) for path in files][0]
    paired_canary(example)
