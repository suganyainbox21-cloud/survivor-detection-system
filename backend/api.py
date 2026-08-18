"""
api.py
------
REST API layer for the AI-Based Multi-Sensor Survivor Detection & Rescue
Prioritization System, built on FastAPI.

Supports isolated multi-operation (multi-incident) execution via an
in-memory operations registry (`operations: Dict[str, ScenarioState]`).

Wires sensor_simulator.py -> fusion_engine.py so that every GET request
reflects freshly-simulated, freshly-fused data: each call to /operations/{op_id}/victims
or /operations/{op_id}/queue advances the running scenario by one sensor cycle,
re-runs the fusion engine over a short rolling window of recent readings (for
smoothing), and returns the current state.
"""

from __future__ import annotations

import uuid
import random
import math
import asyncio
from datetime import datetime, timezone
from typing import Optional, Dict
from collections import defaultdict, deque

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel

from models import (
    GPSCoordinate,
    RescueTeamStatus,
    TeamAvailability,
    SensorType,
    VictimProfile,
    ADMIN_PRIORITY_TEMPLATES,
    TeamMember,
    MemberStatus,
)
from sensor_simulator import SensorSimulator
from sensor_simulator import DROPOUT_BATTERY_THRESHOLD_PCT as LOW_BATTERY_WARNING_PCT
from fusion_engine import (
    fuse_all,
    rank_victims,
    TriageClass,
    HazardContext,
)
from dataclasses import replace as _dataclass_replace
from rescue_dispatch import RescueDispatchAgent, SECONDS_PER_ADVANCE_STEP, haversine_distance_m, EARTH_RADIUS_M
from alert_dispatch import NetworkAlertDispatcher
import db
import scenario_loader
from scenario_loader import ScenarioConfig, ScenarioNotFoundError, ScenarioConfigError, build_custom_scenario


# --------------------------------------------------------------------------- #
# App setup
# --------------------------------------------------------------------------- #

app = FastAPI(
    title="Survivor Detection & Rescue Prioritization API",
    description="AI-based multi-sensor fusion and triage system with Multi-Operation Isolation",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],       # dev-friendly for the local dashboard frontend
    allow_methods=["*"],
    allow_headers=["*"],
)

db.init_db()  # idempotent - creates the SQLite schema on first import

HISTORY_CYCLES = 3   # number of recent cycles kept per victim for fusion smoothing
SENSORS_PER_CYCLE = len(list(SensorType))
HISTORY_MAXLEN = HISTORY_CYCLES * SENSORS_PER_CYCLE  # each cycle emits one reading per sensor type

DEFAULT_SCENARIO_ID = "himalaya_avalanche"
TRACKED_MEMBER_SAMPLE_SIZE = 8

_FIRST_NAMES = ["Arjun", "Priya", "Karthik", "Deepa", "Ravi", "Meena", "Suresh", "Divya", "Vikram", "Anitha"]
_LAST_NAMES = ["Kumar", "Raj", "Iyer", "Reddy", "Pillai", "Menon", "Sharma", "Rao", "Das"]

NEAREST_SUGGESTION_COUNT = 5
MEMBER_WALK_SPEED_MPS = 1.2
MEMBER_ARRIVAL_THRESHOLD_M = 5.0
SECONDS_PER_COMMANDER_POLL = 4.0
MAX_RECENT_ARRIVALS = 30


def _bearing_deg(a: GPSCoordinate, b: GPSCoordinate) -> float:
    lat1, lon1 = math.radians(a.latitude), math.radians(a.longitude)
    lat2, lon2 = math.radians(b.latitude), math.radians(b.longitude)
    dlon = lon2 - lon1
    x = math.sin(dlon) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


_COMPASS_POINTS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def _compass_label(bearing_deg: float) -> str:
    index = round(bearing_deg / 45.0) % 8
    return _COMPASS_POINTS[index]


def _move_along_bearing(loc: GPSCoordinate, bearing_deg: float, distance_m: float) -> GPSCoordinate:
    lat1 = math.radians(loc.latitude)
    lon1 = math.radians(loc.longitude)
    brg = math.radians(bearing_deg)
    ang_dist = distance_m / EARTH_RADIUS_M

    lat2 = math.asin(math.sin(lat1) * math.cos(ang_dist) + math.cos(lat1) * math.sin(ang_dist) * math.cos(brg))
    lon2 = lon1 + math.atan2(
        math.sin(brg) * math.sin(ang_dist) * math.cos(lat1),
        math.cos(ang_dist) - math.sin(lat1) * math.sin(lat2),
    )
    return GPSCoordinate(latitude=math.degrees(lat2), longitude=math.degrees(lon2), altitude_m=loc.altitude_m)


# --------------------------------------------------------------------------- #
# In-memory scenario state
# --------------------------------------------------------------------------- #

class ScenarioState:
    def __init__(self):
        self.simulator: Optional[SensorSimulator] = None
        self.running: bool = False
        self.started_at: Optional[str] = None
        self.cycle_count: int = 0
        self.history: dict = defaultdict(lambda: deque(maxlen=HISTORY_MAXLEN))
        self.config: Optional[ScenarioConfig] = None
        self.rescue_teams: list = []
        self.team_members: dict = {}   # team_id -> list[TeamMember], the tracked sample
        self.recent_member_arrivals: list = []
        self.dispatch_agent: RescueDispatchAgent = RescueDispatchAgent()
        self.alert_dispatcher: NetworkAlertDispatcher = NetworkAlertDispatcher()
        self.session_id: Optional[str] = None
        self.custom_operational_events: list = []
        self.lock = asyncio.Lock()

    def _default_teams(self, config: ScenarioConfig) -> list:
        origin = config.site_origin
        return [
            RescueTeamStatus(
                team_id=t.team_id,
                team_name=t.team_name,
                location=GPSCoordinate(
                    latitude=origin.latitude + t.lat_offset,
                    longitude=origin.longitude + t.lon_offset,
                    altitude_m=origin.altitude_m,
                ),
                availability=TeamAvailability.AVAILABLE,
                members=t.members,
            )
            for t in config.rescue_team_templates
        ]

    def _spawn_tracked_members(self, team: RescueTeamStatus, count: int) -> list:
        rng = random.Random(f"{team.team_id}:{count}")
        members = []
        for i in range(count):
            lat_jitter = rng.uniform(-0.0003, 0.0003)
            lon_jitter = rng.uniform(-0.0003, 0.0003)
            full_name = f"{rng.choice(_FIRST_NAMES)} {rng.choice(_LAST_NAMES)}"
            members.append(TeamMember(
                member_id=f"{team.team_id}-M{i + 1:03d}",
                callsign=f"{team.team_name} #{i + 1}",
                team_id=team.team_id,
                full_name=full_name,
                role="Leader" if i == 0 else "Rescuer",
                location=GPSCoordinate(
                    latitude=team.location.latitude + lat_jitter,
                    longitude=team.location.longitude + lon_jitter,
                    altitude_m=team.location.altitude_m,
                ),
            ))
        return members

    def resize_team_roster(self, team_id: str, new_member_count: int) -> RescueTeamStatus:
        team = next((t for t in self.rescue_teams if t.team_id == team_id), None)
        if team is None:
            raise ValueError(f"Unknown team_id '{team_id}'")
        if new_member_count < 0:
            raise ValueError("member count cannot be negative")

        target_tracked = min(new_member_count, TRACKED_MEMBER_SAMPLE_SIZE)
        current = self.team_members.get(team_id, [])

        if target_tracked < len(current):
            droppable = [m for m in current if m.status == MemberStatus.HOLD]
            to_drop = len(current) - target_tracked
            if len(droppable) < to_drop:
                raise ValueError(
                    f"Cannot shrink tracked roster below {len(current) - len(droppable)} members - "
                    f"{len(current) - len(droppable)} are currently EN_ROUTE/ARRIVED. Wait for them to resolve."
                )
            non_hold = [m for m in current if m.status != MemberStatus.HOLD]
            hold = [m for m in current if m.status == MemberStatus.HOLD]
            self.team_members[team_id] = non_hold + hold[: max(0, target_tracked - len(non_hold))]
        elif target_tracked > len(current):
            additional = self._spawn_tracked_members(team, target_tracked - len(current))
            for offset, m in enumerate(additional):
                m.member_id = f"{team_id}-M{len(current) + offset + 1:03d}"
                m.callsign = f"{team.team_name} #{len(current) + offset + 1}"
            self.team_members[team_id] = current + additional

        team.members = new_member_count
        return team

    def advance_team_members(self) -> list:
        victim_locations = {v.victim_id: v.location for v in self.config.victims}
        newly_arrived = []

        for members in self.team_members.values():
            for m in members:
                if m.status != MemberStatus.EN_ROUTE or not m.assigned_victim_id:
                    continue
                target_loc = victim_locations.get(m.assigned_victim_id)
                if target_loc is None:
                    continue

                distance_m = haversine_distance_m(m.location, target_loc)
                if distance_m <= MEMBER_ARRIVAL_THRESHOLD_M:
                    m.status = MemberStatus.ARRIVED
                    m.last_updated = datetime.now(timezone.utc).isoformat()
                    newly_arrived.append(m)
                    self.recent_member_arrivals.append({
                        "member_id": m.member_id,
                        "callsign": m.callsign,
                        "victim_id": m.assigned_victim_id,
                        "arrived_at": m.last_updated,
                    })
                    self.recent_member_arrivals = self.recent_member_arrivals[-MAX_RECENT_ARRIVALS:]
                    continue

                step_m = min(MEMBER_WALK_SPEED_MPS * SECONDS_PER_COMMANDER_POLL, distance_m)
                bearing = _bearing_deg(m.location, target_loc)
                m.location = _move_along_bearing(m.location, bearing, step_m)
                m.last_updated = datetime.now(timezone.utc).isoformat()

        return newly_arrived

    def start(
        self,
        scenario_id: str = DEFAULT_SCENARIO_ID,
        seed: Optional[int] = None,
        enable_degradation: bool = True,
        enable_solar_charging: bool = False,
        custom_config: Optional[ScenarioConfig] = None,
    ):
        config = custom_config if custom_config is not None else scenario_loader.load_scenario(scenario_id)

        enable_water_sensor = any(
            v.initial_water_level_cm > 0 or v.water_rising_rate_cm_per_cycle > 0
            for v in config.victims
        )
        enable_water_flow_sensor = any(
            v.initial_water_flow_ms > 0 for v in config.victims
        )

        self.config = config
        self.simulator = SensorSimulator(
            config.victims,
            seed=seed,
            enable_degradation=enable_degradation,
            enable_water_sensor=enable_water_sensor,
            enable_water_flow_sensor=enable_water_flow_sensor,
            enable_solar_charging=enable_solar_charging,
            site_environment=config.site_environment,
        )
        self.running = True
        self.started_at = datetime.now(timezone.utc).isoformat()
        self.cycle_count = 0
        self.history = defaultdict(lambda: deque(maxlen=HISTORY_MAXLEN))
        self.rescue_teams = self._default_teams(config)
        self.team_members = {
            t.team_id: self._spawn_tracked_members(t, min(t.members, TRACKED_MEMBER_SAMPLE_SIZE))
            for t in self.rescue_teams
        }
        self.dispatch_agent = RescueDispatchAgent(position=config.site_origin)
        self.alert_dispatcher = NetworkAlertDispatcher(seed=seed)

        self.session_id = str(uuid.uuid4())
        db.create_session(
            session_id=self.session_id,
            seed=seed,
            enable_degradation=enable_degradation,
            victim_count=config.victim_count,
            started_at=self.started_at,
            scenario_id=config.scenario_id,
            scenario_name=config.name,
        )

    def reset(self):
        self.simulator = None
        self.running = False
        self.started_at = None
        self.cycle_count = 0
        self.history = defaultdict(lambda: deque(maxlen=HISTORY_MAXLEN))
        self.config = None
        self.rescue_teams = []
        self.team_members = {}
        self.recent_member_arrivals = []
        self.dispatch_agent = RescueDispatchAgent()
        self.alert_dispatcher = NetworkAlertDispatcher()
        self.session_id = None
        self.custom_operational_events = []

    def tick(self):
        if not self.running or self.simulator is None:
            raise RuntimeError("Scenario is not running. Call POST /scenario/start first.")
        readings = self.simulator.generate_cycle()
        self.cycle_count += 1
        for r in readings:
            self.history[r.victim_id].append(r)

        if self.session_id:
            fusion_results = self.fuse_current()
            db.log_detection_cycle(
                session_id=self.session_id,
                cycle=self.cycle_count,
                readings=readings,
                fusion_results_by_victim=fusion_results,
            )

    def current_readings_by_victim(self) -> dict:
        return {vid: list(buf) for vid, buf in self.history.items()}

    def _live_hazard_by_victim(self) -> dict:
        base_hazards = self.config.hazards if self.config else {}
        water_now = self.simulator.water_report() if self.simulator else {}
        water_flow_now = self.simulator.water_flow_report() if self.simulator else {}
        rain_now = self.simulator.rain_report() if self.simulator else {}
        soil_now = self.simulator.soil_report() if self.simulator else {}
        seismic_now = self.simulator.seismic_report() if self.simulator else {}
        tilt_now = self.simulator.tilt_report() if self.simulator else {}
        temp_now = self.simulator.temperature_report() if self.simulator else {}
        humidity_now = self.simulator.humidity_report() if self.simulator else {}
        imu_now = self.simulator.imu_report() if self.simulator else {}
        live_hazards = {}
        for vid, hazard in base_hazards.items():
            node = self.simulator.nodes.get(vid) if self.simulator else None
            rising_rate = node.victim.water_rising_rate_cm_per_cycle if node else 0.0
            live_hazards[vid] = _dataclass_replace(
                hazard,
                water_level_cm=water_now.get(vid, hazard.water_level_cm),
                water_rising_rate_cm_per_cycle=rising_rate,
                water_flow_ms=water_flow_now.get(vid, hazard.water_flow_ms),
                rainfall_mm_hr=rain_now.get("rainfall_mm_hr", hazard.rainfall_mm_hr),
                soil_moisture_pct=soil_now.get("soil_moisture_pct", hazard.soil_moisture_pct),
                vibration_mm_s=seismic_now.get("vibration_mm_s", hazard.vibration_mm_s),
                aftershock_active=seismic_now.get("aftershock_active", hazard.aftershock_active),
                tilt_deg=tilt_now.get("tilt_deg", hazard.tilt_deg),
                ambient_temp_c=temp_now.get("ambient_temp_c", hazard.ambient_temp_c),
                humidity_pct=humidity_now.get("humidity_pct", hazard.humidity_pct),
                kit_disturbed=imu_now.get(vid, {}).get("kit_disturbed", hazard.kit_disturbed),
            )
        return live_hazards

    def fuse_current(self) -> dict:
        readings_by_victim = self.current_readings_by_victim()
        for v in self.config.victims:
            readings_by_victim.setdefault(v.victim_id, [])
        return fuse_all(readings_by_victim, hazard_by_victim=self._live_hazard_by_victim())

    def _dispatch_alerts(self, ranked: list) -> list:
        new_alerts = []
        for r in ranked:
            if r.triage_class != TriageClass.HIGH:
                continue
            battery_pct = self.simulator.battery_report().get(r.victim_id, 100.0) if self.simulator else 100.0
            record = self.alert_dispatcher.send_alert(
                victim_id=r.victim_id,
                triage_class=r.triage_class.value,
                sps=r.sps,
                battery_pct=battery_pct,
                current_cycle=self.cycle_count,
            )
            if record is not None:
                new_alerts.append(record)
                if self.session_id:
                    db.log_network_alert(self.session_id, record.to_dict())
        return new_alerts

    def scenario_meta(self) -> dict:
        meta = {
            "running": self.running,
            "started_at": self.started_at,
            "cycle": self.cycle_count,
            "victim_count": len(self.config.victims) if self.config else 0,
        }
        if self.config:
            meta["scenario_id"] = self.config.scenario_id
            meta["scenario_name"] = self.config.name
            meta["site_label"] = self.config.site_label
            meta["site_origin"] = {
                "latitude": self.config.site_origin.latitude,
                "longitude": self.config.site_origin.longitude,
                "altitude_m": self.config.site_origin.altitude_m,
            }
        return meta

    def get_operational_events(self) -> dict:
        if not self.running or self.simulator is None or self.config is None:
            return {
                "events": [],
                "summary": {
                    "critical": 0, "warning": 0, "info": 0, "dispatch": 0,
                    "safety": 0, "arrival": 0, "system": 0, "total": 0,
                },
                "operation_status": {
                    "active_teams_count": 0,
                    "teams_en_route": 0,
                    "teams_available": 0,
                    "teams_arrived": 0,
                    "active_missions_count": 0,
                    "high_priority_victims_count": 0,
                    "system_status": "Standby",
                    "communication_status": "Offline",
                },
                "recent_activities": [],
            }

        events = []

        def add_event(ev):
            events.append(ev)

        for ev in self.custom_operational_events:
            add_event(ev)

        fusion_results = self.fuse_current()
        ranked = rank_victims(fusion_results.values())

        for r in ranked:
            sev = "CRITICAL" if r.triage_class == TriageClass.HIGH else ("WARNING" if r.triage_class == TriageClass.MEDIUM else "INFO")
            add_event({
                "id": f"det:{self.session_id}:{r.victim_id}:{self.cycle_count}",
                "timestamp": self.started_at or datetime.now(timezone.utc).isoformat(),
                "time": self.started_at or datetime.now(timezone.utc).isoformat(),
                "severity": sev,
                "type": "Victim Detected",
                "message": f"Victim {r.victim_id} evaluated with {r.triage_class.value} Priority (SPS {r.sps:.1f})",
                "source": "Fusion Engine",
                "target": "Commander",
                "victim_id": r.victim_id,
                "action_type": "view_victim",
                "action_label": "View Victim",
                "action_url": f"victims.html?victim_id={r.victim_id}",
                "category": "system",
            })

        for team_id, members in self.team_members.items():
            for m in members:
                if m.assigned_victim_id:
                    assigned_time = m.assigned_at or self.started_at or datetime.now(timezone.utc).isoformat()
                    add_event({
                        "id": f"assign:{self.session_id}:{m.member_id}:{m.assigned_victim_id}",
                        "timestamp": assigned_time,
                        "time": assigned_time,
                        "severity": "DISPATCH",
                        "type": "Team Assigned",
                        "message": f"{m.callsign} assigned to Victim {m.assigned_victim_id} (Status: {m.status.value.upper()})",
                        "source": "Commander",
                        "target": m.callsign,
                        "victim_id": m.assigned_victim_id,
                        "team_id": m.team_id,
                        "member_id": m.member_id,
                        "callsign": m.callsign,
                        "action_type": "view_team",
                        "action_label": "View Team",
                        "action_url": "teams.html",
                        "category": "dispatch",
                    })

                    if m.status in (MemberStatus.EN_ROUTE, MemberStatus.ARRIVED):
                        add_event({
                            "id": f"go:{self.session_id}:{m.member_id}:{m.assigned_victim_id}",
                            "timestamp": assigned_time,
                            "time": assigned_time,
                            "severity": "DISPATCH",
                            "type": "GO Command",
                            "message": f"GO command issued to {m.callsign} for Victim {m.assigned_victim_id}",
                            "source": "Commander",
                            "target": m.callsign,
                            "victim_id": m.assigned_victim_id,
                            "team_id": m.team_id,
                            "member_id": m.member_id,
                            "callsign": m.callsign,
                            "action_type": "view_mission",
                            "action_label": "View Mission",
                            "action_url": "commander.html",
                            "category": "dispatch",
                        })

        for t in self.rescue_teams:
            if t.assigned_victim_id and t.availability == TeamAvailability.EN_ROUTE:
                t_time = t.last_updated or self.started_at or datetime.now(timezone.utc).isoformat()
                add_event({
                    "id": f"team_auto_disp:{self.session_id}:{t.team_id}:{t.assigned_victim_id}",
                    "timestamp": t_time,
                    "time": t_time,
                    "severity": "DISPATCH",
                    "type": "Team Assigned",
                    "message": f"Team {t.team_name} auto-dispatched to Victim {t.assigned_victim_id} (ETA {t.eta_minutes:.1f}m)",
                    "source": "Auto-Dispatch",
                    "target": t.team_name,
                    "victim_id": t.assigned_victim_id,
                    "team_id": t.team_id,
                    "action_type": "view_team",
                    "action_label": "View Team",
                    "action_url": "teams.html",
                    "category": "dispatch",
                })

        for a in self.recent_member_arrivals:
            arr_time = a.get("arrived_at") or datetime.now(timezone.utc).isoformat()
            add_event({
                "id": f"arr:{self.session_id}:{a.get('member_id')}:{a.get('victim_id')}:{arr_time}",
                "timestamp": arr_time,
                "time": arr_time,
                "severity": "ARRIVAL",
                "type": "Team Arrived",
                "message": f"Team {a.get('callsign', 'Rescuer')} reached Victim {a.get('victim_id')}",
                "source": "Wearable",
                "target": "Commander",
                "victim_id": a.get("victim_id"),
                "member_id": a.get("member_id"),
                "callsign": a.get("callsign"),
                "action_type": "view_victim",
                "action_label": "View Victim",
                "action_url": f"victims.html?victim_id={a.get('victim_id')}",
                "category": "arrival",
            })
            add_event({
                "id": f"rescued:{self.session_id}:{a.get('victim_id')}:{arr_time}",
                "timestamp": arr_time,
                "time": arr_time,
                "severity": "ARRIVAL",
                "type": "Victim Rescued",
                "message": f"Victim {a.get('victim_id')} secured and marked as rescued by {a.get('callsign', 'Rescue Team')}",
                "source": "Field Team",
                "target": "Command Center",
                "victim_id": a.get("victim_id"),
                "member_id": a.get("member_id"),
                "callsign": a.get("callsign"),
                "action_type": "view_victim",
                "action_label": "View Victim",
                "action_url": f"victims.html?victim_id={a.get('victim_id')}",
                "category": "arrival",
            })

        tilt = self.simulator.tilt_report()
        if tilt.get("shift_event") or tilt.get("tilt_deg", 0.0) >= 12.0:
            deg = tilt.get("tilt_deg", 0.0)
            add_event({
                "id": f"safety_tilt:{self.session_id}:{int(deg)}",
                "timestamp": self.started_at or datetime.now(timezone.utc).isoformat(),
                "time": self.started_at or datetime.now(timezone.utc).isoformat(),
                "severity": "CRITICAL",
                "type": "Safety Warning",
                "message": f"Structure tilt warning ({deg:.1f}°) — Unstable ground/debris collapse danger",
                "source": "Sensors (Inclinometer)",
                "target": "Commander, Teams",
                "action_type": "view_hardware",
                "action_label": "View Hardware",
                "action_url": "hardware.html",
                "category": "safety",
            })

        seismic = self.simulator.seismic_report()
        if seismic.get("aftershock_active") or seismic.get("vibration_mm_s", 0.0) >= 8.0:
            vib = seismic.get("vibration_mm_s", 0.0)
            add_event({
                "id": f"safety_seismic:{self.session_id}:{int(vib)}",
                "timestamp": self.started_at or datetime.now(timezone.utc).isoformat(),
                "time": self.started_at or datetime.now(timezone.utc).isoformat(),
                "severity": "CRITICAL",
                "type": "Safety Warning",
                "message": f"Aftershock active ({vib:.1f} mm/s PGV) — Structural risk elevated, hold non-essential movements",
                "source": "Sensors (Seismic)",
                "target": "Commander, Teams",
                "action_type": "view_hardware",
                "action_label": "View Hardware",
                "action_url": "hardware.html",
                "category": "safety",
            })

        soil = self.simulator.soil_report()
        if soil.get("soil_moisture_pct", 0.0) >= 60.0:
            pct = soil.get("soil_moisture_pct", 0.0)
            add_event({
                "id": f"safety_soil:{self.session_id}:{int(pct // 10)}",
                "timestamp": self.started_at or datetime.now(timezone.utc).isoformat(),
                "time": self.started_at or datetime.now(timezone.utc).isoformat(),
                "severity": "WARNING",
                "type": "Safety Warning",
                "message": f"Soil saturation at {pct:.0f}% — Slope instability & landslide risk elevated",
                "source": "Sensors (Soil Probes)",
                "target": "Commander, Teams",
                "action_type": "view_hardware",
                "action_label": "View Hardware",
                "action_url": "hardware.html",
                "category": "safety",
            })

        rain = self.simulator.rain_report()
        if rain.get("rainfall_mm_hr", 0.0) >= 25.0:
            rf = rain.get("rainfall_mm_hr", 0.0)
            add_event({
                "id": f"safety_rain:{self.session_id}:{int(rf // 10)}",
                "timestamp": self.started_at or datetime.now(timezone.utc).isoformat(),
                "time": self.started_at or datetime.now(timezone.utc).isoformat(),
                "severity": "WARNING",
                "type": "Safety Warning",
                "message": f"Heavy rainfall ({rf:.1f} mm/hr) — Rapid water accumulation hazard",
                "source": "Sensors (Rain Gauge)",
                "target": "Commander, Teams",
                "action_type": "view_hardware",
                "action_label": "View Hardware",
                "action_url": "hardware.html",
                "category": "safety",
            })

        temp = self.simulator.temperature_report()
        if temp.get("ambient_temp_c", 20.0) <= 5.0:
            amb = temp.get("ambient_temp_c", 20.0)
            add_event({
                "id": f"safety_temp:{self.session_id}:{int(amb)}",
                "timestamp": self.started_at or datetime.now(timezone.utc).isoformat(),
                "time": self.started_at or datetime.now(timezone.utc).isoformat(),
                "severity": "WARNING",
                "type": "Safety Warning",
                "message": f"Low ambient temperature ({amb:.1f}°C) — Hypothermia risk for trapped survivors",
                "source": "Weather Station",
                "target": "Commander, Teams",
                "action_type": "view_hardware",
                "action_label": "View Hardware",
                "action_url": "hardware.html",
                "category": "safety",
            })

        imu = self.simulator.imu_report()
        for vid, imu_info in imu.items():
            if imu_info.get("kit_disturbed"):
                add_event({
                    "id": f"safety_imu:{self.session_id}:{vid}",
                    "timestamp": self.started_at or datetime.now(timezone.utc).isoformat(),
                    "time": self.started_at or datetime.now(timezone.utc).isoformat(),
                    "severity": "WARNING",
                    "type": "Safety Warning",
                    "message": f"Sensor kit disturbed for Victim {vid} — Shift or external motion detected",
                    "source": "IMU Sensor",
                    "target": "Commander, Teams",
                    "victim_id": vid,
                    "action_type": "view_victim",
                    "action_label": "View Victim",
                    "action_url": f"victims.html?victim_id={vid}",
                    "category": "safety",
                })

        battery = self.simulator.battery_report()
        for vid, pct in battery.items():
            if pct < LOW_BATTERY_WARNING_PCT:
                add_event({
                    "id": f"bat:{self.session_id}:{vid}:{int(pct // 5)}",
                    "timestamp": self.started_at or datetime.now(timezone.utc).isoformat(),
                    "time": self.started_at or datetime.now(timezone.utc).isoformat(),
                    "severity": "WARNING",
                    "type": "Sensor Warning",
                    "message": f"Battery low ({pct:.1f}%) on Node {vid} — Sensor reading reliability degraded",
                    "source": "Power Management",
                    "target": "Hardware Ops",
                    "victim_id": vid,
                    "action_type": "view_hardware",
                    "action_label": "View Hardware",
                    "action_url": "hardware.html",
                    "category": "system",
                })

        events.sort(key=lambda e: e["timestamp"], reverse=True)

        critical_count = sum(1 for e in events if e["severity"] == "CRITICAL")
        warning_count = sum(1 for e in events if e["severity"] == "WARNING")
        info_count = sum(1 for e in events if e["severity"] == "INFO")
        dispatch_count = sum(1 for e in events if e["severity"] == "DISPATCH")
        safety_count = sum(1 for e in events if e["category"] == "safety")
        arrival_count = sum(1 for e in events if e["category"] == "arrival")
        system_count = sum(1 for e in events if e["category"] == "system")

        all_members = [m for members in self.team_members.values() for m in members]
        en_route = sum(1 for m in all_members if m.status == MemberStatus.EN_ROUTE)
        available = sum(1 for m in all_members if m.status == MemberStatus.HOLD)
        arrived = sum(1 for m in all_members if m.status == MemberStatus.ARRIVED)
        high_pri_victims = sum(1 for f in fusion_results.values() if f.triage_class == TriageClass.HIGH)
        active_missions = len({m.assigned_victim_id for m in all_members if m.assigned_victim_id and m.status == MemberStatus.EN_ROUTE})

        team_event_types = {"Team Assigned", "GO Command", "Team Arrived", "Victim Rescued", "Safety Warning"}
        recent_activities = [e for e in events if e["type"] in team_event_types][:10]

        return {
            "events": events,
            "summary": {
                "critical": critical_count,
                "warning": warning_count,
                "info": info_count,
                "dispatch": dispatch_count,
                "safety": safety_count,
                "arrival": arrival_count,
                "system": system_count,
                "total": len(events),
            },
            "operation_status": {
                "active_teams_count": len(all_members) or len(self.rescue_teams),
                "teams_en_route": en_route,
                "teams_available": available,
                "teams_arrived": arrived,
                "active_missions_count": active_missions,
                "high_priority_victims_count": high_pri_victims,
                "system_status": "Degradation Active" if (self.simulator and self.simulator.enable_degradation) else "All Systems Operational",
                "communication_status": "Mesh & GSM Link Active",
            },
            "recent_activities": recent_activities,
        }


# --------------------------------------------------------------------------- #
# Operations Registry & Helpers
# --------------------------------------------------------------------------- #

operations: Dict[str, ScenarioState] = {}


class _StateProxy:
    """Compatibility proxy delegating to the most recently active operation."""
    def __getattr__(self, name):
        if operations:
            latest_op = list(operations.values())[-1]
            return getattr(latest_op, name)
        raise AttributeError(f"No active operation for state.{name}")

    def __setattr__(self, name, value):
        if operations:
            latest_op = list(operations.values())[-1]
            setattr(latest_op, name, value)
        else:
            super().__setattr__(name, value)


state = _StateProxy()


def _get_operation(operation_id: Optional[str] = None, not_running_status: int = 409) -> ScenarioState:
    if operation_id is not None:
        op = operations.get(operation_id)
        if op is None:
            if not operations:
                raise HTTPException(
                    status_code=not_running_status,
                    detail="Scenario is not running. Call POST /scenario/start first.",
                )
            raise HTTPException(
                status_code=404,
                detail=f"Unknown operation_id: {operation_id}",
            )
        return op
    else:
        if not operations:
            raise HTTPException(
                status_code=not_running_status,
                detail="Scenario is not running. Call POST /scenario/start first.",
            )
        return list(operations.values())[-1]


def _op_id(op: ScenarioState, operation_id: Optional[str] = None) -> str:
    if operation_id:
        return operation_id
    for k, v in operations.items():
        if v is op:
            return k
    return "default"


def _require_running(op: ScenarioState):
    if not op.running or op.simulator is None:
        raise HTTPException(
            status_code=409,
            detail="Scenario is not running. Call POST /scenario/start first.",
        )


def _auto_dispatch(op: ScenarioState, queue: list) -> None:
    assigned_ids = {t.assigned_victim_id for t in op.rescue_teams if t.assigned_victim_id}
    needs_rescue = [
        r for r in queue
        if r.triage_class in (TriageClass.HIGH, TriageClass.MEDIUM, TriageClass.LOW)
        and r.victim_id not in assigned_ids
    ]
    for team in op.rescue_teams:
        if team.availability != TeamAvailability.AVAILABLE:
            continue
        if not needs_rescue:
            break
        victim = needs_rescue.pop(0)
        team.assigned_victim_id = victim.victim_id
        team.availability = TeamAvailability.EN_ROUTE
        team.eta_minutes = round(8 + 4 * (victim.hazard_multiplier - 1.0) * 10, 1)
        team.last_updated = datetime.now(timezone.utc).isoformat()

        if op.session_id:
            db.log_rescue_status_event(
                session_id=op.session_id,
                event_type="team_dispatched",
                team_id=team.team_id,
                victim_id=team.assigned_victim_id,
                availability=team.availability.value,
                eta_minutes=team.eta_minutes,
                timestamp=team.last_updated,
                notes=f"{team.team_name} dispatched to {victim.victim_id} ({victim.triage_class.value})",
            )


# --------------------------------------------------------------------------- #
# Request/response models
# --------------------------------------------------------------------------- #

class ScenarioStartRequest(BaseModel):
    scenario: str = DEFAULT_SCENARIO_ID   # scenario_id, matches a scenarios/*.json file
    operation_id: Optional[str] = None
    seed: Optional[int] = None
    enable_degradation: bool = True
    enable_solar_charging: bool = False


class RescueAdvanceRequest(BaseModel):
    seconds: float = SECONDS_PER_ADVANCE_STEP
    steps: int = 1


class SetTargetRequest(BaseModel):
    victim_id: str


class ManualMoveRequest(BaseModel):
    bearing_deg: float
    distance_m: float


class AddVictimRequest(BaseModel):
    victim_id: Optional[str] = None
    label: str
    status: str
    latitude: float
    longitude: float
    altitude_m: Optional[float] = None
    burial_depth_m: Optional[float] = None
    consciousness: Optional[str] = None
    mobility: Optional[str] = None
    injury_notes: Optional[str] = None
    notes: Optional[str] = None
    age: Optional[int] = None
    gender: Optional[str] = None


class AddUnassignedMemberRequest(BaseModel):
    person_id: str
    full_name: str
    role: Optional[str] = "Rescuer"
    badge_id: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    dob: Optional[str] = None
    gender: Optional[str] = None
    status: Optional[str] = "Active"
    address: Optional[str] = None


class ResizeRosterRequest(BaseModel):
    member_count: int


class AssignMemberRequest(BaseModel):
    member_id: str
    victim_id: str


class AssignTeamMemberRequest(BaseModel):
    member_id: str
    target_team_id: str
    role: Optional[str] = None


class CreateScenarioRequest(BaseModel):
    hazard_type: str
    victim_count: int
    latitude: float
    longitude: float
    altitude_m: Optional[float] = None
    scenario_name: Optional[str] = None
    seed: Optional[int] = None
    enable_degradation: bool = True
    operation_id: Optional[str] = None


class AddPersonnelRequest(BaseModel):
    full_name: str
    role: str
    dob: Optional[str] = None
    gender: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None
    status: str = "Active"
    badge_id: Optional[str] = None


class TeamMemberAssignment(BaseModel):
    person_id: str
    role_on_team: Optional[str] = None


class CreateAdminTeamRequest(BaseModel):
    team_name: str
    team_type: Optional[str] = None
    description: Optional[str] = None
    members: list[TeamMemberAssignment] = []


# --------------------------------------------------------------------------- #
# Global & Operations Registry Endpoints
# --------------------------------------------------------------------------- #

@app.get("/health")
def health():
    return {"status": "ok", "time": datetime.now(timezone.utc).isoformat()}


@app.get("/scenarios")
def list_scenarios():
    return {"scenarios": scenario_loader.available_scenarios()}


@app.get("/operations")
def list_operations():
    """List all currently active operations on the backend."""
    active_ops = []
    for op_id, op in operations.items():
        meta = op.scenario_meta()
        active_ops.append({
            "operation_id": op_id,
            "session_id": op.session_id,
            "running": op.running,
            "started_at": op.started_at,
            "cycle": op.cycle_count,
            "victim_count": meta.get("victim_count", 0),
            "scenario_id": meta.get("scenario_id"),
            "scenario_name": meta.get("scenario_name"),
            "site_label": meta.get("site_label"),
            "active_teams_count": len(op.rescue_teams),
        })
    return {"operations": active_ops}


@app.post("/scenario/start")
def scenario_start(req: ScenarioStartRequest = ScenarioStartRequest()):
    """Create and start a new isolated operation run."""
    op_id = req.operation_id.strip() if (req.operation_id and req.operation_id.strip()) else f"op-{uuid.uuid4().hex[:8]}"
    op = ScenarioState()
    try:
        op.start(
            scenario_id=req.scenario,
            seed=req.seed,
            enable_degradation=req.enable_degradation,
            enable_solar_charging=req.enable_solar_charging,
        )
    except ScenarioNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ScenarioConfigError as e:
        raise HTTPException(status_code=422, detail=f"Invalid scenario config: {e}")

    operations[op_id] = op
    return {"status": "started", "operation_id": op_id, **op.scenario_meta()}


@app.post("/operations/{operation_id}/stop")
@app.post("/operations/{operation_id}/reset")
def stop_operation(operation_id: str):
    """Tear down and remove an operation instance from memory."""
    op = _get_operation(operation_id)
    op.reset()
    operations.pop(operation_id, None)
    return {"operation_id": operation_id, "status": "stopped"}


@app.post("/scenario/reset")
def scenario_reset(operation_id: Optional[str] = None):
    """Reset all active operations or a specific operation."""
    if operation_id:
        if operation_id in operations:
            operations[operation_id].reset()
            del operations[operation_id]
        return {"status": "reset", "operation_id": operation_id, "running": False}
    for op in list(operations.values()):
        op.reset()
    operations.clear()
    return {"status": "reset", "running": False, **ScenarioState().scenario_meta()}


# --------------------------------------------------------------------------- #
# Admin / Org Registry Endpoints (Persistent in SQLite, Unscoped)
# --------------------------------------------------------------------------- #

@app.post("/admin/personnel/add")
def admin_add_personnel(req: AddPersonnelRequest):
    person_id = f"P{uuid.uuid4().hex[:6].upper()}"
    db.add_personnel(
        person_id=person_id, full_name=req.full_name, role=req.role, dob=req.dob,
        gender=req.gender, phone=req.phone, email=req.email, address=req.address,
        status=req.status, badge_id=req.badge_id,
    )
    return {"person_id": person_id, "created": True}


@app.get("/admin/personnel")
def admin_list_personnel():
    return {"personnel": db.list_personnel()}


@app.post("/admin/scenario/create")
def admin_create_scenario(req: CreateScenarioRequest):
    """Build a custom scenario and start it under a new isolated operation."""
    try:
        config = scenario_loader.build_custom_scenario(
            hazard_type=req.hazard_type,
            victim_count=req.victim_count,
            site_origin=GPSCoordinate(latitude=req.latitude, longitude=req.longitude, altitude_m=req.altitude_m),
            scenario_name=req.scenario_name,
            seed=req.seed,
        )
    except ScenarioConfigError as e:
        raise HTTPException(status_code=422, detail=str(e))

    op_id = req.operation_id.strip() if (req.operation_id and req.operation_id.strip()) else f"op-{uuid.uuid4().hex[:8]}"
    op = ScenarioState()
    op.start(
        seed=req.seed,
        enable_degradation=req.enable_degradation,
        custom_config=config,
    )
    operations[op_id] = op

    db.log_admin_scenario(
        scenario_ref_id=config.scenario_id, scenario_name=config.name,
        hazard_type=req.hazard_type, victim_count=req.victim_count,
        latitude=req.latitude, longitude=req.longitude,
    )

    return {"created": True, "operation_id": op_id, **op.scenario_meta()}


@app.get("/admin/scenarios")
def admin_list_scenarios():
    return {"scenarios": db.list_admin_scenarios()}


@app.post("/admin/teams/create")
def admin_create_team(req: CreateAdminTeamRequest):
    team_ref_id = f"T{uuid.uuid4().hex[:6].upper()}"
    db.create_admin_team(team_ref_id=team_ref_id, team_name=req.team_name,
                          team_type=req.team_type, description=req.description)
    for m in req.members:
        db.add_team_member(team_ref_id=team_ref_id, person_id=m.person_id, role_on_team=m.role_on_team)
    return {"team_ref_id": team_ref_id, "created": True}


@app.get("/admin/teams")
def admin_list_teams():
    return {"teams": db.list_admin_teams()}


# --------------------------------------------------------------------------- #
# Operation-Scoped and Root Live Scenario Endpoints
# --------------------------------------------------------------------------- #

@app.post("/admin/victims/add")
@app.post("/operations/{operation_id}/admin/victims/add")
def admin_add_victim(req: AddVictimRequest, operation_id: Optional[str] = None):
    op = _get_operation(operation_id, not_running_status=400)
    if not op.running or op.simulator is None or op.config is None:
        raise HTTPException(status_code=400, detail="No scenario is running in this operation.")

    template = ADMIN_PRIORITY_TEMPLATES.get(req.status.upper())
    if template is None:
        raise HTTPException(
            status_code=422,
            detail=f"status must be one of {list(ADMIN_PRIORITY_TEMPLATES.keys())}, got {req.status!r}",
        )

    victim_id = req.victim_id.strip() if req.victim_id and req.victim_id.strip() else None
    if not victim_id:
        idx = len(op.config.victims) + 1
        while f"V{idx}" in op.simulator.nodes:
            idx += 1
        victim_id = f"V{idx}"

    if victim_id in op.simulator.nodes:
        raise HTTPException(status_code=409, detail=f"Victim id '{victim_id}' already exists in this operation")

    burial_depth = float(req.burial_depth_m) if req.burial_depth_m is not None else float(template["burial_depth_m"])

    note_parts = []
    if template.get("notes"):
        note_parts.append(template["notes"])
    if req.notes and req.notes != template.get("notes"):
        note_parts.append(req.notes)
    if req.injury_notes:
        note_parts.append(f"Injuries: {req.injury_notes}")
    if req.consciousness:
        note_parts.append(f"Consciousness: {req.consciousness}")
    if req.mobility:
        note_parts.append(f"Mobility: {req.mobility}")
    if req.age is not None:
        note_parts.append(f"Age: {req.age}")
    if req.gender:
        note_parts.append(f"Gender: {req.gender}")
    formatted_notes = " | ".join(note_parts) if note_parts else template["notes"]

    victim = VictimProfile(
        victim_id=victim_id,
        label=req.label,
        status=template["status"],
        location=GPSCoordinate(latitude=req.latitude, longitude=req.longitude, altitude_m=req.altitude_m),
        burial_depth_m=burial_depth,
        signature_range=template["signature_range"],
        notes=formatted_notes,
        age=req.age,
        gender=req.gender,
        consciousness=req.consciousness,
        mobility=req.mobility,
        injury_notes=req.injury_notes,
    )

    try:
        op.simulator.add_victim(victim)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))

    if victim not in op.config.victims:
        op.config.victims.append(victim)

    op.config.hazards[victim.victim_id] = HazardContext(burial_depth_m=burial_depth)

    if op.session_id:
        db.log_rescue_status_event(
            session_id=op.session_id,
            event_type="victim_added",
            victim_id=victim.victim_id,
            notes=f"🆕 New victim {victim.victim_id} ({victim.label}) registered with status {req.status.upper()}.",
        )
        db.update_session_victim_count(op.session_id, len(op.config.victims))

    op.custom_operational_events.append({
        "id": f"reg_victim:{op.session_id}:{victim.victim_id}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "time": datetime.now(timezone.utc).isoformat(),
        "severity": "CRITICAL" if req.status.upper() == "HIGH" else ("WARNING" if req.status.upper() == "MEDIUM" else "INFO"),
        "type": "Victim Detected",
        "message": f"🆕 New victim {victim.victim_id} ({victim.label}) registered in operation",
        "source": "Triage Entry",
        "target": "Commander",
        "victim_id": victim.victim_id,
        "action_type": "view_victim",
        "action_label": "View Victim",
        "action_url": f"victims.html?victim_id={victim.victim_id}",
        "category": "system",
    })

    return {
        "added": True,
        "victim_id": victim.victim_id,
        "status": req.status.upper(),
        "victim_count": len(op.config.victims),
        "victim": victim.to_dict(),
    }


@app.post("/admin/team-members/add-unassigned")
@app.post("/operations/{operation_id}/admin/team-members/add-unassigned")
def admin_add_unassigned_member(req: AddUnassignedMemberRequest, operation_id: Optional[str] = None):
    op = _get_operation(operation_id, not_running_status=400)
    if not op.running or op.config is None:
        raise HTTPException(status_code=400, detail="No scenario is running in this operation.")

    member_id = f"UN-{req.person_id}" if not req.person_id.startswith("UN-") else req.person_id

    existing_members = [m for members in op.team_members.values() for m in members]
    if any(m.member_id == member_id or (m.personnel_id and m.personnel_id == req.person_id) for m in existing_members):
        raise HTTPException(status_code=409, detail=f"Team member '{member_id}' or personnel '{req.person_id}' is already registered in this operation.")

    origin = op.config.site_origin
    member = TeamMember(
        member_id=member_id,
        callsign=f"{req.full_name} ({req.role or 'Staff'})",
        team_id="UNASSIGNED",
        location=GPSCoordinate(latitude=origin.latitude, longitude=origin.longitude, altitude_m=origin.altitude_m),
        full_name=req.full_name,
        role=req.role or "Rescuer",
        status=MemberStatus.HOLD,
        assigned_victim_id=None,
        assigned_at=None,
        personnel_id=req.person_id,
    )

    op.team_members.setdefault("UNASSIGNED", []).append(member)

    if op.session_id:
        db.log_rescue_status_event(
            session_id=op.session_id,
            event_type="member_registered",
            team_id="UNASSIGNED",
            notes=f"🆕 New team member registered: {member.full_name} (unassigned pool).",
        )

    op.custom_operational_events.append({
        "id": f"reg_member:{op.session_id}:{member.member_id}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "time": datetime.now(timezone.utc).isoformat(),
        "severity": "INFO",
        "type": "Personnel Registered",
        "message": f"🆕 New team member registered: {member.full_name} (unassigned)",
        "source": "Roster Management",
        "target": "Commander",
        "member_id": member.member_id,
        "callsign": member.callsign,
        "team_id": "UNASSIGNED",
        "action_type": "view_team",
        "action_label": "View Team",
        "action_url": "commander.html",
        "category": "dispatch",
    })

    return {
        "added": True,
        "operation_id": _op_id(op, operation_id),
        "member": member.to_dict(),
    }


@app.post("/commander/team/assign-member")
@app.post("/operations/{operation_id}/commander/team/assign-member")
def commander_assign_member_to_team(req: AssignTeamMemberRequest, operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)

    target_team = next((t for t in op.rescue_teams if t.team_id == req.target_team_id), None)
    if target_team is None:
        raise HTTPException(status_code=404, detail=f"Unknown team '{req.target_team_id}'")

    found_member: Optional[TeamMember] = None
    old_team_id: Optional[str] = None
    for tid, members in list(op.team_members.items()):
        for m in members:
            if m.member_id == req.member_id:
                found_member = m
                old_team_id = tid
                break
        if found_member:
            break

    if found_member is None:
        raise HTTPException(status_code=404, detail=f"Unknown team member '{req.member_id}'")

    if old_team_id != req.target_team_id:
        if old_team_id in op.team_members and found_member in op.team_members[old_team_id]:
            op.team_members[old_team_id].remove(found_member)
        op.team_members.setdefault(req.target_team_id, []).append(found_member)

    found_member.team_id = req.target_team_id
    if req.role:
        found_member.role = req.role
    found_member.callsign = f"{target_team.team_name} - {found_member.full_name or found_member.member_id}"
    found_member.last_updated = datetime.now(timezone.utc).isoformat()
    target_team.members = max(target_team.members, len(op.team_members[req.target_team_id]))

    if op.session_id:
        db.log_rescue_status_event(
            session_id=op.session_id,
            event_type="member_reassigned",
            team_id=req.target_team_id,
            notes=f"Member {found_member.full_name or found_member.member_id} assigned to team {target_team.team_name}.",
        )

    return {
        "assigned": True,
        "operation_id": _op_id(op, operation_id),
        "team_id": req.target_team_id,
        "member": found_member.to_dict(),
    }


@app.post("/admin/teams/{team_id}/roster")
@app.post("/operations/{operation_id}/admin/teams/{team_id}/roster")
def admin_resize_roster(team_id: str, req: ResizeRosterRequest, operation_id: Optional[str] = None):
    op = _get_operation(operation_id, not_running_status=400)
    if not op.running:
        raise HTTPException(status_code=400, detail="No scenario is running in this operation.")
    try:
        team = op.resize_team_roster(team_id, req.member_count)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return {
        "team": team.to_dict(),
        "tracked_members": [m.to_dict() for m in op.team_members.get(team_id, [])],
    }


@app.get("/victims")
@app.get("/operations/{operation_id}/victims")
def get_victims(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    op.tick()

    fusion_results = op.fuse_current()
    readings_by_victim = op.current_readings_by_victim()
    battery_report = op.simulator.battery_report()
    power_report = op.simulator.power_report()
    imu_report = op.simulator.imu_report()

    def _nearest_member_distance_m(victim_location) -> Optional[float]:
        all_members = [m for members in op.team_members.values() for m in members]
        if not all_members:
            return None
        return min(haversine_distance_m(victim_location, m.location) for m in all_members)

    victims_payload = []
    for v in op.config.victims:
        vid = v.victim_id
        latest_by_sensor = {}
        readings = readings_by_victim.get(vid, [])
        for r in readings[::-1]:
            key = r.sensor_type.value
            if key not in latest_by_sensor:
                latest_by_sensor[key] = {
                    "value": r.value,
                    "unit": r.unit,
                    "confidence": r.confidence,
                    "noisy": r.noisy,
                    "timestamp": r.timestamp,
                }
        fusion = fusion_results[vid]
        location = readings[-1].location if readings else v.location
        nearest_dist = _nearest_member_distance_m(location)
        victims_payload.append({
            "victim_id": vid,
            "location": {
                "latitude": location.latitude,
                "longitude": location.longitude,
                "altitude_m": location.altitude_m,
            },
            "nearest_team_member_distance_m": round(nearest_dist, 1) if nearest_dist is not None else None,
            "sensors": latest_by_sensor,
            "sensor_node_online": len(readings) > 0,
            "battery_pct": battery_report.get(vid, 100.0),
            "charging": power_report.get(vid, {}).get("charging", False),
            "kit_disturbed": imu_report.get(vid, {}).get("kit_disturbed", False),
            "fusion": fusion.to_dict(),
        })

    return {
        "operation_id": _op_id(op, operation_id),
        "scenario": op.scenario_meta(),
        "victims": victims_payload,
    }


@app.get("/battery")
@app.get("/operations/{operation_id}/battery")
def get_battery(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    report = op.simulator.battery_report()
    return {
        "operation_id": _op_id(op, operation_id),
        "scenario": op.scenario_meta(),
        "battery": [
            {"victim_id": vid, "battery_pct": pct, "low_battery": pct < LOW_BATTERY_WARNING_PCT}
            for vid, pct in report.items()
        ],
    }


@app.get("/rain")
@app.get("/operations/{operation_id}/rain")
def get_rain(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    report = op.simulator.rain_report()
    return {"operation_id": _op_id(op, operation_id), "scenario": op.scenario_meta(), **report}


@app.get("/soil")
@app.get("/operations/{operation_id}/soil")
def get_soil(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    report = op.simulator.soil_report()
    return {"operation_id": _op_id(op, operation_id), "scenario": op.scenario_meta(), **report}


@app.get("/seismic")
@app.get("/operations/{operation_id}/seismic")
def get_seismic(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    report = op.simulator.seismic_report()
    return {"operation_id": _op_id(op, operation_id), "scenario": op.scenario_meta(), **report}


@app.get("/tilt")
@app.get("/operations/{operation_id}/tilt")
def get_tilt(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    report = op.simulator.tilt_report()
    return {"operation_id": _op_id(op, operation_id), "scenario": op.scenario_meta(), **report}


@app.get("/fusion-config")
@app.get("/operations/{operation_id}/fusion-config")
def get_fusion_config(operation_id: Optional[str] = None):
    import fusion_engine as fe
    return {
        "confidence_weights": {
            "radar": fe.WEIGHT_RADAR, "thermal": fe.WEIGHT_THERMAL, "acoustic": fe.WEIGHT_ACOUSTIC,
            "co2": fe.WEIGHT_CO2, "camera": fe.WEIGHT_CAMERA,
        },
        "triage_thresholds_pct": {
            "high": fe.HIGH_THRESHOLD_PCT, "tap_high_min": fe.TAP_HIGH_MIN_PCT,
            "medium": fe.MEDIUM_THRESHOLD_PCT, "low": fe.LOW_THRESHOLD_PCT,
        },
        "hazard_multiplier_cap": fe.HAZARD_MULTIPLIER_CAP,
    }


@app.get("/environment")
@app.get("/operations/{operation_id}/environment")
def get_environment(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    report = {
        **op.simulator.temperature_report(),
        **op.simulator.humidity_report(),
    }
    return {"operation_id": _op_id(op, operation_id), "scenario": op.scenario_meta(), **report}


@app.get("/power")
@app.get("/operations/{operation_id}/power")
def get_power(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    report = op.simulator.power_report()
    return {
        "operation_id": _op_id(op, operation_id),
        "scenario": op.scenario_meta(),
        "daylight": op.simulator.is_daylight(),
        "power": [
            {"victim_id": vid, **info}
            for vid, info in report.items()
        ],
    }


@app.get("/queue")
@app.get("/operations/{operation_id}/queue")
def get_queue(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    op.tick()

    fusion_results = op.fuse_current()
    ranked = rank_victims(fusion_results.values())
    new_alerts = op._dispatch_alerts(ranked)

    queue_payload = [
        {
            "rank": i + 1,
            "victim_id": r.victim_id,
            "triage_class": r.triage_class.value,
            "confidence_pct": round(r.confidence_pct, 2),
            "sps": round(r.sps, 2),
            "hazard_multiplier": round(r.hazard_multiplier, 3),
            "tapping_detected": r.tapping_detected,
            "location": {
                "latitude": r.location.latitude,
                "longitude": r.location.longitude,
                "altitude_m": r.location.altitude_m,
            } if r.location else None,
            "notes": r.notes,
        }
        for i, r in enumerate(ranked)
    ]

    return {
        "operation_id": _op_id(op, operation_id),
        "scenario": op.scenario_meta(),
        "queue": queue_payload,
        "new_alerts": [a.to_dict() for a in new_alerts],
    }


@app.get("/commander/overview")
@app.get("/operations/{operation_id}/commander/overview")
def commander_overview(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    op.tick()
    newly_arrived = op.advance_team_members()

    for m in newly_arrived:
        if op.session_id:
            db.log_rescue_status_event(
                session_id=op.session_id, event_type="member_arrived",
                team_id=m.team_id, victim_id=m.assigned_victim_id,
                notes=f"{m.callsign} reached {m.assigned_victim_id}.",
            )

    fusion_results = op.fuse_current()
    ranked = rank_victims(fusion_results.values())

    victims_payload = [
        {
            "victim_id": r.victim_id,
            "triage_class": r.triage_class.value,
            "confidence_pct": round(r.confidence_pct, 2),
            "sps": round(r.sps, 2),
            "location": {
                "latitude": r.location.latitude,
                "longitude": r.location.longitude,
                "altitude_m": r.location.altitude_m,
            } if r.location else None,
        }
        for r in ranked
    ]

    members_payload = [
        m.to_dict()
        for team_id, members in op.team_members.items()
        for m in members
    ]

    return {
        "operation_id": _op_id(op, operation_id),
        "scenario": op.scenario_meta(),
        "victims": victims_payload,
        "team_members": members_payload,
        "newly_arrived": [m.to_dict() for m in newly_arrived],
    }


@app.get("/commander/nearest/{member_id}")
@app.get("/operations/{operation_id}/commander/nearest/{member_id}")
def commander_nearest_victims(member_id: str, operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)

    member = next(
        (m for members in op.team_members.values() for m in members if m.member_id == member_id),
        None,
    )
    if member is None:
        raise HTTPException(status_code=404, detail=f"Unknown team member '{member_id}'")

    fusion_results = op.fuse_current()
    ranked = rank_victims(fusion_results.values())

    candidates = []
    for r in ranked:
        if r.location is None:
            continue
        distance_m = haversine_distance_m(member.location, r.location)
        candidates.append({
            "victim_id": r.victim_id,
            "triage_class": r.triage_class.value,
            "confidence_pct": round(r.confidence_pct, 2),
            "sps": round(r.sps, 2),
            "distance_m": round(distance_m, 1),
            "distance_label": f"{distance_m / 1000:.2f} km" if distance_m >= 1000 else f"{distance_m:.0f} m",
        })

    candidates.sort(key=lambda c: c["distance_m"])

    return {
        "operation_id": _op_id(op, operation_id),
        "member": member.to_dict(),
        "suggestions": candidates[:NEAREST_SUGGESTION_COUNT],
    }


@app.post("/commander/assign")
@app.post("/operations/{operation_id}/commander/assign")
def commander_assign(req: AssignMemberRequest, operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)

    member = next(
        (m for members in op.team_members.values() for m in members if m.member_id == req.member_id),
        None,
    )
    if member is None:
        raise HTTPException(status_code=404, detail=f"Unknown team member '{req.member_id}'")
    if not any(v.victim_id == req.victim_id for v in op.config.victims):
        raise HTTPException(status_code=404, detail=f"Unknown victim '{req.victim_id}'")

    member.status = MemberStatus.EN_ROUTE
    member.assigned_victim_id = req.victim_id
    member.assigned_at = datetime.now(timezone.utc).isoformat()

    if op.session_id:
        db.log_rescue_status_event(
            session_id=op.session_id, event_type="member_assigned",
            team_id=member.team_id, victim_id=req.victim_id,
            notes=f"CMD leader assigned {member.callsign} to {req.victim_id}.",
        )

    return member.to_dict()


@app.get("/watch/{member_id}")
@app.get("/operations/{operation_id}/watch/{member_id}")
def watch_view(member_id: str, operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)

    member = next(
        (m for members in op.team_members.values() for m in members if m.member_id == member_id),
        None,
    )
    if member is None:
        raise HTTPException(status_code=404, detail=f"Unknown watch/member id '{member_id}'")

    if member.status == MemberStatus.HOLD or not member.assigned_victim_id:
        return {
            "member_id": member.member_id, "callsign": member.callsign,
            "status": "hold", "message": "Awaiting CMD leader assignment.",
        }

    victim = next((v for v in op.config.victims if v.victim_id == member.assigned_victim_id), None)
    if victim is None:
        return {
            "member_id": member.member_id, "callsign": member.callsign,
            "status": member.status.value, "message": "Assigned target is no longer available.",
        }

    distance_m = haversine_distance_m(member.location, victim.location)
    bearing_deg = _bearing_deg(member.location, victim.location)

    return {
        "member_id": member.member_id,
        "callsign": member.callsign,
        "status": member.status.value,
        "assigned_victim_id": member.assigned_victim_id,
        "distance_m": round(distance_m, 1),
        "distance_label": f"{distance_m / 1000:.2f} km" if distance_m >= 1000 else f"{distance_m:.0f} m",
        "bearing_deg": round(bearing_deg, 1),
        "compass_label": _compass_label(bearing_deg),
    }


@app.get("/alerts")
@app.get("/operations/{operation_id}/alerts")
def get_alerts(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    op_events = op.get_operational_events()
    return {
        "operation_id": _op_id(op, operation_id),
        "scenario": op.scenario_meta(),
        "alerts": [a.to_dict() for a in op.alert_dispatcher.history()],
        "events": op_events["events"],
        "summary": op_events["summary"],
        "operation_status": op_events["operation_status"],
        "recent_activities": op_events["recent_activities"],
    }


@app.get("/analytics/summary")
@app.get("/operations/{operation_id}/analytics/summary")
def analytics_summary(operation_id: Optional[str] = None):
    sessions = db.list_sessions()
    summary = []
    for s in sessions:
        counts = db.session_counts(s["session_id"])
        rescued_count = db.count_rescued_events(s["session_id"])
        summary.append({
            "session_id": s["session_id"],
            "started_at": s["started_at"],
            "scenario_name": s.get("scenario_name") or s.get("scenario_id") or "—",
            "victim_count": s["victim_count"],
            "rescued_count": rescued_count,
            "alert_count": counts.get("network_alerts", 0),
        })
    summary.sort(key=lambda r: r["started_at"])

    total_rescued = sum(r["rescued_count"] for r in summary)
    total_victims = sum(r["victim_count"] for r in summary)

    return {
        "sessions": summary,
        "totals": {
            "session_count": len(summary),
            "total_rescued": total_rescued,
            "total_victims": total_victims,
            "overall_rescue_rate_pct": round((total_rescued / total_victims) * 100, 1) if total_victims else 0.0,
        },
    }


@app.get("/rescue-team/status")
@app.get("/operations/{operation_id}/rescue-team/status")
def get_rescue_team_status(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)

    fusion_results = op.fuse_current()
    ranked = rank_victims(fusion_results.values())
    _auto_dispatch(op, ranked)
    op.dispatch_agent.load_queue(ranked)

    return {
        "operation_id": _op_id(op, operation_id),
        "scenario": op.scenario_meta(),
        "teams": [t.to_dict() for t in op.rescue_teams],
        "dispatch_sim": op.dispatch_agent.status_dict(),
    }


@app.get("/rescue-team/member-arrivals")
@app.get("/operations/{operation_id}/rescue-team/member-arrivals")
def rescue_team_member_arrivals(since: Optional[str] = None, operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    arrivals = op.recent_member_arrivals
    if since:
        arrivals = [a for a in arrivals if a["arrived_at"] > since]
    return {"operation_id": _op_id(op, operation_id), "arrivals": arrivals}


@app.get("/rescue-team/members-status")
@app.get("/operations/{operation_id}/rescue-team/members-status")
def rescue_team_members_status(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    all_members = [m for members in op.team_members.values() for m in members]
    return {
        "operation_id": _op_id(op, operation_id),
        "members": [m.to_dict() for m in all_members],
        "recent_arrivals": op.recent_member_arrivals[-5:],
    }


@app.post("/rescue-team/advance")
@app.post("/operations/{operation_id}/rescue-team/advance")
def advance_rescue_team(req: RescueAdvanceRequest = RescueAdvanceRequest(), operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)

    if req.steps < 1:
        raise HTTPException(status_code=400, detail="steps must be >= 1")

    fusion_results = op.fuse_current()
    ranked = rank_victims(fusion_results.values())
    op.dispatch_agent.load_queue(ranked)

    arrivals = []
    for _ in range(req.steps):
        entry = op.dispatch_agent.advance(seconds=req.seconds)
        if entry is not None:
            arrivals.append(entry.to_dict())
            if op.session_id:
                db.log_rescue_status_event(
                    session_id=op.session_id,
                    event_type="victim_reached",
                    team_id=op.dispatch_agent.team_id,
                    victim_id=entry.victim_id,
                    arrival_order=entry.order,
                    travel_seconds=entry.travel_seconds,
                    timestamp=entry.reached_at,
                    notes=f"Dispatch agent reached {entry.victim_id} (arrival #{entry.order}).",
                )
        if op.dispatch_agent.is_complete():
            break

    return {
        "operation_id": _op_id(op, operation_id),
        "scenario": op.scenario_meta(),
        "arrivals": arrivals,
        "dispatch_sim": op.dispatch_agent.status_dict(),
    }


@app.post("/rescue-team/set-target")
@app.post("/operations/{operation_id}/rescue-team/set-target")
def rescue_team_set_target(req: SetTargetRequest, operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    ok = op.dispatch_agent.set_target(req.victim_id)
    if not ok:
        raise HTTPException(status_code=404, detail=f"Victim '{req.victim_id}' not in queue or already reached")
    return op.dispatch_agent.status_dict()


@app.post("/rescue-team/clear-target")
@app.post("/operations/{operation_id}/rescue-team/clear-target")
def rescue_team_clear_target(operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    op.dispatch_agent.clear_override()
    return op.dispatch_agent.status_dict()


@app.post("/rescue-team/move")
@app.post("/operations/{operation_id}/rescue-team/move")
def rescue_team_move(req: ManualMoveRequest, operation_id: Optional[str] = None):
    op = _get_operation(operation_id)
    _require_running(op)
    op.dispatch_agent.move_manual(req.bearing_deg, req.distance_m)
    return op.dispatch_agent.status_dict()


@app.get("/sessions")
def get_sessions():
    sessions = db.list_sessions()
    for s in sessions:
        s["counts"] = db.session_counts(s["session_id"])
    latest_sess = list(operations.values())[-1].session_id if operations else None
    return {
        "current_session_id": latest_sess,
        "operations": {op_id: op.session_id for op_id, op in operations.items()},
        "sessions": sessions,
    }


@app.get("/sessions/{session_id}/export.csv")
def export_session(session_id: str):
    known_ids = {s["session_id"] for s in db.list_sessions()}
    if session_id not in known_ids:
        raise HTTPException(status_code=404, detail=f"Unknown session_id: {session_id}")

    csv_text = db.export_session_csv(session_id)
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{session_id}_log.csv"'
        },
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api:app", host="0.0.0.0", port=8000, reload=False)
