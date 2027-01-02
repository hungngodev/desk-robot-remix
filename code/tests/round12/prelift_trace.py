import time

import pytest


@pytest.fixture(autouse=True)
def trace_fixture(request, monkeypatch):
    if (
        "test_hardware_pickup_fails_promptly_on_slip_during_lift_and_hold"
        not in request.node.nodeid
    ):
        yield
        return
    from desk_robot.controller import Coordinator
    from test_control import HardwareStatusHead

    origin = time.perf_counter_ns()
    trace = []

    def stamp(stage):
        trace.append((round((time.perf_counter_ns() - origin) / 1e6, 3), stage))

    command = HardwareStatusHead.command
    keep = Coordinator._keepalive
    watch = Coordinator._watch_keepalive

    async def cmd(self, value):
        stamp("entry:" + value)
        r = await command(self, value)
        stamp("return:" + value)
        return r

    async def keeper(self, job, ack):
        original = ack.set

        def acked():
            stamp("host_ack_event")
            original()

        monkeypatch.setattr(ack, "set", acked)
        return await keep(self, job, ack)

    async def watcher(self, ack):
        stamp("watch_enter")
        try:
            return await watch(self, ack)
        except Exception:
            stamp("watch_failed")
            raise

    monkeypatch.setattr(HardwareStatusHead, "command", cmd)
    monkeypatch.setattr(Coordinator, "_keepalive", keeper)
    monkeypatch.setattr(Coordinator, "_watch_keepalive", watcher)
    yield
    print("PRELIFT", request.node.nodeid, trace)
