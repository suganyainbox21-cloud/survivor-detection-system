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

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Optional, Dict, Any, List
import uuid


# --------------------------------------------------------------------------- #
# Enums
# --------------------------------------------------------------------------- #

class SensorType(str, Enum):
    THERMAL_IMAGING = "thermal_imaging"          # deg C, body-heat signature
    PIR_MOTION = "pir_motion"                    # 0.0-1.0 motion intensity
    ACOUSTIC = "acoustic"                        # dB, breathing/sound/tapping
    CO2 = "co2"                                  # ppm, exhaled CO2 concentration
    HEART_RATE_RADAR = "heart_rate_radar"        # bpm, doppler radar vital signs
    RGB_CAMERA = "rgb_camera"                    # 0.0-1.0 visual detection confidence
    WATER_LEVEL = "water_level"                  # cm, rising flood water depth at victim location
    WATER_FLOW = "water_flow"                    # m/s, current velocity/flow speed at victim location
    IMU_TILT = "imu_tilt"                        # degrees, kit tilt from vertical
    IMU_VIBRATION = "imu_vibration"              # g-force, kit vibration / seismic acceleration
    GAS_CONCENTRATION = "gas_concentration"      # ppm, toxic / combustible gas concentration
    SMOKE_DENSITY = "smoke_density"              # %, optical smoke obscuration / particulate
    BAROMETRIC_PRESSURE = "barometric_pressure"  # hPa / mbar, atmospheric barometric pressure
    RAINFALL_INTENSITY = "rainfall_intensity"    # mm/hr, precipitation rate
    SOIL_MOISTURE = "soil_moisture"              # %, volumetric soil water content / saturation


class SensorHealthStatus(str, Enum):
    ONLINE = "ONLINE"
    OFFLINE = "OFFLINE"
    DEGRADED = "DEGRADED"
    ERROR = "ERROR"
    CALIBRATION = "CALIBRATION"
    UNKNOWN = "UNKNOWN"


class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class GasType(str, Enum):
    GENERIC_SMOKE = "GENERIC_SMOKE"
    CO = "CO"
    CO2 = "CO2"
    VOC = "VOC"
    TOXIC_GAS = "TOXIC_GAS"
    INDUSTRIAL_GAS = "INDUSTRIAL_GAS"
    CHLORINE = "CHLORINE"
    NATURAL_GAS = "NATURAL_GAS"


class GasConcentrationLevel(str, Enum):
    NORMAL = "NORMAL"          # 0-30 simulation range
    ELEVATED = "ELEVATED"      # 31-60 simulation range
    HIGH = "HIGH"              # 61-80 simulation range
    CRITICAL = "CRITICAL"      # 81-100+ simulation range


class SmokeLevel(str, Enum):
    NO_SMOKE = "NO_SMOKE"      # 0%
    LOW = "LOW"                # 1-25%
    MODERATE = "MODERATE"      # 26-50%
    HIGH = "HIGH"              # 51-75%
    CRITICAL = "CRITICAL"      # 76-100%


class PressureTrend(str, Enum):
    STABLE = "STABLE"
    RISING = "RISING"
    FALLING = "FALLING"
    RAPIDLY_FALLING = "RAPIDLY_FALLING"
    RAPIDLY_RISING = "RAPIDLY_RISING"
    UNKNOWN = "UNKNOWN"


class PressureDropSeverity(str, Enum):
    NORMAL = "NORMAL"
    SIGNIFICANT_DROP = "SIGNIFICANT_DROP"
    RAPID_DROP = "RAPID_DROP"
    CRITICAL_DROP = "CRITICAL_DROP"


class PressureAnomalyLevel(str, Enum):
    NORMAL = "NORMAL"
    ABNORMAL = "ABNORMAL"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True)
class PressureConfig:
    """
    Centralized configurable application and simulation thresholds for
    Barometric Pressure processing, trend analysis, rate of change, and anomaly detection.
    Note: These are configurable application/simulation thresholds, not universal scientific disaster constants.
    """
    min_pressure_hpa: float = 850.0
    max_pressure_hpa: float = 1100.0
    nominal_baseline_hpa: float = 1013.25
    falling_threshold_hpa_per_cycle: float = 2.0
    rapid_falling_threshold_hpa_per_cycle: float = 4.0
    rising_threshold_hpa_per_cycle: float = 2.0
    rapid_rising_threshold_hpa_per_cycle: float = 4.0
    anomaly_z_score_threshold: float = 2.0
    anomaly_absolute_drop_hpa: float = 8.0
    critical_drop_threshold_hpa: float = 16.0
    history_window_size: int = 60
    sampling_interval_seconds: float = 4.0
    rate_calculation_unit: str = "cycle"
    severe_cyclone_threshold_hpa: float = 990.0
    critical_plunge_threshold_hpa: float = 975.0


PRESSURE_CONFIG = PressureConfig()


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
# Sensor Health & Trend Data Classes
# --------------------------------------------------------------------------- #

@dataclass
class SensorHealth:
    sensor_id: str
    sensor_type: SensorType
    status: SensorHealthStatus
    battery_pct: float = 100.0
    signal_quality: float = 1.0
    error_message: Optional[str] = None
    last_heartbeat: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict:
        d = asdict(self)
        d["sensor_type"] = self.sensor_type.value if hasattr(self.sensor_type, "value") else str(self.sensor_type)
        d["status"] = self.status.value if hasattr(self.status, "value") else str(self.status)
        return d


@dataclass
class SensorTrend:
    sensor_type: SensorType
    current_value: float
    previous_value: float = 0.0
    rate_of_change_per_cycle: float = 0.0
    trend_direction: str = "STABLE"                   # "RISING", "FALLING", "STABLE", "SPIKE", "DROP"
    is_spike: bool = False
    is_sustained_abnormal: bool = False
    anomaly_score: float = 0.0             # 0.0 - 1.0
    history_samples: int = 0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["sensor_type"] = self.sensor_type.value if hasattr(self.sensor_type, "value") else str(self.sensor_type)
        return d


@dataclass
class SensorEvidence:
    sensor_type: SensorType
    evidence_label: str                    # e.g. "SEISMIC_TREMOR_DETECTED", "EXTREME_THERMAL_SIGNATURE"
    observed_value: float
    threshold_triggered: str
    confidence: float                      # 0.0 - 1.0
    description: str = ""
    evidence_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    location: Optional[GPSCoordinate] = None
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    victim_id: Optional[str] = None
    raw_metrics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["sensor_type"] = self.sensor_type.value if hasattr(self.sensor_type, "value") else str(self.sensor_type)
        d["location"] = self.location.as_tuple() if self.location else None
        return d


@dataclass
class ScenarioInferenceResult:
    scenario_id: str
    scenario_name: str
    confidence_pct: float                  # 0.0 - 100.0 (Confidence Score)
    risk_level: RiskLevel
    primary_evidence: list[str] = field(default_factory=list)
    secondary_hazards: list[str] = field(default_factory=list)
    survivor_detected: bool = False
    survivor_count: int = 0
    recommended_action: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    sensor_health_summary: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["risk_level"] = self.risk_level.value if hasattr(self.risk_level, "value") else str(self.risk_level)
        return d


@dataclass
class DisasterAssessment:
    primary_scenario: ScenarioInferenceResult
    secondary_scenarios: list[ScenarioInferenceResult] = field(default_factory=list)
    overall_risk: RiskLevel = RiskLevel.MEDIUM
    confidence_pct: float = 0.0
    survivor_status: str = "SEARCHING"     # "DETECTED_ACTIVE_SURVIVORS", "SEARCHING", etc.
    active_evidence: list[SensorEvidence] = field(default_factory=list)
    sensor_health_matrix: dict = field(default_factory=dict)
    recommended_action: str = ""
    assessed_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    cycle: int = 0

    def to_dict(self) -> dict:
        return {
            "primary_scenario": self.primary_scenario.to_dict() if self.primary_scenario else None,
            "secondary_scenarios": [s.to_dict() for s in self.secondary_scenarios],
            "overall_risk": self.overall_risk.value if hasattr(self.overall_risk, "value") else str(self.overall_risk),
            "confidence_pct": round(self.confidence_pct, 1),
            "survivor_status": self.survivor_status,
            "active_evidence": [e.to_dict() if hasattr(e, "to_dict") else e for e in self.active_evidence],
            "sensor_health_matrix": self.sensor_health_matrix,
            "recommended_action": self.recommended_action,
            "assessed_at": self.assessed_at,
            "cycle": self.cycle,
        }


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
    """A single reading emitted by one simulated sensor for one victim location or environmental node."""
    sensor_type: SensorType
    value: float
    unit: str
    location: GPSCoordinate
    victim_id: Optional[str] = None          # ground-truth link, simulator-only
    device_id: Optional[str] = None          # hardware node identifier
    reading_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    confidence: float = 1.0                  # sensor self-reported signal quality (0-1)
    quality: float = 1.0                     # reliability score (0-1)
    status: SensorHealthStatus = SensorHealthStatus.ONLINE
    noisy: bool = False                      # flag if simulator injected noise/dropout
    raw_data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["sensor_type"] = self.sensor_type.value if hasattr(self.sensor_type, "value") else str(self.sensor_type)
        d["status"] = self.status.value if hasattr(self.status, "value") else str(self.status)
        return d


# --------------------------------------------------------------------------- #
# Gas & Smoke Dedicated Sensor Models & Hardware Interface
# --------------------------------------------------------------------------- #

@dataclass
class GasSmokeReading:
    """Dedicated structured reading from a gas/smoke telemetry module."""
    reading_id: str = field(default_factory=lambda: f"GSR-{uuid.uuid4().hex[:8]}")
    sensor_id: str = "GAS-SMOKE-SITE"
    device_id: str = "DEV-GAS-01"
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    gas_type: GasType = GasType.GENERIC_SMOKE
    gas_concentration: float = 0.0          # simulated normalized ppm or index
    gas_unit: str = "ppm"
    gas_level: GasConcentrationLevel = GasConcentrationLevel.NORMAL
    smoke_density_pct: float = 0.0          # optical obscuration percentage 0-100%
    smoke_level: SmokeLevel = SmokeLevel.NO_SMOKE
    rate_of_change_gas: float = 0.0         # rate of change per cycle
    rate_of_change_smoke: float = 0.0       # rate of change per cycle
    location: Optional[GPSCoordinate] = None
    status: SensorHealthStatus = SensorHealthStatus.ONLINE
    confidence: float = 0.95                # 0.0 to 1.0 confidence score
    quality: float = 0.95                   # 0.0 to 1.0 signal quality
    raw_data: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def validate(self) -> bool:
        """Strict validation rejecting NaN, Infinity, negative values, and out-of-range corruptions."""
        import math
        if any(math.isnan(x) or math.isinf(x) for x in [self.gas_concentration, self.smoke_density_pct, self.rate_of_change_gas, self.rate_of_change_smoke]):
            return False
        if self.gas_concentration < 0.0 or self.smoke_density_pct < 0.0:
            return False
        if self.smoke_density_pct > 100.0:
            return False
        if self.confidence < 0.0 or self.confidence > 1.0 or self.quality < 0.0 or self.quality > 1.0:
            return False
        return True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "reading_id": self.reading_id,
            "sensor_id": self.sensor_id,
            "device_id": self.device_id,
            "timestamp": self.timestamp,
            "gas_type": self.gas_type.value if hasattr(self.gas_type, "value") else str(self.gas_type),
            "gas_concentration": round(self.gas_concentration, 2),
            "gas_unit": self.gas_unit,
            "gas_level": self.gas_level.value if hasattr(self.gas_level, "value") else str(self.gas_level),
            "smoke_density_pct": round(self.smoke_density_pct, 2),
            "smoke_level": self.smoke_level.value if hasattr(self.smoke_level, "value") else str(self.smoke_level),
            "rate_of_change_gas": round(self.rate_of_change_gas, 3),
            "rate_of_change_smoke": round(self.rate_of_change_smoke, 3),
            "location": self.location.as_dict() if self.location and hasattr(self.location, "as_dict") else (self.location.to_dict() if self.location and hasattr(self.location, "to_dict") else None),
            "status": self.status.value if hasattr(self.status, "value") else str(self.status),
            "confidence": round(self.confidence, 2),
            "quality": round(self.quality, 2),
            "raw_data": self.raw_data,
            "metadata": self.metadata,
        }


class GasSmokeSensorInterface(ABC):
    """
    Abstract Hardware / Simulator Interface for Gas & Smoke detection probes.
    Enables plug-and-play switching between simulation adapters and real IoT hardware.
    """
    @abstractmethod
    def read_sensor(self) -> GasSmokeReading:
        """Poll and return the latest validated GasSmokeReading."""
        pass

    @abstractmethod
    def get_health(self) -> SensorHealth:
        """Return diagnostic health record for the hardware/sim probe."""
        pass

    @abstractmethod
    def set_gas_type(self, gas_type: GasType) -> None:
        """Configure active gas detection target profile."""
        pass


# --------------------------------------------------------------------------- #
# Barometric Pressure Dedicated Sensor Models & Hardware Interface
# --------------------------------------------------------------------------- #

@dataclass
class BarometricPressureReading:
    """
    Dedicated structured reading from a Barometric Pressure telemetry module (BMP280/BME280 or simulation).
    Enforces normalized units (hPa), strict validation, and comprehensive anomaly/trend metadata.
    """
    reading_id: str = field(default_factory=lambda: f"BPR-{uuid.uuid4().hex[:8]}")
    sensor_id: str = "ENV-BARO-01"
    device_id: str = "DEV-BARO-01"
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    pressure_hpa: float = 1013.25
    unit: str = "hPa"
    rate_of_change: float = 0.0          # hPa per cycle
    trend: PressureTrend = PressureTrend.STABLE
    drop_severity: PressureDropSeverity = PressureDropSeverity.NORMAL
    anomaly_level: PressureAnomalyLevel = PressureAnomalyLevel.NORMAL
    location: Optional[GPSCoordinate] = None
    status: SensorHealthStatus = SensorHealthStatus.ONLINE
    confidence: float = 0.95             # 0.0 - 1.0
    quality: float = 0.95                # 0.0 - 1.0
    raw_data: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def validate(self) -> bool:
        """
        Strict validation rejecting null, NaN, Infinity, negative/out-of-range values,
        invalid sensor ID, invalid timestamp, and malformed payload.
        Never converts invalid values to 0 hPa.
        """
        import math
        if not self.sensor_id or not isinstance(self.sensor_id, str) or not self.sensor_id.strip():
            return False
        if not self.timestamp or not isinstance(self.timestamp, str) or not self.timestamp.strip():
            return False
        if any(math.isnan(x) or math.isinf(x) for x in [self.pressure_hpa, self.rate_of_change, self.confidence, self.quality]):
            return False
        if self.pressure_hpa < PRESSURE_CONFIG.min_pressure_hpa or self.pressure_hpa > PRESSURE_CONFIG.max_pressure_hpa:
            return False
        if self.confidence < 0.0 or self.confidence > 1.0 or self.quality < 0.0 or self.quality > 1.0:
            return False
        return True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "reading_id": self.reading_id,
            "sensor_id": self.sensor_id,
            "device_id": self.device_id,
            "timestamp": self.timestamp,
            "pressure_hpa": round(self.pressure_hpa, 2),
            "unit": self.unit,
            "rate_of_change": round(self.rate_of_change, 3),
            "trend": self.trend.value if hasattr(self.trend, "value") else str(self.trend),
            "drop_severity": self.drop_severity.value if hasattr(self.drop_severity, "value") else str(self.drop_severity),
            "anomaly_level": self.anomaly_level.value if hasattr(self.anomaly_level, "value") else str(self.anomaly_level),
            "location": self.location.as_tuple() if self.location and hasattr(self.location, "as_tuple") else (self.location.to_dict() if self.location and hasattr(self.location, "to_dict") else None),
            "status": self.status.value if hasattr(self.status, "value") else str(self.status),
            "confidence": round(self.confidence, 2),
            "quality": round(self.quality, 2),
            "raw_data": self.raw_data,
            "metadata": self.metadata,
        }


class BarometricPressureInterface(ABC):
    """
    Abstract Hardware / Simulator Interface for Barometric Pressure sensors (BMP280, BME280, Simulation).
    Enables normalized data flow into the pressure processing pipeline regardless of hardware or sim source.
    """
    @abstractmethod
    def read_sensor(self) -> BarometricPressureReading:
        """Poll and return the latest validated BarometricPressureReading."""
        pass

    @abstractmethod
    def get_health(self) -> SensorHealth:
        """Return diagnostic health record for the sensor probe."""
        pass

    @abstractmethod
    def set_sampling_interval(self, seconds: float) -> None:
        """Configure sampling cadence."""
        pass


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
    gas_concentration_ppm: tuple = (0.0, 0.0)  # default (0,0) = ambient
    smoke_density_pct: tuple = (0.0, 0.0)      # default (0,0) = clear air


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
    assigned_job_id: Optional[str] = None
    assigned_at: Optional[str] = None
    last_updated: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    personnel_id: Optional[str] = None  # Link back to persistent DB personnel ledger
    scenarios: list[str] = field(default_factory=list)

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
