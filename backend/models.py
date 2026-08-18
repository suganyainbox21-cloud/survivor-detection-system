"""
models.py
----------
Core data classes for the AI-Based Multi-Sensor Survivor Detection &
Rescue Prioritization System.

These models are shared by sensor_simulator.py (produces SensorReading
objects), fusion_engine.py (consumes readings, produces DetectionResult
objects), api.py (serializes all of the above over REST), and db.py
(persists everything to SQLite for the evaluation/testing section).
"""

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Optional
import uuid


# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #

class SensorType(str, Enum):
    THERMAL_IMAGING = "thermal_imaging"      # deg C, body-heat signature
    PIR_MOTION = "pir_motion"                # 0.0-1.0 motion intensity
    ACOUSTIC = "acoustic"                    # dB, breathing/sound/tapping
    CO2 = "co2"                              # ppm, exhaled CO2 concentration
    HEART_RATE_RADAR = "heart_rate_radar"    # bpm, doppler radar vital signs
    RGB_CAMERA = "rgb_camera"                # 0.0-1.0 visual detection confidence
    WATER_LEVEL = "water_level"              # cm, rising flood water depth at victim location
    WATER_FLOW = "water_flow"                # m/s, current velocity/flow speed at victim location
    IMU_TILT = "imu_tilt"                    # degrees, kit tilt from vertical
    IMU_VIBRATION = "imu_vibration"          # g-force, kit vibration


class VictimStatus(str, Enum):
    SAFE = "safe"
    MINOR_INJURY = "minor_injury"
    CRITICAL = "critical"
    DECEASED = "deceased"
    UNKNOWN = "unknown"          # default until fusion engine classifies


class TriagePriority(str, Enum):
    """START-triage-inspired priority bands used to order the rescue queue."""
    P1_IMMEDIATE = "P1_immediate"     # critical, viable, rescue first
    P2_DELAYED = "P2_delayed"         # minor injury / stable, safe to wait
    P3_MINIMAL = "P3_minimal"         # ambulatory / safe, self-evacuating
    P4_DECEASED = "P4_deceased"       # no vital signs detected, lowest priority
    UNCLASSIFIED = "unclassified"     # not enough sensor data yet


class TeamAvailability(str, Enum):
    AVAILABLE = "available"
    EN_ROUTE = "en_route"
    ON_SCENE = "on_scene"
    OFF_DUTY = "off_duty"


# --------------------------------------------------------------------------- #
# GPS helper
# --------------------------------------------------------------------------- #

@dataclass
class GPSCoordinate:
    latitude: float
    longitude: float
    altitude_m: Optional[float] = None  # useful for avalanche burial depth context

    def as_tuple(self) -> tuple:
        return (self.latitude, self.longitude)


# --------------------------------------------------------------------------- #
# Sensor Reading
# --------------------------------------------------------------------------- #

@dataclass
class SensorReading:
    """A single reading emitted by one simulated sensor for one victim location."""
    sensor_type: SensorType
    value: float
    unit: str
    location: GPSCoordinate
    victim_id: Optional[str] = None          # ground-truth link, simulator-only
    reading_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    confidence: float = 1.0                  # sensor self-reported signal quality (0-1)
    noisy: bool = False                      # flag if simulator injected noise/dropout

    def to_dict(self) -> dict:
        d = asdict(self)
        d["sensor_type"] = self.sensor_type.value
        return d


# --------------------------------------------------------------------------- #
# Victim Profile
# --------------------------------------------------------------------------- #

@dataclass
class SensorSignatureRange:
    """Expected (min, max) sensor output for a victim in a given physiological state."""
    thermal_imaging_c: tuple       # deg C
    pir_motion: tuple              # 0.0-1.0
    acoustic_db: tuple             # dB
    co2_ppm: tuple                 # ppm above ambient (~400ppm baseline)
    heart_rate_radar_bpm: tuple    # bpm, 0 = no cardiac signal detected
    rgb_camera_conf: tuple         # 0.0-1.0
    water_level_cm: tuple = (0.0, 0.0)   # default (0,0) = "not a flood scenario / dry"
    water_flow_ms: tuple = (0.0, 0.0)    # default (0,0) = "not a flood scenario / no current"


@dataclass
class VictimProfile:
    victim_id: str
    label: str
    status: VictimStatus
    location: GPSCoordinate
    burial_depth_m: float
    signature_range: SensorSignatureRange
    notes: str = ""
    initial_water_level_cm: float = 0.0
    water_rising_rate_cm_per_cycle: float = 0.0
    initial_water_flow_ms: float = 0.0
    water_flow_volatility_ms: float = 0.3   # how choppy/turbulent the current is at this location
    age: Optional[int] = None
    gender: Optional[str] = None
    consciousness: Optional[str] = None
    mobility: Optional[str] = None
    injury_notes: Optional[str] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d


# --------------------------------------------------------------------------- #
# Detection Result (fusion engine output)
# --------------------------------------------------------------------------- #

@dataclass
class DetectionResult:
    victim_id: str
    location: GPSCoordinate
    predicted_status: VictimStatus
    triage_priority: TriagePriority
    survival_confidence: float          # 0.0-1.0, fused probability victim is alive
    contributing_sensors: list          # list[SensorType.value]
    fusion_score_breakdown: dict        # per-sensor-type normalized sub-scores
    result_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    stale: bool = False                 # true if no fresh readings within timeout window

    def to_dict(self) -> dict:
        d = asdict(self)
        d["predicted_status"] = self.predicted_status.value
        d["triage_priority"] = self.triage_priority.value
        return d


# --------------------------------------------------------------------------- #
# Rescue Team Status
# --------------------------------------------------------------------------- #

@dataclass
class RescueTeamStatus:
    team_id: str
    team_name: str
    location: GPSCoordinate
    availability: TeamAvailability
    assigned_victim_id: Optional[str] = None
    eta_minutes: Optional[float] = None
    members: int = 2
    last_updated: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> dict:
        d = asdict(self)
        d["availability"] = self.availability.value
        return d


# --------------------------------------------------------------------------- #
# Team Roster — individually-tracked members (Step 20)
# --------------------------------------------------------------------------- #
# RescueTeamStatus.members is the *official roster count* for a team (up to
# 500 - report/stats figure). Live-GPS-tracking all 500 in a browser demo is
# impractical, so only a small tracked sample (TRACKED_MEMBER_SAMPLE_SIZE in
# api.py) gets an individual TeamMember record with its own position/status.

class MemberStatus(str, Enum):
    HOLD = "hold"           # awaiting CMD leader assignment (Step 21-23 safety gate)
    EN_ROUTE = "en_route"   # assigned + moving toward a victim
    ARRIVED = "arrived"     # reached the assigned victim's location


@dataclass
class TeamMember:
    """
    One individually-tracked rescue-team member (the 'sample' subset out
    of a team's full roster count - see TRACKED_MEMBER_SAMPLE_SIZE in
    api.py). Has its own live location + assignment state, unlike
    RescueTeamStatus which is one aggregate record per whole team.
    """
    member_id: str
    callsign: str
    team_id: str
    location: GPSCoordinate
    full_name: str = ""            # Step 29: human-readable name for the roster table
    role: str = "Rescuer"          # Step 29: "Leader" | "Rescuer" - squad's 1st member is auto-Leader
    status: MemberStatus = MemberStatus.HOLD
    assigned_victim_id: Optional[str] = None
    assigned_at: Optional[str] = None
    last_updated: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    personnel_id: Optional[str] = None  # Link back to persistent DB personnel ledger

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d


# --------------------------------------------------------------------------- #
# Himalaya Avalanche Scenario — 4 fixed victim profiles
# --------------------------------------------------------------------------- #
# Site: simulated avalanche debris field near Rohtang Pass approach,
# Himachal Pradesh, India (~3,950 m). Coordinates are spread ~30-70m apart
# across the debris cone, which is realistic for a search-grid sized site.

HIMALAYA_SITE_ORIGIN = GPSCoordinate(latitude=32.3739, longitude=77.2491, altitude_m=3950)

HIMALAYA_VICTIMS: list[VictimProfile] = [

    VictimProfile(
        victim_id="V1",
        label="Victim 1 - Deceased",
        status=VictimStatus.DECEASED,
        location=GPSCoordinate(latitude=32.37401, longitude=77.24898, altitude_m=3946),
        burial_depth_m=1.8,
        signature_range=SensorSignatureRange(
            thermal_imaging_c=(-5.0, 2.0),        # cooled to near-ambient snow temp
            pir_motion=(0.0, 0.02),               # no movement
            acoustic_db=(0.0, 5.0),               # no breathing/tapping sound
            co2_ppm=(400.0, 420.0),                # ambient, no exhalation
            heart_rate_radar_bpm=(0.0, 0.0),      # no cardiac doppler signal
            rgb_camera_conf=(0.0, 0.1),
        ),
        notes="No vital signs on any channel; thermal signature has decayed to ambient.",
    ),

    VictimProfile(
        victim_id="V2",
        label="Victim 2 - Critical",
        status=VictimStatus.CRITICAL,
        location=GPSCoordinate(latitude=32.37378, longitude=77.24935, altitude_m=3948),
        burial_depth_m=1.2,
        signature_range=SensorSignatureRange(
            thermal_imaging_c=(8.0, 15.0),         # weak but present body heat
            pir_motion=(0.01, 0.08),               # minimal, labored movement
            acoustic_db=(5.0, 15.0),               # faint/shallow breathing only
            co2_ppm=(600.0, 900.0),                # elevated in small air pocket
            heart_rate_radar_bpm=(35.0, 55.0),     # weak, low bpm - hypothermic/shock
            rgb_camera_conf=(0.1, 0.3),
        ),
        notes="Faint vitals consistent with hypothermia/shock. Highest rescue priority.",
    ),

    VictimProfile(
        victim_id="V3",
        label="Victim 3 - Minor Injury",
        status=VictimStatus.MINOR_INJURY,
        location=GPSCoordinate(latitude=32.37415, longitude=77.24960, altitude_m=3952),
        burial_depth_m=0.4,
        signature_range=SensorSignatureRange(
            thermal_imaging_c=(20.0, 30.0),        # near-normal body heat, close to surface
            pir_motion=(0.15, 0.45),               # conscious, moving/struggling
            acoustic_db=(25.0, 45.0),              # audible breathing, possible calls
            co2_ppm=(900.0, 1500.0),               # strong exhalation buildup
            heart_rate_radar_bpm=(80.0, 110.0),    # elevated from exertion/stress
            rgb_camera_conf=(0.4, 0.7),
        ),
        notes="Shallow burial, conscious and responsive; stable but needs extraction.",
    ),

    VictimProfile(
        victim_id="V4",
        label="Victim 4 - Safe",
        status=VictimStatus.SAFE,
        location=GPSCoordinate(latitude=32.37450, longitude=77.24870, altitude_m=3958),
        burial_depth_m=0.0,
        signature_range=SensorSignatureRange(
            thermal_imaging_c=(28.0, 34.0),        # normal surface body temp
            pir_motion=(0.5, 1.0),                 # freely moving/walking
            acoustic_db=(40.0, 70.0),              # normal speech volume
            co2_ppm=(1500.0, 2500.0),              # strong, unobstructed exhalation
            heart_rate_radar_bpm=(70.0, 100.0),    # normal active bpm
            rgb_camera_conf=(0.8, 1.0),            # clearly visible, unburied
        ),
        notes="Unburied, ambulatory survivor found on debris surface near the edge of the slide.",
    ),
]


# --------------------------------------------------------------------------- #
# Convenience lookup
# --------------------------------------------------------------------------- #

def get_victim_by_id(victim_id: str) -> Optional[VictimProfile]:
    return next((v for v in HIMALAYA_VICTIMS if v.victim_id == victim_id), None)


# --------------------------------------------------------------------------- #
# Admin-added victim templates (Step 12)
# --------------------------------------------------------------------------- #
# When an admin adds a person to a RUNNING scenario, they only supply
# victim_id/label/status(HIGH|MEDIUM|LOW)/location - not a full sensor
# signature. These templates translate that coarse admin intent into a
# SensorSignatureRange that reliably fuses into the matching TriageClass
# (see fusion_engine.py's HIGH/MEDIUM/LOW_THRESHOLD_PCT), so "admin says
# HIGH" and "fusion engine classifies HIGH" actually agree.
ADMIN_PRIORITY_TEMPLATES: dict = {
    "HIGH": {
        "status": VictimStatus.CRITICAL,
        "burial_depth_m": 1.2,
        "signature_range": SensorSignatureRange(
            thermal_imaging_c=(8.0, 15.0),
            pir_motion=(0.01, 0.08),
            acoustic_db=(5.0, 15.0),
            co2_ppm=(600.0, 900.0),
            heart_rate_radar_bpm=(35.0, 55.0),
            rgb_camera_conf=(0.1, 0.3),
        ),
        "notes": "Admin-added — HIGH priority (faint vitals, needs urgent extraction).",
    },
    "MEDIUM": {
        "status": VictimStatus.MINOR_INJURY,
        "burial_depth_m": 0.4,
        "signature_range": SensorSignatureRange(
            thermal_imaging_c=(20.0, 30.0),
            pir_motion=(0.15, 0.45),
            acoustic_db=(25.0, 45.0),
            co2_ppm=(900.0, 1500.0),
            heart_rate_radar_bpm=(80.0, 110.0),
            rgb_camera_conf=(0.4, 0.7),
        ),
        "notes": "Admin-added — MEDIUM priority (conscious, stable, needs extraction).",
    },
    "LOW": {
        "status": VictimStatus.UNKNOWN,
        "burial_depth_m": 2.0,
        "signature_range": SensorSignatureRange(
            thermal_imaging_c=(-2.0, 5.0),
            pir_motion=(0.0, 0.03),
            acoustic_db=(1.0, 8.0),
            co2_ppm=(420.0, 550.0),
            heart_rate_radar_bpm=(0.0, 20.0),   # below HR_NOISE_FLOOR_BPM (15) - reads mostly as noise
            rgb_camera_conf=(0.0, 0.1),
        ),
        "notes": "Admin-added — LOW priority (weak/unreliable signal, recommend re-scan).",
    },
}


if __name__ == "__main__":
    # quick self-test / demo when run directly: python models.py
    for v in HIMALAYA_VICTIMS:
        print(v.label, "->", v.status.value, "@", v.location.as_tuple())
