"""Replay paired RACS schedules on pinned EOS-Bench workloads and modeled RF links.

This is an engineering sensitivity audit, not a link availability prediction.
The generated instances and request-level evidence are for local use only.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import hashlib
from itertools import pairwise
import json
import math
from pathlib import Path
import platform

import numpy as np

import matched_scheduler as scheduler
from build_geometry_replication import RADIUS, SITES, positions


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT.parent / "Code_and_Manuscript" / "data"
CACHE = (ROOT.parent.parent / "04_Paper_Integrated_Offline_Framework" /
         "Implementation" / "data" / "external" / "eos_bench")
REVISION = "ea7d9371afac3edefee7d290381ef2a6341fb470"
COMMIT = "ee282656e8b2f6fd0d3cf84677b40966e2780ef3"
DEMO = "Scenario_S1_Sats20_M500_T0.5d_dist0.json"
ARCHIVES = {
    "output_re_s3.7z": "73b18fa6fa80bef98987d9cba9e30330c5485d2d7cd30c893e5eaa7444aa2219",
    "output_s1.7z": "0f9d1cfa46c1eee21da07e44c13c231b03c0e2112d81c367b11da99b587b64bb",
    "output_s3.7z": "1e800d24ce698ee382389ea05f92311f2c3955f92601ca22ea70dc251b8842c1",
}
# Exact labels/indices, not a search over performance or a fallback for missing files.
# Digest pins are from the existing geometry and EOS-Bench transfer manifests.
WORKLOADS = (
    ("demo20", "external/eos_bench", DEMO, 20, 500,
     "1ee36edc00612eb2ef1bd67972e064b565cab813c0b6a5448818b118be5a2724"),
    ("cities01", "output_re_s3", "Sats3_M100_T7d_cities_01.json", 3, 100,
     "e90bf31dadbf77b8c75333306f3936697be0c1350fda0a1b6f5b14c03ea2fb56"),
    ("cities02", "output_re_s3", "Sats3_M100_T7d_cities_02.json", 3, 100,
     "43303eb86ccb66fc09c7073c1bbe8c763bb0bdf872cb31fb3a904d3fec2c2812"),
    ("s1_dist0", "output_s1", "Sats1_M100_T7d_dist0.json", 1, 100,
     "b61f4de708894f0bc30b6e0614aafc2ac9340880306ed0617fdc50cf492d198a"),
    ("s3_dist0", "output_s3", "Sats3_M200_T7d_dist0.json", 3, 200,
     "7aa6e152163a4484841c45fd2f181ec914db2b622396fe153a187badd05cc272"),
    ("s3_dist1", "output_s3", "Sats3_M200_T7d_dist1.json", 3, 200,
     "9b9cd2e453d878448b94cab4512d6c170fed2545565aacaa94b9a73ba5b60653"),
)
STEP = 10
TASK_LIMIT = 100
PAYLOAD_BITS = 80_000_000  # 0.01 decimal GB, the previous shared-pass reference payload
GUARD_SECONDS = 10
GROUND_MASK_DEG = 10.0
LIMB_CLEARANCE_KM = 100.0
MU = 398600.4418  # km^3/s^2, same as the existing two-body propagator
SIDEREAL_DEG_PER_DAY = 360.98564736629
OMEGA = math.radians(SIDEREAL_DEG_PER_DAY) / 86400
C = 299_792_458
K_DB = 10 * math.log10(1.380649e-23)


@dataclass(frozen=True)
class Link:
    frequency_hz: float
    tx_w: float
    tx_gain_dbi: float
    rx_gt_db_k: float
    fixed_loss_db: float
    required_ebn0_db: float
    reserve_db: float
    zenith_loss_db: float
    net_fraction: float
    modes_bps: tuple[int, ...]


S2G = Link(8.2e9, 5, 8, 25, 3, 8, 3, .5, .80,
           (250_000, 500_000, 1_000_000, 2_000_000, 5_000_000,
            10_000_000, 20_000_000, 40_000_000, 80_000_000))
ISL = Link(2.45e9, 5, 12, 12 - 10 * math.log10(500), 3, 8, 3, 0, .85,
           (8_000, 16_000, 32_000, 64_000, 128_000, 256_000,
            512_000, 1_000_000, 2_000_000))
CONSTANT_BPS = {"s2g": 500_000_000, "isl": 1_000_000_000}
PRIOR_ROUTES_SHA = "a1782ba96400d9720b1b1d602c440e684befe595d5bd16d9a0328fd7e2eeb31f"
REFERENCES = {
    "ITU-R P.525-5 free-space loss": "https://www.itu.int/rec/R-REC-P.525-5-202411-I/en",
    "ITU-R P.618-14 Earth-space propagation context, not implemented":
        "https://www.itu.int/rec/R-REC-P.618-14-202308-I/en",
    "NASA small spacecraft RF system and hardware context":
        "https://www.nasa.gov/smallsat-institute/sst-soa/soa-communications/",
    "NASA 2024 report, chapters 9 and 11; X-band return band and ground G/T":
        "https://www.nasa.gov/wp-content/uploads/2025/02/soa-2024.pdf",
    "NASA JPL conservative link design margin and Eb/N0, IPN 42-208":
        "https://tmo.jpl.nasa.gov/2010-2019/progress_report/42-208/208B.pdf",
    "EOS-Bench demo and source code": f"https://github.com/Ethan19YQ/EOS-Bench/tree/{COMMIT}",
    "EOS-Bench dataset": f"https://huggingface.co/datasets/Ethan19YQ/EOS-Bench/tree/{REVISION}",
}


def sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def write_json(path: Path, value: object) -> None:
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, sort_keys=True, indent=2, allow_nan=False)
        handle.write("\n")


def fspl_db(distance_km: np.ndarray | float, frequency_hz: float) -> np.ndarray:
    return 20 * np.log10(4 * np.pi * np.asarray(distance_km) * 1000 * frequency_hz / C)


def bit_rate_limit(link: Link, distance_km: np.ndarray | float,
                   elevation_rad: np.ndarray | float = np.pi / 2) -> np.ndarray:
    atmosphere = link.zenith_loss_db / np.sin(elevation_rad) if link.zenith_loss_db else 0
    cn0 = (10 * math.log10(link.tx_w) + link.tx_gain_dbi + link.rx_gt_db_k -
           fspl_db(distance_km, link.frequency_hz) - link.fixed_loss_db - atmosphere - K_DB)
    return np.power(10., (cn0 - link.required_ebn0_db - link.reserve_db) / 10)


def mode_bps(link: Link, bit_limit: np.ndarray, visible: np.ndarray) -> np.ndarray:
    modes = np.array((0, *link.modes_bps), dtype=np.int64)
    chosen = np.searchsorted(modes, np.nextafter(bit_limit, -np.inf), side="right") - 1
    return np.where(visible, modes[np.maximum(chosen, 0)], 0)


def segments(values: np.ndarray, times: np.ndarray):
    """Collapse adjacent cells only at equal nonzero rates (or true visibility)."""
    limits = np.r_[0, np.flatnonzero(np.diff(values.astype(np.int64))) + 1, len(values)]
    for i, j in pairwise(limits):
        if i < j and values[i]:
            yield int(times[i]), int(times[j]), int(values[i])


def constant_segments(visible: np.ndarray, rates: np.ndarray, times: np.ndarray):
    # Retain rate-change boundaries, even where the RF arm has a zero rate.
    for begin, end, _ in segments(np.where(visible, rates + 1, 0), times):
        yield begin, end


@dataclass
class Orbit:
    elements: dict
    position: np.ndarray
    perigee_km: float
    speed_km_s: float


def orbit_at(elements: dict, start: datetime, times: np.ndarray) -> Orbit:
    a, e = elements["semi_major_axis_km"], elements["eccentricity"]
    perigee = a * (1 - e)
    if not 0 <= e < 1 or perigee <= RADIUS:
        raise ValueError("Expected an elliptical satellite orbit above the model Earth")
    return Orbit(elements, positions(elements, start, times), perigee,
                 math.sqrt(MU * (1 + e) / perigee))


def rotation(start: datetime, times: np.ndarray) -> np.ndarray:
    days = (start.timestamp() + times) / 86400 + 2440587.5 - 2451545.
    return np.deg2rad((280.46061837 + SIDEREAL_DEG_PER_DAY * days) % 360)


def local_up(theta: np.ndarray, lat: float, lon: float) -> np.ndarray:
    lat_rad, lon_rad = np.deg2rad([lat, lon])
    phase = theta + lon_rad
    return np.column_stack((np.cos(lat_rad) * np.cos(phase), np.cos(lat_rad) * np.sin(phase),
                            np.full_like(theta, np.sin(lat_rad))))


def norm(vector: np.ndarray) -> np.ndarray:
    return np.sqrt(np.einsum("ij,ij->i", vector, vector))


def pair_min(sample: np.ndarray) -> np.ndarray:
    return np.minimum(sample[:-1], sample[1:])


def pair_max(sample: np.ndarray) -> np.ndarray:
    return np.maximum(sample[:-1], sample[1:])


def look(orbit: Orbit, up: np.ndarray, site_radius: float):
    ray = orbit.position - site_radius * up
    slant = norm(ray)
    elevation = np.arcsin(np.clip(np.einsum("ij,ij->i", ray, up) / slant, -1, 1))
    return ray, slant, elevation


def ground_bounds(orbit: Orbit, up: np.ndarray, site_radius: float, half_dt: np.ndarray):
    ray, slant, elevation = look(orbit, up, site_radius)
    speed = orbit.speed_km_s + OMEGA * site_radius
    range_padding = speed * half_dt
    range_lower = np.maximum(pair_min(slant) - range_padding, orbit.perigee_km - site_radius)
    # Distance to the nearer endpoint is at most half the cell. A unit ray
    # rotates no faster than relative speed divided by its length.
    ray_rate = speed / range_lower
    elevation_lower = pair_min(elevation) - (ray_rate + OMEGA) * half_dt
    return ray, slant, pair_max(slant) + range_padding, elevation_lower, ray_rate


def limb_distance(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    delta = b - a
    sq = np.einsum("ij,ij->i", delta, delta)
    u = np.divide(-np.einsum("ij,ij->i", a, delta), sq, out=np.zeros_like(sq), where=sq > 0)
    return norm(a + np.clip(u, 0, 1)[:, None] * delta)


def integer(value: float, name: str) -> int:
    if int(value) != value or value <= 0:
        raise ValueError(f"{name} must be a positive integer, got {value}")
    return int(value)


def capture_inputs(mission: dict, sensor: dict) -> tuple[float, float]:
    req = mission["observation_requirement"]
    elevation = max(0, sensor.get("min_elevation_angle_deg") or 0,
                    req.get("min_elevation_angle_deg") or 0)
    return math.radians(elevation), math.radians(sensor["field_of_view_deg"] / 2)


def off_nadir(orbit: Orbit, ray: np.ndarray, slant: np.ndarray) -> np.ndarray:
    return np.arccos(np.clip(np.einsum("ij,ij->i", ray, orbit.position) /
                             (slant * norm(orbit.position)), -1, 1))


def rebuild(raw: dict, label: str, include_control: bool = False):
    start = datetime.fromisoformat(raw["metadata"]["creation_time"])
    start = start.replace(tzinfo=timezone.utc) if start.tzinfo is None else start.astimezone(timezone.utc)
    horizon = integer(raw["metadata"]["duration"], "horizon")
    times = np.r_[np.arange(0, horizon, STEP), horizon]
    half_dt = np.diff(times) / 2
    theta = rotation(start, times)

    def iso(offset: int) -> str:
        return (start + timedelta(seconds=offset)).isoformat().replace("+00:00", "Z")

    def bounds(b: int, e: int) -> dict:
        return {"start": iso(b), "end": iso(e)}

    satellites = {s["id"]: s for s in raw["satellites"]}
    missions = {t["id"]: t for t in raw["missions"][:TASK_LIMIT]}
    if len(satellites) != len(raw["satellites"]) or len(missions) != TASK_LIMIT:
        raise ValueError(f"{label}: duplicate labels or incomplete mission prefix")
    orbits = {sid: orbit_at(s["orbital_params"], start, times) for sid, s in satellites.items()}
    sensors = {sid: s["observation_capability"]["sensors"][0] for sid, s in satellites.items()}
    storage = {sid: float(s["satellite_specs"]["max_data_storage_GB"])
               for sid, s in satellites.items()}
    if any(not math.isfinite(v) or v <= 0 for v in storage.values()):
        raise ValueError(f"{label}: invalid storage")

    windows = {"obs": [], "s2g": [], "isl": []}
    control = {"obs": windows["obs"], "s2g": [], "isl": []}
    rf_stats = {kind: {"geometric_seconds": 0, "closed_seconds": 0,
                       "seconds_by_nominal_bps": Counter()} for kind in ("s2g", "isl")}

    def account(kind: str, geometry: np.ndarray) -> None:
        rf_stats[kind]["geometric_seconds"] += int(np.sum((2 * half_dt)[geometry]))

    def record(kind: str, rate: int, b: int, e: int, **fields) -> None:
        windows[kind].append(dict(**fields, **bounds(b, e)))
        rf_stats[kind]["closed_seconds"] += e - b
        rf_stats[kind]["seconds_by_nominal_bps"][rate] += e - b

    up = local_up(theta, *SITES[0])
    mask_rad = math.radians(GROUND_MASK_DEG)
    for sid, orbit in orbits.items():
        _, _, worst_range, worst_el, _ = ground_bounds(orbit, up, RADIUS, half_dt)
        clear = worst_el >= mask_rad
        rates = mode_bps(S2G, bit_rate_limit(S2G, worst_range, np.maximum(worst_el, mask_rad)), clear)
        account("s2g", clear)
        for b, e, rate in segments(rates, times):
            record("s2g", rate, b, e, sat_id=sid, gs_id="gs1", bandwidth_gbps=rate / 1e9)
        if include_control:
            control["s2g"].extend(dict(sat_id=sid, gs_id="gs1", **bounds(b, e),
                                       bandwidth_gbps=CONSTANT_BPS["s2g"] / 1e9)
                                  for b, e in constant_segments(clear, rates, times))

    for s1, s2 in pairwise(orbits):
        a, b = orbits[s1], orbits[s2]
        distance = norm(a.position - b.position)
        if np.any(distance <= 0):
            raise ValueError(f"{label}: coincident adjacent spacecraft")
        worst_range = pair_max(distance) + (a.speed_km_s + b.speed_km_s) * half_dt
        # Every point of the moving segment moves by at most the larger endpoint displacement.
        limb = pair_min(limb_distance(a.position, b.position))
        clear = limb - max(a.speed_km_s, b.speed_km_s) * half_dt > RADIUS + LIMB_CLEARANCE_KM
        rates = mode_bps(ISL, bit_rate_limit(ISL, worst_range), clear)
        account("isl", clear)
        for begin, end, rate in segments(rates, times):
            record("isl", rate, begin, end, s1=s1, s2=s2, capacity_gbps=rate / 1e9)
        if include_control:
            control["isl"].extend(dict(s1=s1, s2=s2, **bounds(b, e),
                                       capacity_gbps=CONSTANT_BPS["isl"] / 1e9)
                                  for b, e in constant_segments(clear, rates, times))

    tasks = []
    for mid, mission in missions.items():
        req = mission["observation_requirement"]
        duration = integer(req["duration_s"], "capture duration")
        priority = integer(mission["priority"], "priority")
        if req.get("required_mode") or req.get("required_resolution") or mission.get("dependencies"):
            raise ValueError(f"{label}: unsupported nonempty mission constraints for {mid}")
        aid = mid + "_atom"
        tasks.append(dict(id=mid, priority=priority, arrival_time=iso(0), deadline=iso(horizon),
                          atomic_tasks=[dict(id=aid, duration=duration, vol_gb=PAYLOAD_BITS / 8e9)]))
        target = mission["target_location"]
        up = local_up(theta, target["latitude"], target["longitude"])
        site_radius = RADIUS + (target.get("altitude_km") or 0)
        for sid, orbit in orbits.items():
            if site_radius >= orbit.perigee_km:
                raise ValueError(f"{label}: target altitude exceeds the orbit lower bound")
            ray, slant, _, elevation, ray_rate = ground_bounds(orbit, up, site_radius, half_dt)
            el_min, off_max = capture_inputs(mission, sensors[sid])
            # The spacecraft radial direction also rotates, bounded by v_max/r_perigee.
            nadir_upper = pair_max(off_nadir(orbit, ray, slant)) + (
                ray_rate + orbit.speed_km_s / orbit.perigee_km) * half_dt
            for b, e, _ in segments((elevation >= el_min) & (nadir_upper <= off_max), times):
                if e - b >= duration:
                    windows["obs"].append(dict(atomic_task_id=aid, sat_id=sid, **bounds(b, e)))

    data = dict(instance_name=label, config=dict(start_utc=iso(0), step_seconds=STEP,
                downlink_guard_seconds=GUARD_SECONDS),
                satellites=[dict(id=s, storage_gb=storage[s]) for s in satellites],
                tasks=tasks, windows=windows,
                physics=dict(s2g_capacity_factor=S2G.net_fraction, isl_capacity_factor=ISL.net_fraction))
    mission_key = sorted(canonical({k: v for k, v in t.items() if k != "id"}).decode()
                         for t in missions.values())
    provenance = dict(horizon_seconds=horizon, start_utc=iso(0), scenario_id=raw["scenario_id"],
                      constellation_ids=list(satellites),
                      constellation_sha256=digest({s: o.elements for s, o in orbits.items()}),
                      mission_content_sha256=digest(mission_key),
                      target_set_sha256=digest(sorted({canonical(t["target_location"]).decode()
                                                       for t in missions.values()})),
                      window_sha256={key: digest(rows) for key, rows in windows.items()},
                      windows={key: len(rows) for key, rows in windows.items()}, rf=rf_stats)
    return data, provenance, (start, orbits, sensors, missions), (
        dict(data, windows=control) if include_control else None)


def direct_fits(windows: list[tuple[int, int, int]], ready: int, deadline: int,
                bits: int, guard: int) -> bool:
    """Exact single-radio feasibility with integer starts, split data and per-slot setup."""
    slots = [(max(b, ready), min(e, deadline), rate) for b, e, rate in windows
             if max(b, ready) + guard < min(e, deadline)]
    capacities = [(e - b - guard) * rate for b, e, rate in slots]
    if not slots or sum(capacities) < bits:
        return False
    if max(capacities) >= bits:
        return True
    # If no individual segment suffices, maximize deliverable bits at each
    # integer finish. For a given window the best restart term is a prefix max.
    # This handles overlapping alternative stations without counting them twice.
    origin = min(b for b, _, _ in slots)
    last = max(e for _, e, _ in slots)
    starts: dict[int, list[int]] = {}
    for i, (b, _, _) in enumerate(slots):
        starts.setdefault(b + guard + 1, []).append(i)
    best = [0] * (last - origin + 1)
    restart = [None] * len(slots)
    active: list[int] = []
    for finish in range(origin + 1, last + 1):
        active = [i for i in active if slots[i][1] >= finish] + starts.get(finish, [])
        value = best[finish - origin - 1]
        start = finish - guard - 1
        for i in active:
            rate = slots[i][2]
            candidate = best[start - origin] - rate * start
            restart[i] = candidate if restart[i] is None else max(restart[i], candidate)
            value = max(value, rate * (finish - guard) + restart[i])
        if value >= bits:
            return True
        best[finish - origin] = value
    return False


def net_rates(instance: dict, kind: str, contacts: list[tuple]) -> list[tuple[int, int, int]]:
    factor = scheduler.link_factor(instance, kind)
    return [(b, e, round(r * 1e9 * factor)) for _, b, e, r in contacts]


def capture_ready(instance: dict, task: dict) -> dict[str, int]:
    atom, = task["atoms"]
    ready: dict[str, int] = {}
    for sat, b, e in instance["obs"].get(atom["id"], ()):
        finish = max(b, task["arrival"]) + atom["duration"]
        if finish <= min(e, task["deadline"]):
            ready[sat] = min(ready.get(sat, finish), finish)
    return ready


def opportunities(instance: dict) -> tuple[set[str], set[str]]:
    guard = instance["downlink_guard_seconds"]
    rates = {s: net_rates(instance, "s2g", contacts)
             for s, contacts in instance["downlinks"].items()}
    imageable, possible = set(), set()
    for task in instance["tasks"]:
        atom, = task["atoms"]
        bits = round(8e9 * atom["volume"])
        ready = capture_ready(instance, task)
        if ready:
            imageable.add(task["id"])
        if any(instance["storage"][sat] + 1e-7 >= atom["volume"] and
               direct_fits(rates.get(sat, []), tm, task["deadline"], bits, guard)
               for sat, tm in ready.items()):
            possible.add(task["id"])
    return imageable, possible


def validate_execution(plans: list[scheduler.Plan], context: tuple, checked: set,
                       engineering: bool) -> None:
    start, orbits, sensors, missions = context
    for plan in plans:
        for _, sat, b, e, _ in plan.observations:
            key = ("obs", plan.task_id, sat, b, e)
            if key not in checked:
                t = np.arange(b, e + 1)
                x = orbit_at(orbits[sat].elements, start, t)
                mission = missions[plan.task_id]
                target = mission["target_location"]
                up = local_up(rotation(start, t), target["latitude"], target["longitude"])
                ray, slant, el = look(x, up, RADIUS + (target.get("altitude_km") or 0))
                el_min, off_max = capture_inputs(mission, sensors[sat])
                if not np.all((el >= el_min) & (off_nadir(x, ray, slant) <= off_max)):
                    raise ValueError(f"Executed capture violates camera geometry: {key}")
                checked.add(key)
        for sat, gs, b, e, rate, _ in plan.deliveries:
            key = ("s2g", sat, gs, b, e, rate)
            if key not in checked:
                t = np.arange(b, e + 1)
                x = orbit_at(orbits[sat].elements, start, t)
                _, slant, el = look(x, local_up(rotation(start, t), *SITES[0]), RADIUS)
                if (not np.all(el >= math.radians(GROUND_MASK_DEG)) or
                        (engineering and not np.all(
                            round(rate * 1e9) <= bit_rate_limit(S2G, slant, el)))):
                    raise ValueError(f"Executed S2G transfer violates the budget: {key}")
                checked.add(key)
        for sat, relay, b, e, rate, _ in plan.relays:
            key = ("isl", sat, relay, b, e, rate)
            if key not in checked:
                t = np.arange(b, e + 1)
                a, z = (positions(orbits[s].elements, start, t) for s in (sat, relay))
                if (not np.all(limb_distance(a, z) > RADIUS + LIMB_CLEARANCE_KM) or
                        (engineering and not np.all(
                            round(rate * 1e9) <= bit_rate_limit(ISL, norm(a - z))))):
                    raise ValueError(f"Executed ISL transfer violates the budget: {key}")
                checked.add(key)


def load_instance(path: Path) -> dict:
    instance = scheduler.load_instance(path, deadline_floor_seconds=1)
    instance["downlink_guard_seconds"] = instance["raw"]["config"]["downlink_guard_seconds"]
    return instance


def compare(path: Path, context: tuple, engineering: bool = True) -> tuple[dict, list[dict], dict]:
    instance = load_instance(path)
    imageable, direct = opportunities(instance)
    outcomes = {}
    schedules = {}
    checked: set = set()
    for arm, links in (("off", {}), ("on", instance["isl"])):
        view = dict(instance, isl=links)
        metrics, plans = scheduler.evaluate(view, policy="racs", weights=scheduler.REFERENCE_WEIGHTS,
                                            seed=0, order="lifetime")
        validate_execution(plans, context, checked, engineering)
        done = {p.task_id for p in plans}
        relayed = {p.task_id for p in plans if p.relays}
        needed = done - direct
        if not done <= imageable or not needed <= relayed or (arm == "off" and relayed):
            raise ValueError(f"{instance['name']}: inconsistent {arm} results")
        outcomes[arm] = (done, relayed, needed)
        metrics.pop("runtime_ms")  # Only deterministic results are saved.
        if not math.isfinite(metrics["congestion"]):
            metrics["congestion"] = None
        schedules[arm] = dict(metrics=metrics, plans=[asdict(p) for p in plans])

    off, _, _ = outcomes["off"]
    on, relayed, necessary = outcomes["on"]
    requests = [dict(request=t["id"], priority=t["priority"], payload_bits=round(8e9*t["atoms"][0]["volume"]),
                     imageable=t["id"] in imageable, direct_possible=t["id"] in direct,
                     completed_off=t["id"] in off, completed_on=t["id"] in on,
                     used_relay=t["id"] in relayed, relay_necessary=t["id"] in necessary)
                for t in instance["tasks"]]
    priority = {t["id"]: t["priority"] for t in instance["tasks"]}
    summary = dict(workload=instance["name"], satellites=instance["satellites"],
                   requests=len(requests), imageable=len(imageable), direct_ceiling=len(direct),
                   completed_off=len(off), completed_on=len(on), net_delta=len(on)-len(off),
                   gained_on=len(on-off), lost_on=len(off-on), relayed_on=len(relayed),
                   relay_necessary_on=len(necessary), relayed_direct_possible=len(relayed & direct),
                   priority_off=sum(priority[x] for x in off), priority_on=sum(priority[x] for x in on),
                   distinct_executed_intervals_checked=len(checked))
    return summary, requests, schedules


def isl_opportunity(instance: dict, observer: str, relay: str, ready: int,
                    deadline: int, bits: int) -> tuple[int, int]:
    links = [w for w in instance["isl"].get(observer, ()) if w[0] == relay]
    earliest, max_bits = deadline, 0
    for b, e, rate in net_rates(instance, "isl", links):
        start = max(b, ready)
        capacity = (min(e, deadline) - start) * rate
        max_bits = max(max_bits, capacity)
        if capacity >= bits:
            earliest = min(earliest, start + (bits + rate - 1) // rate)
    return earliest, max_bits


def pair_fits(instance: dict, observer: str, relay: str, ready: int,
              deadline: int, bits: int) -> bool:
    if min(instance["storage"][s] for s in (observer, relay)) + 1e-7 < bits / 8e9:
        return False
    relay_ready, _ = isl_opportunity(instance, observer, relay, ready, deadline, bits)
    return direct_fits(net_rates(instance, "s2g", instance["downlinks"].get(relay, [])),
                       relay_ready, deadline, bits, instance["downlink_guard_seconds"])


def route_comparison(routes: list[dict], constant: dict, budget: dict) -> list[dict]:
    tasks = {t["id"]: t for t in budget["tasks"]}
    rows = []
    for route in routes:
        tid = route["request"]
        task = tasks[tid]
        atom, = task["atoms"]
        bits = round(8e9 * atom["volume"])
        aid, observer, cap_b, cap_e, captured = route["captures"][0]
        source, relay, isl_b, isl_e, _, transferred = route["relay_transfers"][0]
        if (observer != source or aid != atom["id"] or cap_e - cap_b != atom["duration"]
                or round(8e9 * captured) != bits or round(8e9 * transferred) != bits
                or route.get("deadline_s", task["deadline"]) != task["deadline"]):
            raise ValueError(f"Unmatched route inputs for {tid}")
        same_capture = any(s == observer and b <= cap_b < cap_e <= e
                           for s, b, e in budget["obs"].get(aid, []))
        same_time_isl = any(b <= isl_b < isl_e <= e and (isl_e - isl_b) * rate >= bits
                            for b, e, rate in net_rates(budget, "isl", [
                                w for w in budget["isl"].get(observer, []) if w[0] == relay]))
        deadline = task["deadline"]
        ready = capture_ready(budget, task)
        earliest = ready.get(observer, deadline)
        const_ok = pair_fits(constant, observer, relay, earliest, deadline, bits)
        budget_ok = pair_fits(budget, observer, relay, earliest, deadline, bits)
        _, budget_isl_max = isl_opportunity(budget, observer, relay, earliest, deadline, bits)
        if budget_ok and not const_ok:
            raise ValueError(f"The constant-rate control should dominate the RF route for {tid}")
        any_pair = any(pair_fits(budget, s, r, time, deadline, bits)
                       for s, time in ready.items()
                       for r in sorted({w[0] for w in budget["isl"].get(s, ())}))
        rows.append(dict(request=tid, observer=observer, relay=relay,
                         reported_necessary=route["no_direct_opportunity"],
                         same_capture_in_common_mask=same_capture,
                         exact_isl_slot_fits_budget=same_time_isl,
                         budget_max_single_isl_segment_bits=budget_isl_max,
                         retimed_budget_isl_payload_fits=budget_isl_max >= bits,
                         retimed_constant_same_pair=const_ok, retimed_budget_same_pair=budget_ok,
                         rate_only_same_pair_loss=const_ok and not budget_ok,
                         retimed_budget_any_pair=any_pair))
    return rows


def read_prior_routes(path: Path) -> list[dict]:
    if sha256(path) != PRIOR_ROUTES_SHA:
        raise ValueError("Expected the pinned original 10-second archived relay log")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    selected = [r for r in rows if (r["case"], r["profile"], r["mode"], r["policy"], r["isl"]) ==
                ("twenty", 0.0, "shared", "racs", 1)]
    if len(selected) != 10 or sum(r["no_direct_opportunity"] for r in selected) != 8:
        raise ValueError("Archived demo20 shared-pass relay cases do not match the reference")
    return selected


def protocol() -> dict:
    return {
        "id": "racs-deterministic-link-budget-v1",
        "claim_boundary": "Controlled engineering simulation, not field validation, calibrated equipment, "
                          "spectrum planning, operational availability or an optimal scheduling proof.",
        "selection": "Retain pinned demo and output_re_s3 cities_01; add cities_02, output_s1 dist0 and "
                     "output_s3 dist0/dist1. First 100 missions in source order. No outcome filtering. "
                     "Some workloads share an identical constellation and are not independent campaigns.",
        "source": dict(dataset_revision=REVISION, demo_commit=COMMIT, archive_sha256=ARCHIVES),
        "references": REFERENCES,
        "environment": dict(python=platform.python_version(), numpy=np.__version__),
        "geometry": dict(step_seconds=STEP, earth_radius_km=RADIUS, mu_km3_s2=MU,
                         site_lat_lon_deg=SITES[0], s2g_min_elevation_deg=GROUND_MASK_DEG,
                         isl_limb_clearance_km=LIMB_CLEARANCE_KM,
                         isl_pairs="Adjacent spacecraft in provider order, symmetric link",
                         propagation="Existing two-body Kepler model; mean sidereal spherical Earth "
                         "rotation, UTC as UT1, no J2/polar motion. Rebuild all contacts. Imaging: first "
                         "sensor; full FOV as nadir cone, max(0, sensor and mission elevation limits).",
                         cell_bound="For each 10 s cell use either nearest endpoint plus v_max*dt/2; "
                         "range and limb via distance Lipschitz bounds, angles via summed unit-vector "
                         "angular-rate bounds. Merge only contiguous same-rate cells.",
                         independent_check="Recompute model geometry and RF for all executed intervals "
                         "at every integer second, including endpoints."),
        "radio": dict(s2g=asdict(S2G), isl=asdict(ISL),
                      formula="FSPL=20log10(4*pi*r*f/c); C/N0=EIRP+G/T-FSPL-fixed-atmosphere-10log10(k); "
                      "nominal rate <= 10^((C/N0-Eb/N0_required-reserve)/10), rounded down to a listed "
                      "net-of-FEC information-rate tier before the capacity fraction; zero below lowest.",
                      assumptions="5 W RF, antenna gains, 500 K ISL receive noise, 8 dB Eb/N0, 3 dB "
                      "fixed aggregate pointing/polarization/implementation loss and rate tiers are "
                      "hypothetical. 25 dB/K ground G/T is deliberately below the NASA 2024 NSN example "
                      "range 30.5-37.8 dB/K. Directional antennas assumed acquired and trackable. "
                      "S2G atmosphere uses illustrative 0.5 dB/sin(elevation), not a P.618 site-specific "
                      "weather prediction. ISL has no weather term. 3 dB design reserve is separate "
                      "from fixed loss. Frequency examples are not spectrum assignments. "
                      "Payload fractions 0.80 and 0.85 are inherited operational derates, not extra dB. "
                      "No antenna slew, detailed attitude, interference, Doppler, weather availability, "
                      "battery or thermal constraints; spectrum/modem feasibility is not asserted."),
        "scheduler": dict(policy="full_racs", weights=scheduler.REFERENCE_WEIGHTS, order="lifetime",
                          seed=0, payload_bits=PAYLOAD_BITS, payload_gb=PAYLOAD_BITS/8e9,
                          release="scenario start", deadline="scenario end", task_limit=TASK_LIMIT,
                          guard_s_per_s2g_booking=GUARD_SECONDS, guard_s_per_isl_booking=0,
                          rule="Shared S2G, payload splits across rate segments; each reservation pays "
                          "one setup, no carry-over at rate changes. One ground antenna, one activity "
                          "per spacecraft at a time. Provider storage; native RACS six candidates and "
                          "one-hop store-and-forward fallback, whole ISL payload inside one segment. "
                          "Off removes only ISL; on can alter admissions and cause gains or losses."),
        "necessity": "For every eligible observer, test earliest capture finish and provider storage, "
                     "then exact integer-time direct capacity on an empty schedule, using the same "
                     "payload, deadline, net rates, setup and split-booking rules. Earliest readiness "
                     "dominates later capture. A delivered route is necessary iff it used ISL and "
                     "this direct oracle fails. The direct ceiling is not a joint schedule or a "
                     "claim about unmodeled physical contacts.",
    }


def verify_cache(cache: Path) -> None:
    meta = json.loads((cache / "hf_dataset_api.json").read_bytes())
    if meta.get("id") != "Ethan19YQ/EOS-Bench" or meta.get("sha") != REVISION:
        raise ValueError("Unexpected EOS-Bench cache identity or revision")
    for name, expected in ARCHIVES.items():
        if sha256(cache / "archives" / name) != expected:
            raise ValueError(f"Archive digest mismatch: {name}")


def write_csv(path: Path, rows: list[dict]) -> None:
    with path.open("x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(data_root: Path, cache: Path, output: Path, include_control: bool = False,
        prior_routes: Path | None = None) -> None:
    if prior_routes is not None and not include_control:
        raise ValueError("The prior-route audit requires the matched constant-rate control")
    historical = read_prior_routes(prior_routes) if prior_routes is not None else []
    verify_cache(cache)
    selected = []
    for label, subset, name, satellites, missions, expected in WORKLOADS:
        source = (data_root / subset / name if name == DEMO else cache / "extracted" / subset / name)
        if sha256(source) != expected:
            raise ValueError(f"Scenario digest mismatch: {source}")
        selected.append((label, source, satellites, missions, expected))
    if output.resolve().is_relative_to(ROOT) or output.resolve().is_relative_to(data_root.resolve()):
        raise ValueError("Use a fresh output directory outside the repository and source data")
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    design = protocol()
    if include_control:
        design["matched_control"] = dict(
            source="build_geometry_replication.py nominal rates and full_track_physics.json derates",
            nominal_bps=CONSTANT_BPS,
            effective_bps={k: round(CONSTANT_BPS[k] * v.net_fraction)
                           for k, v in (("s2g", S2G), ("isl", ISL))},
            match="Use identical geometric masks, capture/release/deadline, segment boundaries, "
                  "resources, setup, derates, splitting and scheduler. At a geometric-clear outage "
                  "segment, the engineering arm has zero service; the constant arm retains service.",
            route_diagnostic="Ignore contention; fix reported observer and directed relay pair, "
                             "allow capture and later transfers to retime anywhere in common masks. "
                             "Check exact original ISL slot separately. Prior logged cases are not "
                             "a matched scheduling comparison against the engineering results.",
            prior_routes=(dict(file=str(prior_routes.resolve()), sha256=PRIOR_ROUTES_SHA,
                               filter="twenty, profile 0, shared, racs, isl on")
                          if prior_routes else None))
    write_json(output / "protocol.json", design)

    summary, inputs, control_summary = [], [], []
    signatures = set()
    for label, source, satellite_count, mission_count, expected in selected:
        raw = json.loads(source.read_bytes())
        if (len(raw["satellites"]), len(raw["missions"])) != (satellite_count, mission_count):
            raise ValueError(f"{label}: source counts do not match the frozen selection")
        data, entry, context, control_data = rebuild(raw, label, include_control)
        del raw
        if entry["mission_content_sha256"] in signatures:
            raise ValueError(f"{label}: duplicate selected mission content independent of IDs/order")
        signatures.add(entry["mission_content_sha256"])
        folder = output / label
        folder.mkdir()
        write_json(folder / "instance.json", data)
        row, requests, schedules = compare(folder / "instance.json", context)
        write_json(folder / "schedules.json", schedules)
        write_csv(folder / "requests.csv", requests)
        artifacts = ["instance.json", "schedules.json", "requests.csv"]
        if control_data is not None:
            write_json(folder / "constant_instance.json", control_data)
            constant_row, constant_requests, constant_schedules = compare(
                folder / "constant_instance.json", context, engineering=False)
            write_json(folder / "constant_schedules.json", constant_schedules)
            write_csv(folder / "constant_requests.csv", constant_requests)
            const, budget = (load_instance(folder / n)
                             for n in ("constant_instance.json", "instance.json"))
            const_direct = {r["request"] for r in constant_requests if r["direct_possible"]}
            routes = [dict(request=p["task_id"], captures=p["observations"],
                           relay_transfers=p["relays"], no_direct_opportunity=p["task_id"] not in const_direct)
                      for p in constant_schedules["on"]["plans"] if p["relays"]]
            route_rows = route_comparison(routes, const, budget)
            prior_rows = route_comparison(historical, const, budget) if label == "demo20" else []
            write_json(folder / "route_comparison.json", dict(matched_control=route_rows, historical=prior_rows))
            artifacts.extend(("constant_instance.json", "constant_schedules.json",
                              "constant_requests.csv", "route_comparison.json"))
            entry["constant_window_sha256"] = {k: digest(w) for k, w in control_data["windows"].items()}
            control_summary.append(dict(
                workload=label, imageable=row["imageable"],
                constant_direct_ceiling=constant_row["direct_ceiling"], budget_direct_ceiling=row["direct_ceiling"],
                constant_off=constant_row["completed_off"], constant_on=constant_row["completed_on"],
                constant_relayed=constant_row["relayed_on"], constant_necessary=constant_row["relay_necessary_on"],
                budget_off=row["completed_off"], budget_on=row["completed_on"],
                budget_relayed=row["relayed_on"], budget_necessary=row["relay_necessary_on"],
                matched_relay_route_loss=sum(r["rate_only_same_pair_loss"] for r in route_rows)))
        entry.update(workload=label, file=str(source.resolve()), source_sha256=expected,
                     source_missions=mission_count, selected_missions=TASK_LIMIT,
                     artifacts={name: sha256(folder / name) for name in artifacts})
        write_json(folder / "input.json", entry)
        inputs.append(entry)
        summary.append(row)
        print(f"{label}: {row['completed_off']} -> {row['completed_on']}; "
              f"{row['relayed_on']} relayed, {row['relay_necessary_on']} necessary", flush=True)

    write_csv(output / "summary.csv", summary)
    topline = ["protocol.json", "summary.csv"]
    if control_summary:
        write_csv(output / "matched_control.csv", control_summary)
        topline.append("matched_control.csv")
    write_json(output / "manifest.json", dict(inputs=inputs,
               code_sha256={p.name: sha256(p) for p in
                            (Path(__file__), ROOT/"scripts/matched_scheduler.py",
                             ROOT/"scripts/build_geometry_replication.py",
                             ROOT/"scripts/parameter_registry.py")},
               output_sha256={name: sha256(output / name) for name in topline}))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=DATA, help="Paper 3 local data root")
    parser.add_argument("--eos-cache", type=Path, default=CACHE, help="Pinned local EOS-Bench cache")
    parser.add_argument("--output-dir", type=Path, default=Path("/tmp/racs-link-budget-audit"),
                        help="Fresh private output directory (must not exist)")
    parser.add_argument("--matched-control", action="store_true",
                        help="Evaluate the geometry-matched archived constant-rate control")
    parser.add_argument("--prior-routes", type=Path,
                        help="Optional pinned 10 s prior executed_relays.jsonl for the demo20 route audit")
    args = parser.parse_args()
    run(args.data_root, args.eos_cache, args.output_dir, args.matched_control, args.prior_routes)


if __name__ == "__main__":
    main()
