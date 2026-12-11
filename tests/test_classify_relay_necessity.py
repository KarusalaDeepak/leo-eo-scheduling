"""Independent exhaustive checks for the one-tile route-existence audit."""
import math
import random
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from classify_relay_necessity import classify_request, classify_selected_relays


def exhaustive_label(instance, task, whole_pass):
    """Enumerate all integer capture and transfer starts on small test cases."""
    atom, = task["atoms"]
    can_capture = False
    can_direct = False
    can_relay = False
    setup = 0 if whole_pass else instance.get("downlink_guard_seconds", 0)
    for sat, begin, end in instance["obs"].get(atom["id"], []):
        for capture_start in range(max(begin, task["arrival"]),
                                   min(end, task["deadline"]) - atom["duration"] + 1):
            can_capture = True
            ready = capture_start + atom["duration"]
            for station, down_begin, down_end, rate in instance["downlinks"].get(sat, []):
                duration = math.ceil(8 * atom["volume"] / rate - 1e-12)
                if whole_pass:
                    if ready <= down_begin and down_end <= task["deadline"] and \
                            down_end - down_begin >= duration:
                        can_direct = True
                else:
                    for start in range(max(ready, down_begin),
                                       min(down_end, task["deadline"]) + 1):
                        if start + setup + duration <= min(down_end, task["deadline"]):
                            can_direct = True
            for relay, link_begin, link_end, rate in instance["isl"].get(sat, []):
                if relay == sat:
                    continue
                hop_duration = math.ceil(8 * atom["volume"] / rate - 1e-12)
                for hop_start in range(max(ready, link_begin),
                                       min(link_end, task["deadline"]) + 1):
                    hop_end = hop_start + hop_duration
                    if hop_end > min(link_end, task["deadline"]):
                        continue
                    for station, down_begin, down_end, down_rate in \
                            instance["downlinks"].get(relay, []):
                        down_duration = math.ceil(8 * atom["volume"] / down_rate - 1e-12)
                        if whole_pass:
                            if hop_end <= down_begin and down_end <= task["deadline"] and \
                                    down_end - down_begin >= down_duration:
                                can_relay = True
                        else:
                            for start in range(max(hop_end, down_begin),
                                               min(down_end, task["deadline"]) + 1):
                                if start + setup + down_duration <= \
                                        min(down_end, task["deadline"]):
                                    can_relay = True
    return can_capture, ("DIRECT" if can_direct else
                         "RELAY_ONLY" if can_relay else "NO_ROUTE")


def test_exhaustive_labels_on_200_random_small_instances():
    rng = random.Random(20261211)
    for _ in range(200):
        satellites = [f"s{i}" for i in range(rng.randint(3, 5))]
        instance = {"obs": {}, "downlinks": {}, "isl": {},
                    "downlink_guard_seconds": 2, "tasks": []}
        for sat in satellites:
            instance["downlinks"][sat] = []
            instance["isl"][sat] = []
            for _ in range(rng.randint(1, 3)):
                begin = rng.randrange(3, 22)
                instance["downlinks"][sat].append(("ground", begin,
                                                    begin + rng.randint(2, 9), 0.8))
        for sat in satellites:
            for other in satellites:
                if sat != other and rng.random() < 0.3:
                    begin = rng.randrange(1, 22)
                    instance["isl"][sat].append((other, begin,
                                                 begin + rng.randint(2, 9), 0.8))
        for index in range(rng.randint(5, 10)):
            tile = f"tile{index}"
            task = {"id": f"request{index}", "arrival": rng.randint(0, 5),
                    "deadline": rng.randint(8, 30), "priority": 1,
                    "atoms": [{"id": tile, "duration": rng.randint(1, 4),
                               "volume": rng.choice((0.1, 0.2))}]}
            instance["tasks"].append(task)
            instance["obs"][tile] = []
            for sat in rng.sample(satellites, rng.randint(1, len(satellites))):
                begin = rng.randrange(0, 22)
                instance["obs"][tile].append((sat, begin,
                                              begin + rng.randint(2, 9)))
        for whole_pass in (False, True):
            for task in instance["tasks"]:
                expected = exhaustive_label(instance, task, whole_pass)
                actual = classify_request(instance, task, whole_pass=whole_pass)
                assert (actual["capture_feasible"], actual["label"]) == expected
                if actual["label"] == "DIRECT":
                    assert actual["direct_witness"]["completion"] <= task["deadline"]
                if actual["label"] == "RELAY_ONLY":
                    assert actual["relay_witness"]["completion"] <= task["deadline"]


def test_relay_use_labels_do_not_overclaim_contention():
    task = {"id": "request", "arrival": 0, "deadline": 20, "priority": 4,
            "atoms": [{"id": "tile", "duration": 1, "volume": 0.1}]}
    instance = {"tasks": [task], "obs": {"tile": [("s0", 0, 5)]},
                "downlinks": {"s0": [("ground", 5, 10, 0.8)],
                              "s1": [("ground", 10, 15, 0.8)]},
                "isl": {"s0": [("s1", 2, 9, 0.8)]},
                "storage": {"s0": 1.0, "s1": 1.0}}
    chosen_relay = SimpleNamespace(task_id="request", relays=[("s0", "s1", 2, 3, 0.8, 0.1)],
                                   reservations=[], events=[])
    assert classify_selected_relays(instance, [chosen_relay], whole_pass=True)[0][
        "relay_use_reason"] == "preference_with_same_pool_direct"
    instance["downlinks"]["s0"] = []
    assert classify_selected_relays(instance, [chosen_relay], whole_pass=True)[0][
        "relay_use_reason"] == "necessary_in_isolation"


def test_direct_plan_outside_six_template_pool_is_not_called_a_preference(monkeypatch):
    import classify_relay_necessity as audit

    task = {"id": "request", "arrival": 0, "deadline": 20, "priority": 4,
            "atoms": [{"id": "tile", "duration": 1, "volume": 0.1}]}
    instance = {"tasks": [task], "obs": {"tile": [("s0", 0, 5)]},
                "downlinks": {"s0": [("ground", 5, 10, 0.8)]},
                "isl": {}, "storage": {"s0": 1.0}}
    chosen_relay = SimpleNamespace(task_id="request", relays=[("s0", "s1")],
                                   reservations=[], events=[])
    monkeypatch.setattr(audit.scheduler, "candidate_plans",
                        lambda instance, task, ledger, single=False:
                        [SimpleNamespace(relays=[])] if single else
                        [SimpleNamespace(relays=[("s0", "s1")])])
    reason = classify_selected_relays(instance, [chosen_relay], whole_pass=True)[0][
        "relay_use_reason"]
    assert reason == "direct_only_under_single_sat_generator"
