"""The edge agent's control handling, pre-filter and sound bank, and the deploy files (nginx must differ
from C1's file only in the upstream lines, as c3/tests/test_deploy_files.py checks for C3)."""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import numpy as np

C2_DIR = Path(__file__).resolve().parents[1]
REPO = C2_DIR.parent
sys.path.insert(0, str(C2_DIR / "edge"))

from agent import AgentConfig, EdgeAgent, PreFilter  # noqa: E402
from sounds import CLASSES, RATE, SoundBank, synthetic, to_wav  # noqa: E402

CFG = {"tenantId": "tA", "vehicleId": "AV-02",
       "mqtt": {"host": "localhost", "port": 1883, "username": "tA-AV-02", "password": "x", "topicRoot": "scicp/v1/tA/AV-02"},
       "api": {"baseUrl": "http://localhost:8080/c2/api/v1", "ingestToken": "t"},
       "devices": [{"deviceId": "dev-0210", "type": "EDGE_GATEWAY"}, {"deviceId": "dev-0211", "type": "MIC_INTERIOR"},
                   {"deviceId": "dev-0212", "type": "MIC_EXTERIOR"}], "micGainDb": 6, "detectionThreshold": 0.4}


class Recorder(EdgeAgent):
    def __init__(self):
        super().__init__(AgentConfig(None, json.loads(json.dumps(CFG))))
        self.published = []

    def _publish(self, kind, payload, qos=1, retain=False):
        self.published.append((kind, payload))


def test_agent_applies_and_acks_settings():
    a = Recorder()
    a.handle_control({"commandId": 7, "type": "SET_CONFIG", "deviceId": "dev-0212", "version": 4,
                      "settings": {"micGainDb": 12, "detectionThreshold": 0.5}})
    kind, ack = a.published[-1]
    assert kind == "status" and ack["result"] == "APPLIED" and ack["reported"]["micGainDb"] == 12
    assert a.cfg.mic_settings("dev-0212")["version"] == 4
    a.handle_control({"commandId": 8, "type": "SET_CONFIG", "deviceId": "dev-0212", "settings": {"micGainDb": 40}})
    assert a.published[-1][1]["result"] == "REJECTED"
    a.handle_control({"commandId": 9, "type": "MUTE", "deviceId": "dev-0211"})
    assert a.cfg.mic_settings("dev-0211")["muted"] is True
    assert a.send_clip("dev-0211", np.zeros(RATE * 5, dtype=np.float32)) is None   # a muted mic sends nothing
    a.handle_control({"commandId": 10, "type": "SET_NETWORK", "profiles": [{"priority": 1, "ssid": "Depot",
                                                                            "securityType": "WPA2_PSK", "password": "secret-pass"}]})
    assert a.published[-1][1]["result"] == "APPLIED" and "secret-pass" not in json.dumps(a.cfg.data)
    a.handle_control({"commandId": 11, "type": "SET_CONFIG", "deviceId": "dev-9999", "settings": {}})
    assert a.published[-1][1]["result"] == "REJECTED"


def test_telemetry_lists_the_microphones():
    a = Recorder()
    a.started = 0
    a.faults["dev-0211"] = {"reason": "NO_SIGNAL", "until": 1e12}
    msg = a.telemetry_once()
    assert [d["deviceId"] for d in msg["devices"]] == ["dev-0211", "dev-0212"]
    assert msg["devices"][0]["ok"] is False and msg["devices"][0]["reason"] == "NO_SIGNAL"
    assert msg["location"]["type"] == "Point"


def test_prefilter_fires_on_a_loud_sound_only():
    pf = PreFilter()
    rng = np.random.default_rng(1)
    quiet = lambda: (0.01 * rng.standard_normal(RATE // 10)).astype(np.float32)  # noqa: E731
    t = 0.0
    for _ in range(50):
        t += 0.1
        assert pf.feed(quiet(), 0.40, t) is False
    assert pf.feed((0.5 * rng.standard_normal(RATE // 10)).astype(np.float32), 0.40, t + 0.1) is True
    assert pf.feed((0.5 * rng.standard_normal(RATE // 10)).astype(np.float32), 0.40, t + 0.2) is False  # 5 s hold-off


def test_synthetic_sounds_are_valid_clips():
    rng = random.Random(3)
    for cls in CLASSES:
        s = synthetic(cls, rng)
        assert len(s) == RATE * 5 and np.abs(s).max() <= 1.0
    wav = to_wav(synthetic("siren", rng))
    assert wav[:4] == b"RIFF" and len(wav) == 44 + RATE * 5 * 2
    cls, samples, source = SoundBank(None, rng).pick("crash")
    assert cls == "crash" and source == "synthetic"


def test_nginx_files_change_only_the_upstreams():
    base = (REPO / "c1" / "web" / "nginx" / "default.conf").read_text().splitlines()
    for name, changed in (("nginx-default.conf", {"upstream c2_stub  { server c2:8002; }"}),
                          ("nginx-c2-c3.conf", {"upstream c2_stub  { server c2:8002; }", "upstream c3_stub  { server c3:8003; }"})):
        ours = (C2_DIR / "deploy" / name).read_text().splitlines()
        assert len(ours) == len(base)
        diff = {o for b, o in zip(base, ours) if b != o}
        assert diff == changed, name


# -- trip plans ----------------------------------------------------------------------------------------
import trips  # noqa: E402
from agent import RouteContext  # noqa: E402


def test_every_simulated_car_has_its_own_trip_and_alert():
    plans = trips.load()
    assert plans["cycleS"] == 420
    assert set(plans["trips"]) == {"AV-01", "AV-10", "AV-11", "AV-12"}
    firsts = {code: {s["class"] for s in p["sounds"]} for code, p in plans["trips"].items()}
    assert firsts == {"AV-01": {"honking"}, "AV-10": {"siren"}, "AV-11": {"glass_break"}, "AV-12": {"crash"}}
    times = sorted(p["sounds"][0]["at"] for p in plans["trips"].values())
    assert times == [60, 150, 240, 330]  # the cars take turns, one alert every 90 s


def test_the_plan_fires_each_sound_once_per_cycle():
    plan = trips.load()["trips"]["AV-01"]
    fired = []
    for t in range(0, 2 * 420 + 1):           # two cycles, one loop step per second
        fired += [(t, c) for c in trips.due(plan, t - 1, t, 420)]
    assert fired == [(60, "honking"), (63, "honking"), (66, "honking"), (480, "honking"), (483, "honking"), (486, "honking")]
    assert trips.next_sound(plan, 10, 420) == {"class": "honking", "in": 50}
    assert trips.next_sound(plan, 100, 420) == {"class": "honking", "in": 380}


def test_the_rules_see_the_state_the_plan_needs():
    """glass_break is SECURITY only when PARKED and crash is ACCIDENT only when MOVING (C3 default rules:
    MOVING means ignition on and over 5 km/h)."""
    plans = trips.load()["trips"]
    av11, av12 = plans["AV-11"], plans["AV-12"]
    assert trips.mode_at(av11, 240, 420) == "parked" and trips.mode_at(av11, 240 + 420, 420) == "parked"
    assert trips.mode_at(av12, 330, 420) == "moving" and trips.mode_at(av12, 360, 420) == "stopped"
    assert trips.mode_at(av12, 10, 420) is None

    ctx = RouteContext("AV-11", "driving", random.Random(1))
    ctx.hold = lambda: "parked"
    s = ctx.step()
    assert s["speedKph"] == 0 and s["ignition"] is False
    ctx.hold = lambda: "stopped"
    s = ctx.step()
    assert s["speedKph"] == 0 and s["ignition"] is True
    ctx.hold = lambda: "moving"
    assert all(ctx.step()["speedKph"] > 5 for _ in range(200))


def test_a_bad_plan_is_refused():
    import pytest
    with pytest.raises(ValueError):
        trips.validate({"sounds": [{"at": 500, "class": "siren"}]}, 420)
    with pytest.raises(ValueError):
        trips.validate({"holds": [{"from": 10, "to": 5, "mode": "parked"}]}, 420)
    with pytest.raises(ValueError):
        trips.validate({"holds": [{"from": 10, "to": 20, "mode": "flying"}]}, 420)
