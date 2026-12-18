import time
from dataclasses import replace

import pytest
from desk_robot.memory import CameraProvenance, MemoryStore
from desk_robot.spatial_memory import SpatialEvidence, SpatialMemory


def evidence(observed_at):
    return SpatialEvidence(
        object_key="flat_key", observed_at=observed_at,
        body_boot=7, origin_id="odom-1", pose_seq=10,
        pose_sample_us=800_000, camera_boot=11,
        camera_seq=4, camera_complete_us=900_000,
        calibration_id="cal-a", x_mm=120, y_mm=-40,
        yaw_mrad=100, uncertainty_mm=35,
    )


def remember(db, robot, event, when, *, source=None, witnessed=True,
             identity=(11, 4, 900_000)):
    return db.remember(robot, event, "A key was seen", kind="vision",
                       source_robot=source or robot, witnessed=witnessed,
                       observed_at=when, camera_provenance=(
                           CameraProvenance(when, when + 0.01, identity)
                           if identity is not None else None))


def test_spatial_insert_restart_migration_and_forget_are_per_robot(tmp_path):
    root = tmp_path / "private"
    db = MemoryStore(root, ["robot-01", "robot-02"])
    spatial = SpatialMemory(db)
    when = time.time() - 1
    assert spatial.last_seen("robot-01", "flat_key", now=time.time()) is None
    assert remember(db, "robot-01", "seen1", when)
    assert spatial.attach("robot-01", "seen1", evidence(when))
    result = spatial.last_seen("robot-01", "flat_key", now=when + 2)
    assert result.event_id == "seen1"
    assert result.evidence.x_mm == 120
    assert result.status == "pending_localization"
    assert spatial.last_seen("robot-02", "flat_key", now=when + 2) is None
    db2 = MemoryStore(root, ["robot-01", "robot-02"])
    spatial2 = SpatialMemory(db2)
    assert spatial2.last_seen("robot-01", "flat_key", now=when + 2).event_id == "seen1"
    assert db2.forget_episode("robot-01", "seen1")
    assert spatial2.last_seen("robot-01", "flat_key", now=when + 2) is None
    assert not spatial2.attach("robot-01", "seen1", evidence(when))
    assert not remember(db2, "robot-01", "seen1", when)


def test_duplicate_frame_and_correction_do_not_rewrite_spatial_evidence(tmp_path):
    db = MemoryStore(tmp_path / "private", ["robot-01"])
    spatial = SpatialMemory(db)
    when = time.time() - 1
    assert remember(db, "robot-01", "first", when)
    assert remember(db, "robot-01", "second", when + 0.001)
    assert spatial.attach("robot-01", "first", evidence(when))
    assert not spatial.attach("robot-01", "first", replace(evidence(when), x_mm=200))
    assert not spatial.attach("robot-01", "second", evidence(when + 0.001))
    assert not spatial.attach(
        "robot-01", "second",
        replace(evidence(when + 0.001), camera_complete_us=900_001),
    )
    # Distinct objects may legitimately be detected in one camera frame.
    assert remember(db, "robot-01", "third", when + 0.002)
    assert spatial.attach(
        "robot-01", "third",
        replace(evidence(when + 0.002), object_key="wrapped_candy"),
    )
    assert spatial.last_seen(
        "robot-01", "wrapped_candy", now=when + 2,
    ).event_id == "third"
    result = spatial.last_seen("robot-01", "flat_key", now=when + 2)
    assert result.event_id == "first"
    assert result.evidence.x_mm == 120


def test_last_seen_invalid_origin_and_expired_are_explicit(tmp_path):
    db = MemoryStore(tmp_path / "private", ["robot-01"])
    spatial = SpatialMemory(db)
    when = time.time() - 1
    assert remember(db, "robot-01", "seen1", when)
    spatial.attach("robot-01", "seen1", evidence(when))
    result = spatial.last_seen("robot-01", "flat_key", now=when + 2,
                               current_origin=(8, "odom-2"))
    assert result.status == "invalid_origin"
    assert spatial.last_seen("robot-01", "flat_key", now=when + 200_000).status == "stale"


@pytest.mark.parametrize("bad", [
    {"object_key": "DROP TABLE memories"},
    {"frame": "map", "anchor_id": "forged-tag"},
    {"x_mm": 1_000_001}, {"uncertainty_mm": 0},
    {"camera_seq": 0}, {"camera_boot": -1},
    {"body_boot": True}, {"pose_seq": True},
    {"observed_at": float("nan")}, {"pose_sample_us": -3},
    {"calibration_id": "../../private"},
])
def test_invalid_spatial_input_rejected_atomically(tmp_path, bad):
    db = MemoryStore(tmp_path / "private", ["robot-01"])
    spatial = SpatialMemory(db)
    when = time.time() - 1
    assert remember(db, "robot-01", "seen1", when)
    with pytest.raises(ValueError):
        spatial.attach("robot-01", "seen1", replace(evidence(when), **bad))
    assert spatial.last_seen("robot-01", "flat_key", now=when + 2) is None


def test_peer_told_episode_cannot_gain_firsthand_spatial_claim(tmp_path):
    db = MemoryStore(tmp_path / "private", ["robot-01", "robot-02"])
    spatial = SpatialMemory(db)
    when = time.time() - 1
    assert remember(db, "robot-01", "told1", when, source="robot-02", witnessed=False)
    with pytest.raises(ValueError, match="firsthand"):
        spatial.attach("robot-01", "told1", evidence(when))


def test_episode_rolling_retention_removes_spatial_sidecar(tmp_path):
    db = MemoryStore(tmp_path / "private", ["robot-01"])
    spatial = SpatialMemory(db)
    when = time.time() - 1000
    assert remember(db, "robot-01", "old", when)
    assert spatial.attach("robot-01", "old", evidence(when))
    for i in range(251):
        assert remember(db, "robot-01", f"event_{i}", when + 10 + i)
    assert spatial.last_seen("robot-01", "flat_key", now=time.time()) is None


def test_human_correction_retires_old_spatial_coordinates(tmp_path):
    db = MemoryStore(tmp_path / "private", ["robot-01"])
    spatial = SpatialMemory(db)
    when = time.time() - 1
    assert remember(db, "robot-01", "seen1", when)
    assert spatial.attach("robot-01", "seen1", evidence(when))
    assert db.correct_episode("robot-01", "seen1", "The key was actually in a drawer")
    assert spatial.last_seen("robot-01", "flat_key", now=time.time()) is None


@pytest.mark.parametrize("identity", [None, (12, 4, 900_000),
                                      (11, 5, 900_000), (11, 4, 900_001)])
def test_attachment_requires_exact_original_camera_receipt(tmp_path, identity):
    db = MemoryStore(tmp_path / "private", ["robot-01"])
    when = time.time() - 1
    assert remember(db, "robot-01", "seen1", when, identity=identity)
    spatial = SpatialMemory(db)
    assert not spatial.attach("robot-01", "seen1", evidence(when))
    assert spatial.last_seen("robot-01", "flat_key", now=time.time()) is None


def test_reserved_or_corrected_episode_cannot_regain_coordinates(tmp_path):
    root = tmp_path / "private"
    db = MemoryStore(root, ["robot-01"])
    when = time.time() - 1
    assert remember(db, "robot-01", "seen1", when)
    spatial = SpatialMemory(db)
    assert spatial.attach("robot-01", "seen1", evidence(when))
    generation = db.reserve_episode_mutation("robot-01", "seen1", "Corrected")
    assert spatial.last_seen("robot-01", "flat_key", now=time.time()) is None
    assert not spatial.attach("robot-01", "seen1", evidence(when))
    assert db.correct_episode("robot-01", "seen1", "Corrected",
                              mutation_generation=generation)
    spatial = SpatialMemory(MemoryStore(root, ["robot-01"]))
    assert not spatial.attach("robot-01", "seen1", evidence(when))
    assert spatial.last_seen("robot-01", "flat_key", now=time.time()) is None


@pytest.mark.parametrize(("frame", "anchor"), [
    ("map", "forged-tag"), ("map", None), ("odom", "forged-tag"),
])
def test_unqualified_persisted_anchor_cannot_hide_pending_observation(
        tmp_path, frame, anchor):
    db = MemoryStore(tmp_path / "private", ["robot-01"])
    spatial = SpatialMemory(db)
    when = time.time() - 1
    assert remember(db, "robot-01", "older", when)
    assert spatial.attach("robot-01", "older", evidence(when))
    newer = replace(evidence(when + 0.5), camera_seq=5,
                    camera_complete_us=950_000)
    assert remember(db, "robot-01", "newer", newer.observed_at,
                    identity=(11, 5, 950_000))
    assert spatial.attach("robot-01", "newer", newer)
    with db._connect("robot-01") as conn:
        conn.execute(
            "UPDATE spatial_observations SET frame=?, anchor_id=? WHERE event_id=?",
            (frame, anchor, "newer"),
        )
    sighting = spatial.last_seen(
        "robot-01", "flat_key", now=when + 0.6,
        current_origin=(7, "odom-1"), current_camera=(11, 5, 950_000),
    )
    assert sighting is not None and sighting.event_id == "older"
    assert sighting.status == "pending_localization"
    with db._connect("robot-01") as conn:
        conn.execute("DELETE FROM spatial_observations WHERE event_id=?", ("older",))
    assert spatial.last_seen("robot-01", "flat_key", now=when + 0.6) is None


def test_plain_odometry_remains_pending_with_current_camera(tmp_path):
    db = MemoryStore(tmp_path / "private", ["robot-01"])
    spatial = SpatialMemory(db)
    when = time.time() - 1
    assert remember(db, "robot-01", "valid", when)
    assert spatial.attach("robot-01", "valid", evidence(when))
    sighting = spatial.last_seen(
        "robot-01", "flat_key", now=when + 0.1,
        current_origin=(7, "odom-1"), current_camera=(11, 4, 900_000),
    )
    assert sighting is not None and sighting.status == "pending_localization"


def test_overlapping_robot_receipt_ids_recover_and_remain_private(tmp_path):
    root = tmp_path / "private"
    robots = ["robot-01", "robot-02"]
    db = MemoryStore(root, robots)
    spatial = SpatialMemory(db)
    when = time.time() - 1
    first = evidence(when)
    second = replace(
        first, origin_id="odom-2", calibration_id="cal-b", x_mm=-80, y_mm=60,
    )
    event = "shared_event_id"
    for robot in robots:
        assert remember(db, robot, event, when)

    assert spatial.attach(robots[0], event, first)
    with pytest.raises(ValueError, match="Unknown robot"):
        spatial.attach("foreign-pet", event, second)
    assert not spatial.attach(
        robots[1], event, replace(second, camera_complete_us=900_001),
    )
    assert spatial.last_seen(robots[1], "flat_key", now=when + 0.1) is None
    assert spatial.attach(robots[1], event, second)

    # Same event and sensor counters are legitimate on different robots.
    # Distinct private local origins are not claims of measured map anchors.
    reopened = MemoryStore(root, robots)
    spatial = SpatialMemory(reopened)
    for robot, expected in zip(robots, (first, second), strict=True):
        sighting = spatial.last_seen(
            robot, "flat_key", now=when + 0.1,
            current_origin=(expected.body_boot, expected.origin_id),
            current_camera=(11, 4, 900_000),
        )
        assert sighting is not None
        assert sighting.event_id == event
        assert sighting.evidence == expected
        assert sighting.status == "pending_localization"
    assert spatial.last_seen(
        robots[1], "flat_key", now=when + 0.1,
        current_origin=(first.body_boot, first.origin_id),
        current_camera=(11, 4, 900_000),
    ).status == "invalid_origin"

    assert reopened.forget_episode(robots[0], event)
    assert not spatial.attach(robots[0], event, first)
    assert not remember(reopened, robots[0], event, when)
    assert spatial.last_seen(robots[0], "flat_key", now=when + 0.1) is None
    remaining = spatial.last_seen(
        robots[1], "flat_key", now=when + 0.1,
        current_origin=(second.body_boot, second.origin_id),
        current_camera=(11, 4, 900_000),
    )
    assert remaining is not None and remaining.evidence == second
    assert remaining.status == "pending_localization"


def test_legacy_pre_spatial_sqlite_migrates_and_reads_back_original_records(tmp_path):
    """Genuine pre-spatial private DB without relay_token or spatial tables upgrades cleanly."""
    import sqlite3
    from contextlib import closing

    root = tmp_path / "legacy_private"
    root.mkdir(mode=0o700, parents=True)
    db_path = root / "robot-01.sqlite3"
    when = time.time() - 5.0
    # Seed the legacy pre-spatial schema (no relay_token, no spatial/provenance tables).
    with closing(sqlite3.connect(db_path)) as legacy, legacy:
        legacy.execute(
            """CREATE TABLE memories (
                 event_id TEXT PRIMARY KEY,
                 source_robot TEXT NOT NULL,
                 witnessed INTEGER NOT NULL CHECK(witnessed IN (0,1)),
                 kind TEXT NOT NULL,
                 summary TEXT NOT NULL,
                 observed_at REAL NOT NULL,
                 confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1)
               )"""
        )
        legacy.execute(
            """INSERT INTO memories
               (event_id, source_robot, witnessed, kind, summary, observed_at, confidence)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ("legacy-evt-1", "robot-01", 1, "vision", "Pre-upgrade desk key note", when, 0.9),
        )
        legacy.commit()
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        legacy.execute("SELECT 1")

    store = MemoryStore(root, ["robot-01"])
    spatial = SpatialMemory(store)
    rows = store.recent("robot-01", limit=10)
    assert any(r.event_id == "legacy-evt-1" and r.summary == "Pre-upgrade desk key note" for r in rows)

    # Reopen and attach spatial evidence to another newly observed episode cleanly.
    reopened = MemoryStore(root, ["robot-01"])
    spatial2 = SpatialMemory(reopened)
    assert any(r.event_id == "legacy-evt-1" for r in reopened.recent("robot-01", limit=10))
    now2 = time.time()
    assert remember(reopened, "robot-01", "post-upgrade-1", now2)
    assert spatial2.attach("robot-01", "post-upgrade-1", evidence(now2))
    assert spatial.last_seen("robot-01", "flat_key", now=now2 + 0.1).event_id == "post-upgrade-1"


def test_forgotten_spatial_episode_cannot_replay_after_wal_restart(tmp_path):
    """Retire one pet's episode across reopened, concurrent SQLite writers."""
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import closing
    from threading import Barrier

    root = tmp_path / "private"
    robots = ["robot-01", "robot-02"]
    store = MemoryStore(root, robots)
    when = time.time() - 1
    old = evidence(when)
    fresh = replace(old, observed_at=when + 0.5, camera_seq=5,
                    camera_complete_us=950_000)
    for robot in robots:
        assert remember(store, robot, "forgotten", when)
        assert SpatialMemory(store).attach(robot, "forgotten", old)

    # Visual recall is metadata-only: never create thumbnails or raw frames.
    expected_files = {f"{robot}.sqlite3" for robot in robots}
    assert {entry.name for entry in root.rglob("*")} == expected_files
    path = root / "robot-01.sqlite3"
    with closing(sqlite3.connect(path)) as reader:
        assert reader.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        reader.execute("BEGIN")
        assert reader.execute(
            "SELECT event_id FROM memories",
        ).fetchone() == ("forgotten",)
        # Keep an older WAL read snapshot alive while deleting and reopening.
        assert store.forget_episode("robot-01", "forgotten")
        reopened = MemoryStore(root, robots)
        spatial = SpatialMemory(reopened)
        barrier = Barrier(2)

        def replay():
            barrier.wait(timeout=5)
            assert not remember(reopened, "robot-01", "forgotten", when)
            assert not spatial.attach("robot-01", "forgotten", old)

        def new_sighting():
            barrier.wait(timeout=5)
            assert remember(
                reopened, "robot-01", "fresh", fresh.observed_at,
                identity=(11, 5, 950_000),
            )
            assert spatial.attach("robot-01", "fresh", fresh)

        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = [workers.submit(replay), workers.submit(new_sighting)]
            for future in futures:
                future.result(timeout=10)

        assert reopened.get_episode("robot-01", "forgotten") is None
        assert reopened.get_camera_provenance("robot-01", "forgotten") is None
        sighting = spatial.last_seen("robot-01", "flat_key", now=when + 1)
        assert sighting is not None and sighting.event_id == "fresh"
        with reopened._connect("robot-01") as conn:
            assert conn.execute(
                "SELECT event_id FROM spatial_observations",
            ).fetchall() == [("fresh",)]
            # Public provenance lookup JOINs memories and would hide an orphan.
            assert conn.execute(
                "SELECT event_id FROM camera_provenance",
            ).fetchall() == [("fresh",)]
        # A different robot may have independently retained the same ID.
        peer = spatial.last_seen("robot-02", "flat_key", now=when + 1)
        assert peer is not None and peer.event_id == "forgotten"
        reader.rollback()

    # Once the last WAL reader closes, no journal or image file should remain.
    # Do not require this during an active reader's valid historical snapshot.
    assert {entry.name for entry in root.rglob("*")} == expected_files
    final = MemoryStore(root, robots)
    assert final.get_episode("robot-01", "forgotten") is None
    assert [entry.event_id for entry in final.search("robot-01", "key")] == ["fresh"]
    sighting = SpatialMemory(final).last_seen(
        "robot-01", "flat_key", now=when + 200_000,
    )
    assert sighting is not None and sighting.status == "stale"
    assert {entry.name for entry in root.rglob("*")} == expected_files


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("x_mm", "bad"),
        ("x_mm", float("inf")),
        ("x_mm", 1_000_001),
        ("y_mm", 0.5),
        ("yaw_mrad", 3143),
        ("uncertainty_mm", 0),
        ("origin_id", "../../bad"),
        ("pose_seq", 0),
        ("pose_sample_us", "broken"),
        ("body_boot", -1),
        ("calibration_id", b"\xff"),
        ("camera_complete_us", "garbage"),
        pytest.param("camera_complete_us", "1" * 5000, id="oversized-camera-clock"),
    ],
)
def test_corrupt_persisted_spatial_row_is_not_reported(tmp_path, column, value):
    db = MemoryStore(tmp_path / "private", ["robot-01", "robot-02"])
    spatial = SpatialMemory(db)
    when = time.time() - 1
    for robot in ("robot-01", "robot-02"):
        remember(db, robot, "seen1", when)
        assert spatial.attach(robot, "seen1", evidence(when))
    with db._connect("robot-01") as conn:
        conn.execute(
            f"UPDATE spatial_observations SET {column}=? WHERE event_id=?",
            (value, "seen1"),
        )
        if column == "camera_complete_us":
            conn.execute(
                "UPDATE camera_provenance SET device_complete_us=? WHERE event_id=?",
                (value, "seen1"),
            )
    assert spatial.last_seen("robot-01", "flat_key", now=when + 2) is None
    peer = spatial.last_seen("robot-02", "flat_key", now=when + 2)
    assert peer is not None and peer.evidence == evidence(when)


def test_recall_preserves_episode_confidence_age_and_origin_per_pet(tmp_path):
    root = tmp_path / "private"
    robots = ["robot-01", "robot-02"]
    store = MemoryStore(root, robots)
    when = time.time() - 2
    original = evidence(when)
    for robot, confidence in zip(robots, (0.37, 0.82), strict=True):
        assert store.remember(
            robot, "same", "A key was seen", kind="vision",
            source_robot=robot, witnessed=True, observed_at=when,
            confidence=confidence,
            camera_provenance=CameraProvenance(when, when, (11, 4, 900_000)),
        )
        assert SpatialMemory(store).attach(robot, "same", original)
    spatial = SpatialMemory(MemoryStore(root, robots))
    for robot, confidence in zip(robots, (0.37, 0.82), strict=True):
        for now, origin, status, age in (
            (when + 2, (7, "odom-1"), "pending_localization", 2),
            (when + 86_401, (7, "odom-1"), "stale", 86_401),
            (when - 1, (7, "odom-1"), "stale", None),
            (when + 2, (8, "reset-2"), "invalid_origin", 2),
        ):
            result = spatial.last_seen(robot, "flat_key", now=now, current_origin=origin)
            assert result is not None
            assert result.status == status
            assert result.age_s == age
            assert result.episode_confidence == confidence
            assert result.evidence == original


@pytest.mark.parametrize(("column", "value"), [
    ("mac_received_at", "bad"),
    ("mac_received_at", float("inf")),
    ("interpreted_at", "bad"),
    ("interpreted_at", float("inf")),
    ("interpreted_at", 0.0),
    ("interpreted_at", 1e12),
])
@pytest.mark.parametrize("already_attached", [False, True])
def test_invalid_camera_chronology_is_not_spatial_evidence(
        tmp_path, column, value, already_attached):
    robots = ["robot-01", "robot-02"]
    root = tmp_path / "private"
    db = MemoryStore(root, robots)
    spatial = SpatialMemory(db)
    when = time.time() - 1
    for robot in robots:
        assert remember(db, robot, "same-event", when)
    assert spatial.attach(robots[1], "same-event", evidence(when))
    if already_attached:
        assert spatial.attach(robots[0], "same-event", evidence(when))
    with db._connect(robots[0]) as conn:
        conn.execute(
            f"UPDATE camera_provenance SET {column}=? WHERE event_id=?",
            (value, "same-event"),
        )
    spatial = SpatialMemory(MemoryStore(root, robots))
    assert not spatial.attach(robots[0], "same-event", evidence(when))
    assert spatial.last_seen(robots[0], "flat_key", now=when + 2) is None
    peer = spatial.last_seen(robots[1], "flat_key", now=when + 2)
    assert peer is not None and peer.evidence == evidence(when)


def test_object_age_is_independent_of_newer_sightings_after_restart(tmp_path):
    root = tmp_path / "private"
    robot = "robot-01"
    db = MemoryStore(root, [robot])
    spatial = SpatialMemory(db)
    when = int(time.time()) - 3 * 86400
    mug_when = when + 2 * 86400
    mug = replace(evidence(mug_when), object_key="mug", camera_seq=5,
                  camera_complete_us=950_000)
    for event_id, observation, confidence in (
        ("keys-seen", evidence(when), 0.93), ("mug-seen", mug, 0.72),
    ):
        assert db.remember(
            robot, event_id, observation.object_key, kind="vision",
            source_robot=robot, witnessed=True, observed_at=observation.observed_at,
            confidence=confidence, camera_provenance=CameraProvenance(
                observation.observed_at, observation.observed_at,
                (observation.camera_boot, observation.camera_seq,
                 observation.camera_complete_us),
            ),
        )
        assert spatial.attach(robot, event_id, observation)

    spatial = SpatialMemory(MemoryStore(root, [robot]))
    for elapsed, expected_status in (
        (3600, "pending_localization"), (86400, "pending_localization"),
        (86401, "stale"), (2 * 86400 + 1, "stale"),
    ):
        keys = spatial.last_seen(robot, "flat_key", now=when + elapsed)
        assert keys is not None
        assert keys.event_id == "keys-seen"
        assert keys.status == expected_status
        assert keys.age_s == elapsed
        assert keys.episode_confidence == 0.93

    now = mug_when + 1
    keys = spatial.last_seen(robot, "flat_key", now=now,
                             current_origin=(7, "odom-1"), current_camera=(11, 5, 950_000))
    recent_mug = spatial.last_seen(robot, "mug", now=now,
                                   current_origin=(7, "odom-1"), current_camera=(11, 5, 950_000))
    assert keys is not None and keys.status == "stale"
    assert keys.age_s == 2 * 86400 + 1
    assert recent_mug is not None and recent_mug.status == "pending_localization"
    assert recent_mug.event_id == "mug-seen"
    assert recent_mug.age_s == 1
    assert recent_mug.episode_confidence == 0.72


@pytest.mark.parametrize("bad_clock", ["bad", b"bad", -0.001, float("inf")])
@pytest.mark.parametrize("already_attached", [False, True])
def test_corrupt_episode_clock_cannot_authorize_spatial_evidence(
        tmp_path, bad_clock, already_attached):
    robots = ["robot-01", "robot-02"]
    db = MemoryStore(tmp_path / "private", robots)
    spatial = SpatialMemory(db)
    # Zero is a valid imported timestamp. SQLite ABS coerces malformed text
    # and blobs to zero, and the receipt tolerance must not admit negatives.
    when = 0.0
    for robot in robots:
        assert remember(db, robot, "same-event", when)
    assert spatial.attach(robots[1], "same-event", evidence(when))
    if already_attached:
        assert spatial.attach(robots[0], "same-event", evidence(when))
    with db._connect(robots[0]) as conn:
        conn.execute("UPDATE memories SET observed_at=? WHERE event_id=?",
                     (bad_clock, "same-event"))
    assert spatial.last_seen(robots[0], "flat_key", now=1.0) is None
    assert not spatial.attach(robots[0], "same-event", evidence(when))
    peer = spatial.last_seen(robots[1], "flat_key", now=1.0)
    assert peer is not None and peer.evidence == evidence(when)


def test_anchored_landmark_lifecycle_expiry_reanchor_delayed_callback_and_restart(tmp_path):
    """DRX-1309: anchored landmark lifecycle stays separate from non-navigational odom."""
    from desk_robot.spatial_memory import QualifiedAnchorReceipt

    root = tmp_path / "private"
    db = MemoryStore(root, ["robot-01"])
    spatial = SpatialMemory(db)
    when = time.time() - 5.0

    # Odometry path remains strictly odom-only and non-navigational.
    assert remember(db, "robot-01", "ev-odom", when, identity=(11, 4, 900_000))
    odom_ev = evidence(when)
    assert spatial.attach("robot-01", "ev-odom", odom_ev)
    assert spatial.last_seen("robot-01", "flat_key", now=when + 1.0).status == "pending_localization"
    assert spatial.last_anchored_seen("robot-01", "flat_key", now=when + 1.0) is None

    anchored_ev = replace(
        odom_ev, frame="map", anchor_id="tag-desk-a",
        camera_seq=5, camera_complete_us=910_000, observed_at=when + 0.5,
    )
    assert remember(db, "robot-01", "ev-map-1", when + 0.5, identity=(11, 5, 910_000))

    # Standard attach() still refuses map-anchored writes.
    with pytest.raises(ValueError, match="Unverified map anchoring not accepted"):
        spatial.attach("robot-01", "ev-map-1", anchored_ev)

    # Unqualified or mismatched anchor receipts must fail closed.
    bad_unverified = QualifiedAnchorReceipt(
        anchor_id="tag-desk-a", body_boot=7, origin_id="odom-1", camera_boot=11,
        calibration_id="cal-a", pose_seq=10, camera_seq=5, stationary_verified=False,
    )
    with pytest.raises(ValueError, match="Qualified stationary anchor receipt required"):
        spatial.attach_anchored("robot-01", "ev-map-1", anchored_ev, bad_unverified)

    good_receipt = replace(bad_unverified, stationary_verified=True)
    # Delayed callback from a superseded origin is rejected before writing.
    assert spatial.attach_anchored(
        "robot-01", "ev-map-1", anchored_ev, good_receipt,
        current_origin=(8, "odom-2"),
    ) is False
    assert spatial.last_anchored_seen("robot-01", "flat_key", now=when + 0.6) is None

    # Valid current-origin stationary receipt persists across live -> historical -> stale.
    assert spatial.attach_anchored(
        "robot-01", "ev-map-1", anchored_ev, good_receipt,
        current_origin=(7, "odom-1"),
    ) is True
    live = spatial.last_anchored_seen(
        "robot-01", "flat_key", now=when + 0.6,
        current_origin=(7, "odom-1"), current_anchor_id="tag-desk-a",
        current_camera=(11, 5, 910_000), landmark_ttl_s=60.0,
    )
    assert live is not None and live.status == "live" and live.event_id == "ev-map-1"

    hist = spatial.last_anchored_seen(
        "robot-01", "flat_key", now=when + 5.0,
        current_origin=(7, "odom-1"), current_anchor_id="tag-desk-a",
        landmark_ttl_s=60.0,
    )
    assert hist is not None and hist.status == "historical"

    stale = spatial.last_anchored_seen(
        "robot-01", "flat_key", now=when + 65.0,
        current_origin=(7, "odom-1"), current_anchor_id="tag-desk-a",
        landmark_ttl_s=60.0,
    )
    assert stale is not None and stale.status == "stale"

    # Moved start / re-anchor invalidates prior landmark until revalidated.
    moved = spatial.last_anchored_seen(
        "robot-01", "flat_key", now=when + 2.0,
        current_origin=(7, "odom-1"), current_anchor_id="tag-desk-b",
        landmark_ttl_s=60.0,
    )
    assert moved is not None and moved.status == "invalid_origin"
    origin_reset = spatial.last_anchored_seen(
        "robot-01", "flat_key", now=when + 2.0,
        current_origin=(8, "odom-2"), current_anchor_id="tag-desk-a",
        landmark_ttl_s=60.0,
    )
    assert origin_reset is not None and origin_reset.status == "invalid_origin"

    # Revalidate under the new anchor & verify persistence across SQLite restart.
    reval_when = when + 2.0
    reval_ev = replace(
        anchored_ev, observed_at=reval_when, body_boot=8, origin_id="odom-2",
        anchor_id="tag-desk-b", camera_seq=6, camera_complete_us=920_000, x_mm=180,
    )
    reval_receipt = QualifiedAnchorReceipt(
        anchor_id="tag-desk-b", body_boot=8, origin_id="odom-2", camera_boot=11,
        calibration_id="cal-a", pose_seq=10, camera_seq=6, stationary_verified=True,
    )
    assert remember(db, "robot-01", "ev-map-2", reval_when, identity=(11, 6, 920_000))
    assert spatial.attach_anchored(
        "robot-01", "ev-map-2", reval_ev, reval_receipt, current_origin=(8, "odom-2"),
    ) is True

    restarted = SpatialMemory(MemoryStore(root, ["robot-01"]))
    after_restart = restarted.last_anchored_seen(
        "robot-01", "flat_key", now=reval_when + 1.0,
        current_origin=(8, "odom-2"), current_anchor_id="tag-desk-b",
        landmark_ttl_s=60.0,
    )
    assert after_restart is not None
    assert after_restart.event_id == "ev-map-2"
    assert after_restart.status == "historical"
    assert after_restart.evidence.x_mm == 180
    # Odometry query still never leaks map-anchored rows.
    odom_after = restarted.last_seen("robot-01", "flat_key", now=reval_when + 1.0)
    assert odom_after is not None and odom_after.event_id == "ev-odom"
    assert odom_after.status == "pending_localization"


@pytest.mark.parametrize("bad_receipt", [None, object(), "not-a-receipt"])
def test_attach_anchored_rejects_missing_or_wrong_receipt_type(tmp_path, bad_receipt):
    from desk_robot.spatial_memory import QualifiedAnchorReceipt

    root = tmp_path / "memory"
    db = MemoryStore(root, ["robot-01"])
    spatial = SpatialMemory(db)
    when = 1000.0
    assert remember(db, "robot-01", "ev-none", when, identity=(11, 5, 910_000))
    ev = SpatialEvidence(
        object_key="flat_key", observed_at=when, body_boot=7, origin_id="odom-1",
        pose_seq=10, pose_sample_us=900_000, camera_boot=11, camera_seq=5,
        camera_complete_us=910_000, calibration_id="cal-a",
        x_mm=100, y_mm=20, yaw_mrad=0, uncertainty_mm=10,
        frame="map", anchor_id="tag-desk-a",
    )
    with pytest.raises(ValueError, match="Qualified stationary anchor receipt required"):
        spatial.attach_anchored("robot-01", "ev-none", ev, bad_receipt)
    assert spatial.last_anchored_seen(
        "robot-01", "flat_key", now=when + 0.125,
        current_origin=(7, "odom-1"), current_anchor_id="tag-desk-a",
    ) is None
    good = QualifiedAnchorReceipt(
        anchor_id="tag-desk-a", body_boot=7, origin_id="odom-1", camera_boot=11,
        calibration_id="cal-a", pose_seq=10, camera_seq=5, stationary_verified=True,
    )
    assert spatial.attach_anchored("robot-01", "ev-none", ev, good) is True


@pytest.mark.parametrize("override", [
    {"anchor_id": "tag-other"},
    {"body_boot": 99},
    {"origin_id": "odom-other"},
    {"camera_boot": 99},
    {"calibration_id": "cal-other"},
    {"pose_seq": 99},
    {"camera_seq": 99},
    {"stationary_verified": 1},
])
def test_attach_anchored_rejects_single_field_receipt_mismatches(tmp_path, override):
    from desk_robot.spatial_memory import QualifiedAnchorReceipt

    root = tmp_path / "memory"
    db = MemoryStore(root, ["robot-01"])
    spatial = SpatialMemory(db)
    when = 1000.0
    assert remember(db, "robot-01", "ev-mismatch", when, identity=(11, 5, 910_000))
    ev = SpatialEvidence(
        object_key="flat_key", observed_at=when, body_boot=7, origin_id="odom-1",
        pose_seq=10, pose_sample_us=900_000, camera_boot=11, camera_seq=5,
        camera_complete_us=910_000, calibration_id="cal-a",
        x_mm=100, y_mm=20, yaw_mrad=0, uncertainty_mm=10,
        frame="map", anchor_id="tag-desk-a",
    )
    base_receipt = QualifiedAnchorReceipt(
        anchor_id="tag-desk-a", body_boot=7, origin_id="odom-1", camera_boot=11,
        calibration_id="cal-a", pose_seq=10, camera_seq=5, stationary_verified=True,
    )
    with pytest.raises(ValueError, match="Qualified stationary anchor receipt required"):
        spatial.attach_anchored("robot-01", "ev-mismatch", ev, replace(base_receipt, **override))
    assert spatial.last_anchored_seen(
        "robot-01", "flat_key", now=when + 0.125,
        current_origin=(7, "odom-1"), current_anchor_id="tag-desk-a",
    ) is None


@pytest.mark.parametrize(
    ("elapsed", "camera", "origin", "expected"),
    [
        (0.0, (11, 5, 910_000), (7, "odom-1"), "live"),
        (0.25, (11, 5, 910_000), (7, "odom-1"), "live"),
        (60.0, None, (7, "odom-1"), "historical"),
        (60.125, None, (7, "odom-1"), "stale"),
        (-0.125, (11, 5, 910_000), (7, "odom-1"), "stale"),
        (0.125, (12, 5, 910_000), (7, "odom-1"), "historical"),
        (0.125, (11, 6, 910_000), (7, "odom-1"), "historical"),
        (0.125, (11, 5, 910_001), (7, "odom-1"), "historical"),
        (65.0, None, (8, "odom-2"), "invalid_origin"),
    ],
)
def test_anchored_freshness_and_camera_identity_boundaries(
    tmp_path, elapsed, camera, origin, expected,
):
    from desk_robot.spatial_memory import QualifiedAnchorReceipt

    root = tmp_path / "memory"
    db = MemoryStore(root, ["robot-01"])
    spatial = SpatialMemory(db)
    when = 1024.0
    assert remember(db, "robot-01", "ev-bound", when, identity=(11, 5, 910_000))
    ev = SpatialEvidence(
        object_key="flat_key", observed_at=when, body_boot=7, origin_id="odom-1",
        pose_seq=10, pose_sample_us=900_000, camera_boot=11, camera_seq=5,
        camera_complete_us=910_000, calibration_id="cal-a",
        x_mm=100, y_mm=20, yaw_mrad=0, uncertainty_mm=10,
        frame="map", anchor_id="tag-desk-a",
    )
    receipt = QualifiedAnchorReceipt(
        anchor_id="tag-desk-a", body_boot=7, origin_id="odom-1", camera_boot=11,
        calibration_id="cal-a", pose_seq=10, camera_seq=5, stationary_verified=True,
    )
    assert spatial.attach_anchored("robot-01", "ev-bound", ev, receipt) is True
    got = spatial.last_anchored_seen(
        "robot-01", "flat_key", now=when + elapsed,
        current_origin=origin, current_anchor_id="tag-desk-a",
        current_camera=camera, landmark_ttl_s=60.0, live_age_s=0.25,
    )
    assert got is not None
    assert got.status == expected
    assert got.event_id == "ev-bound"
    assert got.age_s == (elapsed if elapsed >= 0 else None)
