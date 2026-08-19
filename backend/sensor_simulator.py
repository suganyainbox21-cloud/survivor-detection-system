"""
sensor_simulator.py
--------------------
Generates realistic multi-sensor readings (thermal imaging, PIR motion,
acoustic, CO2, heart-rate radar, RGB camera) for each victim profile in a
scenario.

Design notes
------------
Values are NOT drawn uniformly at random each cycle - that produces
readings that visibly jump around and look nothing like a real sensor
feed. Instead each (victim, sensor) pair follows a bounded
mean-reverting random walk (a discretised Ornstein-Uhlenbeck process):

    value[t+1] = value[t] + theta * (mean - value[t]) + sigma * gauss_noise

  - `mean`  is the midpoint of that victim's expected signature range
  - `theta` pulls the value back toward the physiologically-plausible
    band (so a critical victim's heart rate wanders but doesn't drift
    off to 150 bpm)
  - `sigma` is the step size, scaled to the width of the signature range
    so a wide-range sensor (CO2 ppm) and a narrow-range sensor
    (0-1 motion) both look equally "alive"

On top of that, an optional degradation model simulates battery/signal
weakening over the mission: as elapsed cycles increase, each victim's
transmitter battery drains, sensor confidence drops, occasional dropped
readings occur, and the signal gets noisier - independent of the
victim's actual physiological state. This lets the fusion engine (next
step) be tested against imperfect, real-world-like data.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Optional

from models import (
    SensorType,
    SensorReading,
    SensorHealth,
    SensorHealthStatus,
    VictimProfile,
    GPSCoordinate,
    HIMALAYA_VICTIMS,
    GasType,
    GasConcentrationLevel,
    SmokeLevel,
    GasSmokeReading,
    GasSmokeSensorInterface,
    PressureTrend,
    PressureDropSeverity,
    PressureAnomalyLevel,
    PressureConfig,
    PRESSURE_CONFIG,
    BarometricPressureReading,
    BarometricPressureInterface,
)
from scenario_loader import SiteEnvironment
from collections import deque


# --------------------------------------------------------------------------- #
# Tunable simulation constants
# --------------------------------------------------------------------------- #

THETA = 0.35              # mean-reversion strength (0-1, higher = snaps back faster)
GPS_JITTER_DEG = 0.000015  # ~1-2m of GPS drift per cycle, realistic for handheld/GPS-tagged nodes

# Battery/degradation model
BATTERY_START_PCT = 100.0
BATTERY_DRAIN_MEAN_PCT = 0.35       # average drain per cycle
BATTERY_DRAIN_JITTER_PCT = 0.15     # random variation in drain (cold weather effect)
BATTERY_COLD_SNAP_PROB = 0.05       # chance of an extra cold-weather drain spike
BATTERY_COLD_SNAP_EXTRA_PCT = 2.0

DROPOUT_BATTERY_THRESHOLD_PCT = 25.0   # below this, readings can start dropping out
DROPOUT_PROB_AT_ZERO_BATTERY = 0.6     # dropout probability as battery -> 0

CONFIDENCE_FLOOR = 0.15  # minimum confidence a live sensor will still report

# Solar charging + Battery Management System (BMS) model
SOLAR_CYCLE_LENGTH_CYCLES = 60         # simulated cycles per full day/night cycle
SOLAR_PEAK_CHARGE_PCT = 0.55           # max panel charge added per cycle at solar noon, before BMS cap
SOLAR_CLOUD_VARIATION = 0.30           # cloud cover attenuates panel output cycle-to-cycle (0-1 fraction)
BMS_MAX_CHARGE_RATE_PCT = 0.35         # BMS hard cap on charge accepted per cycle (protects cells from fast-charge damage)
BMS_OVERCHARGE_CEILING_PCT = 100.0     # BMS cuts the charging circuit at/above this (anti-overcharge)

# Tilt/inclinometer chain-coupling threshold
SOIL_SATURATION_COUPLING_THRESHOLD_PCT = 60.0

# Kit-level IMU constants
KIT_VIBRATION_BASELINE_G = 0.02             # ambient micro-vibration when the kit is undisturbed (g)
KIT_VIBRATION_BASELINE_NOISE_G = 0.008      # cycle-to-cycle jitter around baseline
KIT_VIBRATION_SPIKE_PROB_PER_CYCLE = 0.01   # chance of a disturbance event per cycle
KIT_VIBRATION_SPIKE_PEAK_MIN_G = 0.15
KIT_VIBRATION_SPIKE_PEAK_MAX_G = 0.7
KIT_VIBRATION_SPIKE_DECAY_CYCLES = 4        # cycles for a spike to decay back to baseline

KIT_TILT_CREEP_RATE_DEG_PER_CYCLE = 0.01    # ambient slow drift of an undisturbed kit
KIT_TILT_SHIFT_PROBABILITY = 0.01           # baseline chance of the kit tipping/shifting per cycle
KIT_TILT_SHIFT_RANGE_DEG = (1.0, 6.0)       # how far tilt jumps when the kit tips
KIT_TILT_VIBRATION_COUPLING_MULTIPLIER = 4.0   # shift-probability boost when vibration spiked


def _sensor_range(sig, sensor_type: SensorType) -> tuple:
    """Look up the (min, max) expected range for a sensor type on a signature."""
    mapping = {
        SensorType.THERMAL_IMAGING: sig.thermal_imaging_c,
        SensorType.PIR_MOTION: sig.pir_motion,
        SensorType.ACOUSTIC: sig.acoustic_db,
        SensorType.CO2: sig.co2_ppm,
        SensorType.HEART_RATE_RADAR: sig.heart_rate_radar_bpm,
        SensorType.RGB_CAMERA: sig.rgb_camera_conf,
        SensorType.WATER_LEVEL: getattr(sig, "water_level_cm", (0.0, 0.0)),
        SensorType.WATER_FLOW: getattr(sig, "water_flow_ms", (0.0, 0.0)),
        SensorType.GAS_CONCENTRATION: getattr(sig, "gas_concentration_ppm", (0.0, 0.0)),
        SensorType.SMOKE_DENSITY: getattr(sig, "smoke_density_pct", (0.0, 0.0)),
    }
    return mapping.get(sensor_type, (0.0, 1.0))


def _sensor_unit(sensor_type: SensorType) -> str:
    return {
        SensorType.THERMAL_IMAGING: "degC",
        SensorType.PIR_MOTION: "motion_index",
        SensorType.ACOUSTIC: "dB",
        SensorType.CO2: "ppm",
        SensorType.HEART_RATE_RADAR: "bpm",
        SensorType.RGB_CAMERA: "confidence",
        SensorType.WATER_LEVEL: "cm",
        SensorType.WATER_FLOW: "m/s",
        SensorType.IMU_TILT: "deg",
        SensorType.IMU_VIBRATION: "g",
        SensorType.GAS_CONCENTRATION: "ppm",
        SensorType.SMOKE_DENSITY: "%",
        SensorType.BAROMETRIC_PRESSURE: "hPa",
        SensorType.RAINFALL_INTENSITY: "mm/hr",
        SensorType.SOIL_MOISTURE: "%",
    }.get(sensor_type, "")


@dataclass
class _SensorTrack:
    """Running random-walk state for one (victim, sensor_type) pair."""
    current_value: float
    range_min: float
    range_max: float

    @property
    def mean(self) -> float:
        return (self.range_min + self.range_max) / 2.0

    @property
    def width(self) -> float:
        return max(self.range_max - self.range_min, 1e-6)

    def step(self, rng: random.Random, noise_multiplier: float = 1.0) -> float:
        sigma = 0.12 * self.width * noise_multiplier
        drift = THETA * (self.mean - self.current_value)
        noise = rng.gauss(0.0, sigma)
        new_value = self.current_value + drift + noise

        # allow a small overshoot beyond the nominal range (real sensors do this)
        overshoot = 0.08 * self.width
        lo, hi = self.range_min - overshoot, self.range_max + overshoot
        new_value = max(lo, min(hi, new_value))

        self.current_value = new_value
        return new_value


@dataclass
class _VictimNode:
    """Simulated sensor-node state for one victim: battery + all sensor tracks."""
    victim: VictimProfile
    tracks: dict = field(default_factory=dict)
    battery_pct: float = BATTERY_START_PCT
    location: GPSCoordinate = None
    enable_water_sensor: bool = False
    enable_water_flow_sensor: bool = False
    charging: bool = False              # solar panel actively adding charge this cycle
    bms_capped: bool = False            # BMS limited the charge below what the panel could deliver
    last_solar_input_pct: float = 0.0   # charge actually applied this cycle (post-BMS-cap)

    # Kit-level IMU: 3-axis accelerometer and inclinometer
    kit_tilt_deg: float = 0.0
    kit_vibration_g: float = 0.0
    acc_x_g: float = 0.0
    acc_y_g: float = 0.0
    acc_z_g: float = 1.0                # 1g baseline gravitational component
    acc_magnitude_g: float = 1.0        # sqrt(x^2 + y^2 + z^2)
    impact_detected: bool = False
    sustained_vibration_cycles: int = 0
    kit_vibration_spike_active: bool = False    # mirrors SensorSimulator._aftershock_active, but per-kit
    kit_vibration_peak_g: float = 0.0
    kit_vibration_cycles_remaining: int = 0
    last_kit_tilt_shift: bool = False           # True only on the exact cycle this kit's tilt just shifted
    last_kit_vibration_spike: bool = False      # True only on the exact cycle this kit's vibration just spiked

    def __post_init__(self):
        sig = self.victim.signature_range
        core_sensors = (
            SensorType.THERMAL_IMAGING,
            SensorType.PIR_MOTION,
            SensorType.ACOUSTIC,
            SensorType.CO2,
            SensorType.HEART_RATE_RADAR,
            SensorType.RGB_CAMERA,
        )
        for st in core_sensors:
            lo, hi = _sensor_range(sig, st)
            self.tracks[st] = _SensorTrack(
                current_value=(lo + hi) / 2.0, range_min=lo, range_max=hi
            )

        if self.enable_water_sensor:
            lo, hi = getattr(sig, "water_level_cm", (0.0, 0.0))
            self.tracks[SensorType.WATER_LEVEL] = _SensorTrack(
                current_value=max(0.0, getattr(self.victim, "initial_water_level_cm", 0.0)),
                range_min=lo,
                range_max=hi,
            )
        if self.enable_water_flow_sensor:
            lo, hi = getattr(sig, "water_flow_ms", (0.0, 0.0))
            self.tracks[SensorType.WATER_FLOW] = _SensorTrack(
                current_value=max(0.0, getattr(self.victim, "initial_water_flow_ms", 0.0)),
                range_min=lo,
                range_max=hi,
            )

        self.location = GPSCoordinate(
            latitude=self.victim.location.latitude,
            longitude=self.victim.location.longitude,
            altitude_m=self.victim.location.altitude_m,
        )


SensorNode = _VictimNode


class GasSmokeSimulationAdapter(GasSmokeSensorInterface):
    """
    Hardware-ready Simulation adapter implementing GasSmokeSensorInterface.
    Provides realistic scenario-driven profiles, rate of change,
    and diagnostic health reporting for gas and smoke probes.
    """
    def __init__(
        self,
        gas_type: GasType = GasType.GENERIC_SMOKE,
        sensor_id: str = "GAS-SMOKE-SITE",
        device_id: str = "DEV-GAS-01",
        location: Optional[GPSCoordinate] = None,
        scenario_profile: str = "NORMAL",
        initial_gas_ppm: float = 10.0,
        initial_smoke_pct: float = 5.0,
    ):
        self.gas_type = gas_type
        self.sensor_id = sensor_id
        self.device_id = device_id
        self.location = location or GPSCoordinate(latitude=32.3740, longitude=77.2490)
        self.scenario_profile = scenario_profile
        self.status = SensorHealthStatus.ONLINE
        self.battery_pct = 98.0
        self.signal_quality = 0.98

        self._gas_concentration = initial_gas_ppm
        self._smoke_density_pct = initial_smoke_pct
        self._prev_gas = initial_gas_ppm
        self._prev_smoke = initial_smoke_pct
        self._rate_of_change_gas = 0.0
        self._rate_of_change_smoke = 0.0
        self.history: list[GasSmokeReading] = []

    def set_gas_type(self, gas_type: GasType) -> None:
        self.gas_type = gas_type

    def set_status(self, status: SensorHealthStatus) -> None:
        self.status = status

    def set_scenario_profile(self, profile: str) -> None:
        self.scenario_profile = profile

    def step(self, rng: Optional[random.Random] = None) -> GasSmokeReading:
        r = rng or random
        self._prev_gas = self._gas_concentration
        self._prev_smoke = self._smoke_density_pct

        prof = self.scenario_profile.upper()
        if prof in ("FIRE", "URBAN_FIRE"):
            self._gas_concentration = min(100.0, self._gas_concentration + r.uniform(5.0, 12.0))
            self._smoke_density_pct = min(100.0, self._smoke_density_pct + r.uniform(8.0, 16.0))
        elif prof in ("WILDFIRE", "FOREST_FIRE"):
            self._gas_concentration = min(80.0, self._gas_concentration + r.uniform(2.0, 6.0))
            self._smoke_density_pct = min(100.0, self._smoke_density_pct + r.uniform(10.0, 18.0))
        elif prof in ("INDUSTRIAL_ACCIDENT", "INDUSTRIAL"):
            self._gas_concentration = min(100.0, self._gas_concentration + r.uniform(12.0, 25.0))
            self._smoke_density_pct = min(100.0, self._smoke_density_pct + r.uniform(4.0, 10.0))
        elif prof in ("CHEMICAL_LEAK", "TOXIC_GAS"):
            self._gas_concentration = min(100.0, self._gas_concentration + r.uniform(12.0, 22.0))
            self._smoke_density_pct = min(15.0, max(2.0, self._smoke_density_pct + r.uniform(-0.5, 0.8)))
        elif prof in ("BUILDING_COLLAPSE", "EARTHQUAKE"):
            self._gas_concentration = min(60.0, self._gas_concentration + r.uniform(1.0, 4.0))
            self._smoke_density_pct = min(70.0, self._smoke_density_pct + r.uniform(3.0, 8.0))
        else: # NORMAL
            self._gas_concentration = max(5.0, min(25.0, self._gas_concentration + r.uniform(-1.0, 1.0)))
            self._smoke_density_pct = max(0.0, min(12.0, self._smoke_density_pct + r.uniform(-0.5, 0.5)))

        self._rate_of_change_gas = round(self._gas_concentration - self._prev_gas, 3)
        self._rate_of_change_smoke = round(self._smoke_density_pct - self._prev_smoke, 3)

        return self.read_sensor()

    def read_sensor(self) -> GasSmokeReading:
        # Determine gas level
        gc = self._gas_concentration
        if gc >= 81.0:
            g_level = GasConcentrationLevel.CRITICAL
        elif gc >= 61.0:
            g_level = GasConcentrationLevel.HIGH
        elif gc >= 31.0:
            g_level = GasConcentrationLevel.ELEVATED
        else:
            g_level = GasConcentrationLevel.NORMAL

        # Determine smoke level
        sm = self._smoke_density_pct
        if sm >= 76.0:
            s_level = SmokeLevel.CRITICAL
        elif sm >= 51.0:
            s_level = SmokeLevel.HIGH
        elif sm >= 26.0:
            s_level = SmokeLevel.MODERATE
        elif sm >= 1.0:
            s_level = SmokeLevel.LOW
        else:
            s_level = SmokeLevel.NO_SMOKE

        reading = GasSmokeReading(
            sensor_id=self.sensor_id,
            device_id=self.device_id,
            gas_type=self.gas_type,
            gas_concentration=round(self._gas_concentration, 2),
            gas_unit="ppm",
            gas_level=g_level,
            smoke_density_pct=round(self._smoke_density_pct, 2),
            smoke_level=s_level,
            rate_of_change_gas=self._rate_of_change_gas,
            rate_of_change_smoke=self._rate_of_change_smoke,
            location=self.location,
            status=self.status,
            confidence=0.95 if self.status == SensorHealthStatus.ONLINE else (0.5 if self.status == SensorHealthStatus.DEGRADED else 0.0),
            quality=self.signal_quality,
        )
        self.history.append(reading)
        if len(self.history) > 100:
            self.history.pop(0)
        return reading

    def get_health(self) -> SensorHealth:
        from datetime import datetime, timezone
        return SensorHealth(
            sensor_id=self.sensor_id,
            sensor_type=SensorType.GAS_CONCENTRATION,
            status=self.status,
            battery_pct=round(self.battery_pct, 1),
            signal_quality=round(self.signal_quality, 2),
            error_message="Sensor offline / signal unacquired" if self.status == SensorHealthStatus.OFFLINE else None,
            last_heartbeat=datetime.now(timezone.utc).isoformat(),
        )


class BarometricPressureSimulationAdapter(BarometricPressureInterface):
    """
    Hardware-ready Simulation adapter implementing BarometricPressureInterface.
    Provides realistic scenario-driven profiles, rate of change, trend detection,
    and diagnostic health reporting for Barometric Pressure sensors (BMP280/BME280/Sim).
    """
    def __init__(
        self,
        sensor_id: str = "ENV-BARO-01",
        device_id: str = "DEV-BARO-01",
        location: Optional[GPSCoordinate] = None,
        scenario_profile: str = "NORMAL_WEATHER",
        initial_pressure_hpa: float = 1013.25,
    ):
        self.sensor_id = sensor_id
        self.device_id = device_id
        self.location = location or GPSCoordinate(latitude=32.3740, longitude=77.2490)
        self.scenario_profile = scenario_profile
        self.status = SensorHealthStatus.ONLINE
        self.battery_pct = 99.0
        self.signal_quality = 0.99
        self.sampling_interval_s = PRESSURE_CONFIG.sampling_interval_seconds
        
        self._pressure_hpa = initial_pressure_hpa
        self._prev_pressure_hpa = initial_pressure_hpa
        self._rate_of_change = 0.0
        self.history: list[BarometricPressureReading] = []
        self._history_deque: deque[float] = deque(maxlen=PRESSURE_CONFIG.history_window_size)
        self._history_deque.append(initial_pressure_hpa)

    def set_status(self, status: SensorHealthStatus) -> None:
        self.status = status

    def set_sampling_interval(self, seconds: float) -> None:
        self.sampling_interval_s = seconds

    def set_scenario_profile(self, profile: str) -> None:
        self.scenario_profile = profile

    def step(self, rng: Optional[random.Random] = None) -> BarometricPressureReading:
        r = rng or random
        self._prev_pressure_hpa = self._pressure_hpa
        prof = self.scenario_profile.upper()

        if prof in ("NORMAL", "NORMAL_WEATHER"):
            noise = r.uniform(-0.4, 0.4)
            self._pressure_hpa = max(1008.0, min(1018.0, self._pressure_hpa * 0.7 + 1013.25 * 0.3 + noise))
        elif prof in ("FALLING", "FALLING_PRESSURE"):
            self._pressure_hpa = max(998.0, self._pressure_hpa - r.uniform(1.5, 2.5))
        elif prof in ("RAPID", "RAPID_PRESSURE_DROP", "RAPID_DROP"):
            self._pressure_hpa = max(980.0, self._pressure_hpa - r.uniform(3.5, 5.0))
        elif prof in ("CYCLONE", "SEVERE_CYCLONE"):
            self._pressure_hpa = max(955.0, self._pressure_hpa - r.uniform(4.0, 7.5))
        elif prof in ("STORM_SURGE", "STORM"):
            self._pressure_hpa = max(965.0, self._pressure_hpa - r.uniform(3.0, 6.0))
        elif prof in ("FLOOD", "FLOOD_WEATHER"):
            self._pressure_hpa = max(990.0, self._pressure_hpa - r.uniform(0.8, 2.0))
        elif prof in ("MULTI_HAZARD", "MULTI_HAZARD_DISASTER"):
            self._pressure_hpa = max(960.0, self._pressure_hpa - r.uniform(2.5, 5.5))
        else:
            self._pressure_hpa = max(990.0, min(1030.0, self._pressure_hpa + r.uniform(-0.5, 0.5)))

        self._rate_of_change = round(self._pressure_hpa - self._prev_pressure_hpa, 3)
        self._history_deque.append(self._pressure_hpa)

        return self.read_sensor()

    def read_sensor(self) -> BarometricPressureReading:
        rate = self._rate_of_change
        cum_drop = (self._history_deque[0] - self._pressure_hpa) if len(self._history_deque) > 1 else abs(rate)

        if rate <= -PRESSURE_CONFIG.rapid_falling_threshold_hpa_per_cycle or (rate <= 0 and cum_drop >= PRESSURE_CONFIG.anomaly_absolute_drop_hpa):
            trend = PressureTrend.RAPIDLY_FALLING
        elif rate <= -PRESSURE_CONFIG.falling_threshold_hpa_per_cycle or (rate <= 0 and cum_drop >= 4.0):
            trend = PressureTrend.FALLING
        elif rate >= PRESSURE_CONFIG.rapid_rising_threshold_hpa_per_cycle:
            trend = PressureTrend.RAPIDLY_RISING
        elif rate >= PRESSURE_CONFIG.rising_threshold_hpa_per_cycle:
            trend = PressureTrend.RISING
        else:
            trend = PressureTrend.STABLE
        if self._pressure_hpa <= PRESSURE_CONFIG.critical_plunge_threshold_hpa or rate <= -6.0 or cum_drop >= PRESSURE_CONFIG.critical_drop_threshold_hpa:
            drop_severity = PressureDropSeverity.CRITICAL_DROP
            anomaly_level = PressureAnomalyLevel.CRITICAL
        elif self._pressure_hpa <= PRESSURE_CONFIG.severe_cyclone_threshold_hpa or rate <= -PRESSURE_CONFIG.rapid_falling_threshold_hpa_per_cycle or cum_drop >= PRESSURE_CONFIG.anomaly_absolute_drop_hpa:
            drop_severity = PressureDropSeverity.RAPID_DROP
            anomaly_level = PressureAnomalyLevel.ABNORMAL
        elif rate <= -PRESSURE_CONFIG.falling_threshold_hpa_per_cycle or cum_drop >= 4.0:
            drop_severity = PressureDropSeverity.SIGNIFICANT_DROP
            anomaly_level = PressureAnomalyLevel.NORMAL
        else:
            drop_severity = PressureDropSeverity.NORMAL
            anomaly_level = PressureAnomalyLevel.NORMAL

        reading = BarometricPressureReading(
            sensor_id=self.sensor_id,
            device_id=self.device_id,
            pressure_hpa=round(self._pressure_hpa, 2),
            unit="hPa",
            rate_of_change=self._rate_of_change,
            trend=trend,
            drop_severity=drop_severity,
            anomaly_level=anomaly_level,
            location=self.location,
            status=self.status,
            confidence=0.99 if self.status == SensorHealthStatus.ONLINE else (0.5 if self.status == SensorHealthStatus.DEGRADED else 0.0),
            quality=self.signal_quality,
            metadata={"mode": "SIMULATED"},
        )
        self.history.append(reading)
        if len(self.history) > 100:
            self.history.pop(0)
        return reading

    def get_health(self) -> SensorHealth:
        from datetime import datetime, timezone
        return SensorHealth(
            sensor_id=self.sensor_id,
            sensor_type=SensorType.BAROMETRIC_PRESSURE,
            status=self.status,
            battery_pct=round(self.battery_pct, 1),
            signal_quality=round(self.signal_quality, 2),
            error_message="Sensor offline / atmospheric communication loss" if self.status == SensorHealthStatus.OFFLINE else None,
            last_heartbeat=datetime.now(timezone.utc).isoformat(),
        )


class SensorSimulator:
    """
    Drives per-cycle sensor reading generation for a set of victims.

    Usage:
        sim = SensorSimulator(HIMALAYA_VICTIMS, seed=42, enable_degradation=True)
        readings = sim.generate_cycle()   # -> list[SensorReading], call again each tick
    """

    def __init__(
        self,
        victims: list[VictimProfile] = None,
        seed: Optional[int] = None,
        enable_degradation: bool = True,
        dropout_enabled: bool = True,
        enable_water_sensor: bool = False,
        enable_water_flow_sensor: bool = False,
        enable_solar_charging: bool = False,
        site_environment: SiteEnvironment = None,
    ):
        self.victims = victims if victims is not None else HIMALAYA_VICTIMS
        self.rng = random.Random(seed)
        self.enable_degradation = enable_degradation
        self.dropout_enabled = dropout_enabled
        self.enable_water_sensor = enable_water_sensor
        self.enable_water_flow_sensor = enable_water_flow_sensor
        self.enable_solar_charging = enable_solar_charging
        self.cycle_count = 0
        self.nodes: dict[str, _VictimNode] = {
            v.victim_id: _VictimNode(
                victim=v,
                enable_water_sensor=self.enable_water_sensor,
                enable_water_flow_sensor=self.enable_water_flow_sensor,
            )
            for v in self.victims
        }

        # Site-wide environmental sensors (e.g. rain gauge) - one shared
        # reading for the whole disaster zone, NOT a per-victim track like
        # self.nodes above.
        self.site_environment = site_environment or SiteEnvironment()
        self._rain_mm_hr = self.site_environment.initial_rainfall_mm_hr
        self._soil_moisture_pct = self.site_environment.initial_soil_moisture_pct
        self._vibration_mm_s = self.site_environment.baseline_vibration_mm_s
        self._aftershock_active = False
        self._aftershock_peak_mm_s = 0.0
        self._aftershock_cycles_remaining = 0
        self._tilt_deg = self.site_environment.baseline_tilt_deg
        self._last_vibration_spike = False
        self._last_tilt_shift = False
        self._ambient_temp_c = self.site_environment.initial_ambient_temp_c
        self._humidity_pct = self.site_environment.initial_humidity_pct
        self._gas_ppm = getattr(self.site_environment, "initial_gas_concentration_ppm", 0.0)
        self._smoke_pct = getattr(self.site_environment, "initial_smoke_density_pct", 0.0)
        self._pressure_hpa = getattr(self.site_environment, "initial_barometric_pressure_hpa", 1013.25)

        self.gas_smoke_adapter = GasSmokeSimulationAdapter(
            gas_type=GasType.GENERIC_SMOKE,
            location=getattr(self.site_environment, "site_location", None) or GPSCoordinate(latitude=32.3740, longitude=77.2490),
            initial_gas_ppm=self._gas_ppm if self._gas_ppm > 0 else 10.0,
            initial_smoke_pct=self._smoke_pct if self._smoke_pct > 0 else 5.0,
        )
        self.barometric_adapter = BarometricPressureSimulationAdapter(
            sensor_id="ENV-BARO-01",
            device_id="DEV-BARO-01",
            location=getattr(self.site_environment, "site_location", None) or GPSCoordinate(latitude=32.3740, longitude=77.2490),
            scenario_profile="NORMAL_WEATHER",
            initial_pressure_hpa=self._pressure_hpa if self._pressure_hpa > 0 else 1013.25,
        )

    # ------------------------------------------------------------------- #
    # Degradation model
    # ------------------------------------------------------------------- #

    def _drain_battery(self, node: _VictimNode) -> None:
        """Simulate battery/signal weakening over time (optional realism feature)."""
        drain = BATTERY_DRAIN_MEAN_PCT + self.rng.gauss(0, BATTERY_DRAIN_JITTER_PCT)
        if self.rng.random() < BATTERY_COLD_SNAP_PROB:
            drain += BATTERY_COLD_SNAP_EXTRA_PCT  # simulates Himalayan cold sapping li-ion cells
        node.battery_pct = max(0.0, node.battery_pct - max(drain, 0.0))

    def add_victim(self, victim: VictimProfile) -> None:
        """
        Inject a new victim into an ALREADY-RUNNING simulation (Step 12,
        admin "add person"). Unlike __init__'s bulk node creation, this adds
        exactly one _VictimNode to self.nodes mid-run - the new node starts
        fresh (BATTERY_START_PCT, mid-range track values) and is picked up
        automatically by the very next generate_cycle(), since that method
        already just iterates self.nodes.items().

        Raises ValueError if victim_id already exists - admin-added ids must
        be unique against the running scenario, same as scenario-load-time.
        """
        if victim.victim_id in self.nodes:
            raise ValueError(f"Victim '{victim.victim_id}' already exists in this scenario")

        self.victims.append(victim)
        self.nodes[victim.victim_id] = _VictimNode(
            victim=victim,
            enable_water_sensor=self.enable_water_sensor,
            enable_water_flow_sensor=self.enable_water_flow_sensor,
        )

    def _step_rainfall(self) -> float:
        """
        Rain intensity is bursty, not monotonic - showers come and go.
        Mean-reverts loosely toward the scenario's baseline rate with
        Gaussian jitter scaled by rainfall_volatility_mm_hr.
        """
        baseline = self.site_environment.initial_rainfall_mm_hr
        theta = 0.25
        noise = self.rng.gauss(0, self.site_environment.rainfall_volatility_mm_hr)
        self._rain_mm_hr = max(0.0, self._rain_mm_hr + theta * (baseline - self._rain_mm_hr) + noise)
        return self._rain_mm_hr

    def _step_soil_moisture(self) -> float:
        """
        Soil saturation rises with recent rainfall and drains back down
        slowly (percolation/runoff) when it's dry — mean-reverts toward a
        rain-driven target rather than the static scenario baseline, so a
        dry spell after heavy rain still shows the slope draining out.
        """
        env = self.site_environment
        rain_driven_target = min(
            100.0,
            env.initial_soil_moisture_pct + self._rain_mm_hr * env.soil_saturation_from_rain_pct_per_mm_hr,
        )
        theta = 0.12   # slower reversion than rain itself - soil holds water longer than air does
        noise = self.rng.gauss(0, env.soil_moisture_volatility_pct)
        self._soil_moisture_pct = max(
            0.0, min(100.0, self._soil_moisture_pct + theta * (rain_driven_target - self._soil_moisture_pct) + noise)
        )
        return self._soil_moisture_pct

    def _step_seismic(self) -> tuple:
        """
        Baseline ambient vibration most cycles; occasionally an aftershock
        event triggers (probability aftershock_prob_per_cycle), spikes to a
        random peak PGV, then exponentially decays back to baseline over
        aftershock_decay_cycles - NOT a smooth mean-reverting drift like
        rain/soil, real seismic activity is a discrete event + decay.

        Returns (current_vibration_mm_s, spike_triggered_this_cycle) - the
        second value is True only on the exact cycle a new aftershock
        fires, not for every cycle it's still decaying. Step 9 (tilt) uses
        that fresh-spike moment - not the whole decay tail - to boost the
        probability of a ground/structure shift, modeling a tremor as the
        trigger that makes an already-saturated slope actually give way.
        """
        env = self.site_environment
        baseline = env.baseline_vibration_mm_s
        spike_triggered_this_cycle = False

        if not self._aftershock_active and env.aftershock_prob_per_cycle > 0:
            if self.rng.random() < env.aftershock_prob_per_cycle:
                self._aftershock_active = True
                spike_triggered_this_cycle = True
                self._aftershock_peak_mm_s = self.rng.uniform(
                    env.aftershock_peak_min_mm_s, env.aftershock_peak_max_mm_s
                )
                self._aftershock_cycles_remaining = env.aftershock_decay_cycles

        if self._aftershock_active:
            decay_frac = self._aftershock_cycles_remaining / max(env.aftershock_decay_cycles, 1)
            self._vibration_mm_s = baseline + (self._aftershock_peak_mm_s - baseline) * decay_frac
            self._aftershock_cycles_remaining -= 1
            if self._aftershock_cycles_remaining <= 0:
                self._aftershock_active = False
                self._vibration_mm_s = baseline
        else:
            noise = self.rng.gauss(0, baseline * 0.15)
            self._vibration_mm_s = max(0.0, baseline + noise)

        return self._vibration_mm_s, spike_triggered_this_cycle

    def _step_tilt(self) -> tuple:
        """
        Ground/structure tilt = slow ambient creep + occasional step-shift
        events. Unlike vibration, a shift does NOT decay back - once the
        slope/structure has actually moved, it stays moved (ratchet, not
        oscillation). Shift probability is boosted when the soil is already
        saturated and/or a vibration spike just fired this cycle - the real
        chain reaction: rain -> saturated soil -> a tremor -> the ground
        actually gives way. Soft-coupled via getattr() so this still works
        standalone if Step 7 (soil) / Step 8 (vibration) aren't implemented.

        Returns (current_tilt_deg, is_new_shift_this_cycle).
        """
        env = self.site_environment
        self._tilt_deg = max(
            0.0,
            self._tilt_deg + env.tilt_creep_rate_deg_per_cycle
            + self.rng.gauss(0, env.tilt_creep_rate_deg_per_cycle * 0.5),
        )

        shift_probability = env.tilt_shift_probability
        soil_pct = getattr(self, "_soil_moisture_pct", 0.0)
        if soil_pct >= SOIL_SATURATION_COUPLING_THRESHOLD_PCT:
            shift_probability *= 3.0
        if getattr(self, "_last_vibration_spike", False):
            shift_probability *= 4.0

        is_shift = self.rng.random() < min(shift_probability, 1.0)
        if is_shift:
            lo, hi = env.tilt_shift_range_deg
            self._tilt_deg += self.rng.uniform(lo, hi)

        return self._tilt_deg, is_shift

    def _step_kit_vibration(self, node: _VictimNode) -> tuple:
        """
        Per-kit accelerometer vibration (g-force). Same spike/decay shape
        as _step_seismic(), but scoped to one victim's kit instead of the
        whole site: baseline ambient micro-vibration most cycles (small
        Gaussian jitter around KIT_VIBRATION_BASELINE_G), with an
        occasional disturbance event that spikes to a random peak g and
        exponentially decays back to baseline over
        KIT_VIBRATION_SPIKE_DECAY_CYCLES - representing nearby debris
        movement, an animal, rescuer activity, or the victim knocking the
        unit. This is NOT the site-wide seismic sensor: a spike here means
        "this one kit got shaken," not "the whole slope is moving."

        Returns (current_vibration_g, spike_triggered_this_cycle) - the
        second value is True only on the exact cycle a new disturbance
        fires, not for every cycle it's still decaying (mirrors
        _step_seismic()'s return shape, used by _step_kit_tilt() below the
        same way Step 9's tilt used the site-wide vibration spike).

        Baseline level and spike probability come from
        self.site_environment (kit_vibration_baseline_g /
        kit_vibration_spike_probability), same pattern _step_seismic()
        uses env.baseline_vibration_mm_s - so a scenario config (e.g. an
        active collapse zone) can make kits shake more than the module
        defaults, without touching this method.
        """
        env = self.site_environment
        baseline = getattr(env, "kit_vibration_baseline_g", KIT_VIBRATION_BASELINE_G)
        spike_prob = getattr(env, "kit_vibration_spike_probability", KIT_VIBRATION_SPIKE_PROB_PER_CYCLE)
        spike_triggered_this_cycle = False

        if not node.kit_vibration_spike_active and self.rng.random() < spike_prob:
            node.kit_vibration_spike_active = True
            spike_triggered_this_cycle = True
            node.kit_vibration_peak_g = self.rng.uniform(
                KIT_VIBRATION_SPIKE_PEAK_MIN_G, KIT_VIBRATION_SPIKE_PEAK_MAX_G
            )
            node.kit_vibration_cycles_remaining = KIT_VIBRATION_SPIKE_DECAY_CYCLES

        if node.kit_vibration_spike_active:
            decay_frac = node.kit_vibration_cycles_remaining / max(KIT_VIBRATION_SPIKE_DECAY_CYCLES, 1)
            node.kit_vibration_g = baseline + (node.kit_vibration_peak_g - baseline) * decay_frac
            node.kit_vibration_cycles_remaining -= 1
            if node.kit_vibration_cycles_remaining <= 0:
                node.kit_vibration_spike_active = False
                node.kit_vibration_g = baseline
        else:
            noise = self.rng.gauss(0, KIT_VIBRATION_BASELINE_NOISE_G)
            node.kit_vibration_g = max(0.0, baseline + noise)

        # 3-Axis IMU Calculation
        angle = self.rng.uniform(0, 2 * math.pi)
        node.acc_x_g = round(node.kit_vibration_g * math.cos(angle) + self.rng.gauss(0, 0.003), 3)
        node.acc_y_g = round(node.kit_vibration_g * math.sin(angle) + self.rng.gauss(0, 0.003), 3)
        # z-axis includes 1g Earth gravity + vertical disturbance
        node.acc_z_g = round(1.0 + node.kit_vibration_g * 0.4 + self.rng.gauss(0, 0.003), 3)
        node.acc_magnitude_g = round(math.sqrt(node.acc_x_g**2 + node.acc_y_g**2 + node.acc_z_g**2), 3)
        node.impact_detected = bool(node.acc_magnitude_g > 1.6 or spike_triggered_this_cycle)
        if node.kit_vibration_g > 0.08:
            node.sustained_vibration_cycles += 1
        else:
            node.sustained_vibration_cycles = max(0, node.sustained_vibration_cycles - 1)

        return node.kit_vibration_g, spike_triggered_this_cycle

    def _step_kit_tilt(self, node: _VictimNode) -> tuple:
        """
        Per-kit inclinometer tilt (degrees from vertical) - slow ambient
        creep + occasional step-shift, same ratchet shape as _step_tilt()
        (a shift does NOT decay back - once this kit has actually tipped,
        it stays tipped) but scoped to one victim's kit instead of the
        site-wide slope/structure. Shift probability is boosted when this
        kit's own vibration just spiked this cycle (soft-coupled via
        getattr, same pattern _step_tilt() uses for the site-wide
        vibration coupling) - a kit that just got shaken is more likely to
        have also tipped over.

        Returns (current_kit_tilt_deg, is_new_shift_this_cycle).
        """
        env = self.site_environment
        creep_rate = getattr(env, "kit_tilt_creep_rate_deg_per_cycle", KIT_TILT_CREEP_RATE_DEG_PER_CYCLE)
        node.kit_tilt_deg = max(
            0.0,
            node.kit_tilt_deg + creep_rate
            + self.rng.gauss(0, creep_rate * 0.5),
        )

        shift_probability = getattr(env, "kit_tilt_shift_probability", KIT_TILT_SHIFT_PROBABILITY)
        if getattr(node, "last_kit_vibration_spike", False):
            shift_probability *= KIT_TILT_VIBRATION_COUPLING_MULTIPLIER

        is_shift = self.rng.random() < min(shift_probability, 1.0)
        if is_shift:
            lo, hi = KIT_TILT_SHIFT_RANGE_DEG
            node.kit_tilt_deg += self.rng.uniform(lo, hi)

        return node.kit_tilt_deg, is_shift

    def _step_temperature(self) -> float:
        """Ambient air temperature - site-wide."""
        env = self.site_environment
        diurnal = env.temp_diurnal_swing_c * self._solar_irradiance_factor()
        target = env.initial_ambient_temp_c + diurnal
        theta = 0.2
        noise = self.rng.gauss(0, env.ambient_temp_volatility_c)
        self._ambient_temp_c = self._ambient_temp_c + theta * (target - self._ambient_temp_c) + noise
        return self._ambient_temp_c

    def _step_humidity(self) -> float:
        """Relative humidity - site-wide."""
        env = self.site_environment
        rain_driven_target = min(
            100.0,
            env.initial_humidity_pct + self._rain_mm_hr * env.humidity_rain_amplifier_pct_per_mm_hr,
        )
        theta = 0.15
        noise = self.rng.gauss(0, env.humidity_volatility_pct)
        self._humidity_pct = max(
            0.0, min(100.0, self._humidity_pct + theta * (rain_driven_target - self._humidity_pct) + noise)
        )
        return self._humidity_pct

    def _step_gas(self) -> float:
        """Ambient toxic/combustible gas concentration (ppm)."""
        env = self.site_environment
        baseline = getattr(env, "initial_gas_concentration_ppm", 0.0)
        volatility = getattr(env, "gas_volatility_ppm", 2.0)
        theta = 0.18
        noise = self.rng.gauss(0, volatility)
        self._gas_ppm = max(0.0, getattr(self, "_gas_ppm", baseline) + theta * (baseline - getattr(self, "_gas_ppm", baseline)) + noise)
        return self._gas_ppm

    def _step_smoke(self) -> float:
        """Ambient smoke / optical density (%)."""
        env = self.site_environment
        baseline = getattr(env, "initial_smoke_density_pct", 0.0)
        volatility = getattr(env, "smoke_volatility_pct", 1.0)
        theta = 0.20
        noise = self.rng.gauss(0, volatility)
        self._smoke_pct = max(0.0, min(100.0, getattr(self, "_smoke_pct", baseline) + theta * (baseline - getattr(self, "_smoke_pct", baseline)) + noise))
        return self._smoke_pct

    def _step_pressure(self) -> float:
        """Barometric atmospheric pressure (hPa)."""
        env = self.site_environment
        baseline = getattr(env, "initial_barometric_pressure_hpa", 1013.25)
        volatility = getattr(env, "pressure_volatility_hpa", 0.5)
        drop_rate = getattr(env, "pressure_drop_rate_hpa_per_cycle", 0.0)
        target = max(870.0, baseline - drop_rate * self.cycle_count)
        theta = 0.25
        noise = self.rng.gauss(0, volatility)
        self._pressure_hpa = getattr(self, "_pressure_hpa", baseline) + theta * (target - getattr(self, "_pressure_hpa", baseline)) + noise
        return self._pressure_hpa

    def _solar_irradiance_factor(self) -> float:
        phase = (self.cycle_count % SOLAR_CYCLE_LENGTH_CYCLES) / SOLAR_CYCLE_LENGTH_CYCLES
        raw = math.sin(math.pi * phase * 2)
        return max(0.0, raw)

    def _apply_solar_charging(self, node: _VictimNode) -> None:
        node.charging = False
        node.bms_capped = False
        node.last_solar_input_pct = 0.0

        irradiance = self._solar_irradiance_factor()
        if irradiance <= 0.0:
            return

        if node.battery_pct >= BMS_OVERCHARGE_CEILING_PCT:
            return

        cloud_factor = 1.0 - self.rng.random() * SOLAR_CLOUD_VARIATION
        raw_charge = irradiance * SOLAR_PEAK_CHARGE_PCT * cloud_factor
        capped_charge = min(raw_charge, BMS_MAX_CHARGE_RATE_PCT)
        bms_capped = capped_charge < raw_charge

        headroom = BMS_OVERCHARGE_CEILING_PCT - node.battery_pct
        applied_charge = min(capped_charge, headroom)
        if applied_charge < capped_charge:
            bms_capped = True

        node.battery_pct = min(BMS_OVERCHARGE_CEILING_PCT, node.battery_pct + applied_charge)
        node.charging = applied_charge > 0.0
        node.bms_capped = bms_capped
        node.last_solar_input_pct = round(applied_charge, 3)

    def _degraded_confidence(self, node: _VictimNode) -> float:
        if not self.enable_degradation:
            return 1.0
        if node.battery_pct >= 70.0:
            return 1.0
        frac = node.battery_pct / 70.0
        return max(CONFIDENCE_FLOOR, frac)

    def _should_drop_reading(self, node: _VictimNode) -> bool:
        if not (self.enable_degradation and self.dropout_enabled):
            return False
        if node.battery_pct >= DROPOUT_BATTERY_THRESHOLD_PCT:
            return False
        severity = 1.0 - (node.battery_pct / DROPOUT_BATTERY_THRESHOLD_PCT)
        prob = severity * DROPOUT_PROB_AT_ZERO_BATTERY
        return self.rng.random() < prob

    def _noise_multiplier(self, node: _VictimNode) -> float:
        if not self.enable_degradation:
            return 1.0
        if node.battery_pct >= 50.0:
            return 1.0
        return 1.0 + (50.0 - node.battery_pct) / 50.0 * 1.5

    def _jitter_location(self, node: _VictimNode) -> GPSCoordinate:
        node.location.latitude += self.rng.gauss(0, GPS_JITTER_DEG)
        node.location.longitude += self.rng.gauss(0, GPS_JITTER_DEG)
        return node.location

    def _step_water_level(self, node: _VictimNode) -> float:
        rate = node.victim.water_rising_rate_cm_per_cycle
        rate += self._rain_mm_hr * self.site_environment.rain_to_water_rise_amplifier
        jitter = self.rng.gauss(0, max(rate * 0.15, 0.3))
        track = node.tracks[SensorType.WATER_LEVEL]
        track.current_value = max(0.0, track.current_value + rate + jitter)
        return track.current_value

    def _step_water_flow(self, node: _VictimNode) -> float:
        track = node.tracks[SensorType.WATER_FLOW]
        rising_rate = node.victim.water_rising_rate_cm_per_cycle
        drift_bonus = min(rising_rate * 0.08, 0.5)
        volatility = node.victim.water_flow_volatility_ms
        noise = self.rng.gauss(0, volatility)
        new_value = max(0.0, track.current_value + drift_bonus * 0.1 + noise * 0.3)
        track.current_value = new_value
        return new_value

    # ------------------------------------------------------------------- #
    # Public API
    # ------------------------------------------------------------------- #

    def generate_cycle(self) -> list[SensorReading]:
        """Advance the simulation by one cycle and return all readings produced."""
        self.cycle_count += 1
        self._step_rainfall()
        self._accumulated_rain_mm = getattr(self, "_accumulated_rain_mm", 0.0) + (self._rain_mm_hr / 3600.0) * 5.0
        self._step_soil_moisture()
        self._vibration_mm_s, vibration_spike_this_cycle = self._step_seismic()
        self._last_vibration_spike = vibration_spike_this_cycle
        self._tilt_deg, tilt_shift_this_cycle = self._step_tilt()
        self._last_tilt_shift = tilt_shift_this_cycle
        self._step_temperature()
        self._step_humidity()
        self._step_gas()
        self._step_smoke()
        self._step_pressure()

        readings: list[SensorReading] = []

        # Victim-specific sensor readings
        for victim_id, node in self.nodes.items():
            if self.enable_degradation:
                self._drain_battery(node)
            if self.enable_solar_charging:
                self._apply_solar_charging(node)

            if self._should_drop_reading(node):
                node.last_kit_tilt_shift = False
                node.last_kit_vibration_spike = False
                continue

            confidence = self._degraded_confidence(node)
            noise_mult = self._noise_multiplier(node)
            location = self._jitter_location(node)
            is_noisy = noise_mult > 1.0 or confidence < 0.9

            kit_vibration_g, kit_vibration_spike = self._step_kit_vibration(node)
            node.last_kit_vibration_spike = kit_vibration_spike
            kit_tilt_deg, kit_tilt_shift = self._step_kit_tilt(node)
            node.last_kit_tilt_shift = kit_tilt_shift

            health_status = SensorHealthStatus.ONLINE
            if node.battery_pct <= 0.0:
                health_status = SensorHealthStatus.OFFLINE
            elif node.battery_pct < 25.0 or is_noisy:
                health_status = SensorHealthStatus.DEGRADED

            for sensor_type, track in node.tracks.items():
                if sensor_type == SensorType.WATER_LEVEL:
                    value = self._step_water_level(node)
                elif sensor_type == SensorType.WATER_FLOW:
                    value = self._step_water_flow(node)
                else:
                    value = track.step(self.rng, noise_multiplier=noise_mult)
                reading = SensorReading(
                    sensor_type=sensor_type,
                    value=round(value, 2),
                    unit=_sensor_unit(sensor_type),
                    location=GPSCoordinate(
                        latitude=location.latitude,
                        longitude=location.longitude,
                        altitude_m=location.altitude_m,
                    ),
                    victim_id=victim_id,
                    confidence=round(confidence, 2),
                    noisy=is_noisy,
                    device_id=f"KIT-{victim_id}",
                    status=health_status,
                    quality=round(confidence, 2),
                )
                readings.append(reading)

            # IMU readings
            for imu_type, imu_value in (
                (SensorType.IMU_TILT, kit_tilt_deg),
                (SensorType.IMU_VIBRATION, kit_vibration_g),
            ):
                reading = SensorReading(
                    sensor_type=imu_type,
                    value=round(imu_value, 3),
                    unit=_sensor_unit(imu_type),
                    location=GPSCoordinate(
                        latitude=location.latitude,
                        longitude=location.longitude,
                        altitude_m=location.altitude_m,
                    ),
                    victim_id=victim_id,
                    confidence=round(confidence, 2),
                    noisy=is_noisy,
                    device_id=f"KIT-{victim_id}",
                    status=health_status,
                    quality=round(confidence, 2),
                    raw_data={
                        "acc_x_g": node.acc_x_g,
                        "acc_y_g": node.acc_y_g,
                        "acc_z_g": node.acc_z_g,
                        "acc_magnitude_g": node.acc_magnitude_g,
                        "impact_detected": node.impact_detected,
                        "sustained_vibration_cycles": node.sustained_vibration_cycles,
                    } if imu_type == SensorType.IMU_VIBRATION else {"tilt_deg": kit_tilt_deg},
                )
                readings.append(reading)

        return readings

    def get_sensor_health_report(self) -> list[SensorHealth]:
        """Generate structured health report for every active sensor channel."""
        health_list: list[SensorHealth] = []
        for vid, node in self.nodes.items():
            status = SensorHealthStatus.ONLINE
            error_msg = None
            if node.battery_pct <= 0.0:
                status = SensorHealthStatus.OFFLINE
                error_msg = "Battery depleted (0%)"
            elif node.battery_pct < 20.0:
                status = SensorHealthStatus.DEGRADED
                error_msg = f"Low battery warning ({round(node.battery_pct, 1)}%)"

            for st in node.tracks.keys():
                health_list.append(SensorHealth(
                    sensor_id=f"SENS-{vid}-{st.value}",
                    sensor_type=st,
                    status=status,
                    battery_pct=round(node.battery_pct, 1),
                    signal_quality=round(self._degraded_confidence(node), 2),
                    error_message=error_msg,
                ))

            # Kit IMU
            health_list.append(SensorHealth(
                sensor_id=f"SENS-{vid}-IMU",
                sensor_type=SensorType.IMU_VIBRATION,
                status=status,
                battery_pct=round(node.battery_pct, 1),
                signal_quality=round(self._degraded_confidence(node), 2),
                error_message=error_msg,
            ))

        # Site-wide Environmental Gauges
        for st, sid in [
            (SensorType.RAINFALL_INTENSITY, "ENV-RAIN-01"),
            (SensorType.SOIL_MOISTURE, "ENV-SOIL-01"),
            (SensorType.BAROMETRIC_PRESSURE, "ENV-BARO-01"),
            (SensorType.GAS_CONCENTRATION, "ENV-GAS-01"),
            (SensorType.SMOKE_DENSITY, "ENV-SMOKE-01"),
        ]:
            health_list.append(SensorHealth(
                sensor_id=sid,
                sensor_type=st,
                status=SensorHealthStatus.ONLINE,
                battery_pct=100.0,
                signal_quality=0.99,
                error_message=None,
            ))

        return health_list

    def battery_report(self) -> dict:
        """Convenience accessor for current battery levels."""
        return {vid: round(node.battery_pct, 1) for vid, node in self.nodes.items()}

    def power_report(self) -> dict:
        return {
            vid: {
                "battery_pct": round(node.battery_pct, 1),
                "charging": bool(self.enable_solar_charging and node.charging),
                "solar_input_pct": round(node.last_solar_input_pct, 3) if self.enable_solar_charging else 0.0,
                "bms_capped": bool(self.enable_solar_charging and node.bms_capped),
                "power_source": "solar+battery" if self.enable_solar_charging else "battery",
            }
            for vid, node in self.nodes.items()
        }

    def is_daylight(self) -> bool:
        return self.enable_solar_charging and self._solar_irradiance_factor() > 0.0

    def water_report(self) -> dict:
        if not self.enable_water_sensor:
            return {}
        return {
            vid: round(node.tracks[SensorType.WATER_LEVEL].current_value, 1)
            for vid, node in self.nodes.items()
            if SensorType.WATER_LEVEL in node.tracks
        }

    def rain_report(self) -> dict:
        return {
            "rainfall_mm_hr": round(self._rain_mm_hr, 2),
            "accumulated_rain_mm": round(getattr(self, "_accumulated_rain_mm", 0.0), 2),
        }

    def soil_report(self) -> dict:
        return {"soil_moisture_pct": round(self._soil_moisture_pct, 1)}

    def seismic_report(self) -> dict:
        return {
            "vibration_mm_s": round(self._vibration_mm_s, 2),
            "aftershock_active": self._aftershock_active,
        }

    def tilt_report(self) -> dict:
        return {
            "tilt_deg": round(self._tilt_deg, 2),
            "shift_detected": bool(getattr(self, "_last_tilt_shift", False)),
        }

    def gas_report(self) -> dict:
        return {"gas_concentration_ppm": round(getattr(self, "_gas_ppm", 0.0), 2)}

    def smoke_report(self) -> dict:
        return {"smoke_density_pct": round(getattr(self, "_smoke_pct", 0.0), 2)}

    def pressure_report(self) -> dict:
        return {"barometric_pressure_hpa": round(getattr(self, "_pressure_hpa", 1013.25), 2)}

    def imu_report(self) -> dict:
        return {
            vid: {
                "kit_tilt_deg": round(node.kit_tilt_deg, 2),
                "kit_vibration_g": round(node.kit_vibration_g, 3),
                "acc_magnitude_g": round(getattr(node, "acc_magnitude_g", 1.0), 3),
                "impact_detected": getattr(node, "impact_detected", False),
                "sustained_vibration_cycles": getattr(node, "sustained_vibration_cycles", 0),
                "kit_disturbed": bool(node.last_kit_tilt_shift or node.last_kit_vibration_spike),
            }
            for vid, node in self.nodes.items()
        }

    def imu_3axis_report(self) -> dict:
        return {
            vid: {
                "acc_x_g": round(getattr(node, "acc_x_g", 0.0), 3),
                "acc_y_g": round(getattr(node, "acc_y_g", 0.0), 3),
                "acc_z_g": round(getattr(node, "acc_z_g", 1.0), 3),
                "ax_g": round(getattr(node, "acc_x_g", 0.0), 3),
                "ay_g": round(getattr(node, "acc_y_g", 0.0), 3),
                "az_g": round(getattr(node, "acc_z_g", 1.0), 3),
                "magnitude_g": round(getattr(node, "acc_magnitude_g", 1.0), 3),
                "tilt_deg": round(node.kit_tilt_deg, 2),
                "impact_detected": getattr(node, "impact_detected", False),
                "sustained_vibration": getattr(node, "sustained_vibration_cycles", 0) > 0,
                "sustained_vibration_cycles": getattr(node, "sustained_vibration_cycles", 0),
            }
            for vid, node in self.nodes.items()
        }

    def temperature_report(self) -> dict:
        return {"ambient_temp_c": round(self._ambient_temp_c, 1)}

    def humidity_report(self) -> dict:
        return {"humidity_pct": round(self._humidity_pct, 1)}

    def water_flow_report(self) -> dict:
        if not self.enable_water_flow_sensor:
            return {}
        return {
            vid: round(node.tracks[SensorType.WATER_FLOW].current_value, 2)
            for vid, node in self.nodes.items()
            if SensorType.WATER_FLOW in node.tracks
        }

    def environmental_full_report(self) -> dict:
        return {
            "rainfall_mm_hr": round(self._rain_mm_hr, 2),
            "accumulated_rain_mm": round(getattr(self, "_accumulated_rain_mm", 0.0), 2),
            "soil_moisture_pct": round(self._soil_moisture_pct, 1),
            "vibration_mm_s": round(self._vibration_mm_s, 2),
            "aftershock_active": self._aftershock_active,
            "tilt_deg": round(self._tilt_deg, 2),
            "ambient_temp_c": round(self._ambient_temp_c, 1),
            "humidity_pct": round(self._humidity_pct, 1),
            "gas_concentration_ppm": round(getattr(self, "_gas_ppm", 0.0), 2),
            "smoke_density_pct": round(getattr(self, "_smoke_pct", 0.0), 2),
            "barometric_pressure_hpa": round(getattr(self, "_pressure_hpa", 1013.25), 2),
        }

    def generate_environmental_readings(self) -> list[SensorReading]:
        """Generate site-wide environmental readings for intelligence and analysis."""
        site_loc = self.victims[0].location if self.victims else GPSCoordinate(0.0, 0.0)
        return [
            SensorReading(
                sensor_type=SensorType.RAINFALL_INTENSITY,
                value=round(self._rain_mm_hr, 2),
                unit="mm/hr",
                location=site_loc,
                device_id="ENV-RAIN-01",
                confidence=0.98,
                status=SensorHealthStatus.ONLINE,
                quality=0.98,
                raw_data={"accumulated_mm": round(getattr(self, "_accumulated_rain_mm", 0.0), 2)},
            ),
            SensorReading(
                sensor_type=SensorType.SOIL_MOISTURE,
                value=round(self._soil_moisture_pct, 1),
                unit="%",
                location=site_loc,
                device_id="ENV-SOIL-01",
                confidence=0.95,
                status=SensorHealthStatus.ONLINE,
                quality=0.95,
            ),
            SensorReading(
                sensor_type=SensorType.BAROMETRIC_PRESSURE,
                value=round(getattr(self, "_pressure_hpa", 1013.25), 2),
                unit="hPa",
                location=site_loc,
                device_id="ENV-BARO-01",
                confidence=0.99,
                status=SensorHealthStatus.ONLINE,
                quality=0.99,
            ),
            SensorReading(
                sensor_type=SensorType.GAS_CONCENTRATION,
                value=round(getattr(self, "_gas_ppm", 0.0), 2),
                unit="ppm",
                location=site_loc,
                device_id="ENV-GAS-01",
                confidence=0.95,
                status=SensorHealthStatus.ONLINE,
                quality=0.95,
            ),
            SensorReading(
                sensor_type=SensorType.SMOKE_DENSITY,
                value=round(getattr(self, "_smoke_pct", 0.0), 2),
                unit="%",
                location=site_loc,
                device_id="ENV-SMOKE-01",
                confidence=0.95,
                status=SensorHealthStatus.ONLINE,
                quality=0.95,
            ),
        ]

    def reset(self) -> None:
        """Reset the simulation to cycle 0 with fresh battery/track state."""
        self.cycle_count = 0
        self.nodes = {
            v.victim_id: _VictimNode(
                victim=v,
                enable_water_sensor=self.enable_water_sensor,
                enable_water_flow_sensor=self.enable_water_flow_sensor,
            )
            for v in self.victims
        }
        self._rain_mm_hr = self.site_environment.initial_rainfall_mm_hr
        self._accumulated_rain_mm = 0.0
        self._soil_moisture_pct = self.site_environment.initial_soil_moisture_pct
        self._vibration_mm_s = self.site_environment.baseline_vibration_mm_s
        self._aftershock_active = False
        self._aftershock_peak_mm_s = 0.0
        self._aftershock_cycles_remaining = 0
        self._tilt_deg = self.site_environment.baseline_tilt_deg
        self._last_vibration_spike = False
        self._last_tilt_shift = False
        self._gas_ppm = getattr(self.site_environment, "initial_gas_concentration_ppm", 0.0)
        self._smoke_pct = getattr(self.site_environment, "initial_smoke_density_pct", 0.0)
        self._pressure_hpa = getattr(self.site_environment, "initial_barometric_pressure_hpa", 1013.25)

        self.gas_smoke_adapter = GasSmokeSimulationAdapter(
            gas_type=GasType.GENERIC_SMOKE,
            location=getattr(self.site_environment, "site_location", None) or GPSCoordinate(latitude=32.3740, longitude=77.2490),
            initial_gas_ppm=self._gas_ppm if self._gas_ppm > 0 else 10.0,
            initial_smoke_pct=self._smoke_pct if self._smoke_pct > 0 else 5.0,
        )
        self.barometric_adapter = BarometricPressureSimulationAdapter(
            sensor_id="ENV-BARO-01",
            device_id="DEV-BARO-01",
            location=getattr(self.site_environment, "site_location", None) or GPSCoordinate(latitude=32.3740, longitude=77.2490),
            scenario_profile="NORMAL_WEATHER",
            initial_pressure_hpa=self._pressure_hpa if self._pressure_hpa > 0 else 1013.25,
        )

    def gas_smoke_report(self) -> dict:
        """Structured comprehensive report from the gas/smoke module."""
        reading = self.gas_smoke_adapter.read_sensor()
        return reading.to_dict()

    def generate_gas_smoke_readings(self) -> list[GasSmokeReading]:
        """Generate one cycle of validated gas/smoke readings."""
        # Synchronize with simulator environmental stepping
        self.gas_smoke_adapter._gas_concentration = getattr(self, "_gas_ppm", self.gas_smoke_adapter._gas_concentration)
        self.gas_smoke_adapter._smoke_density_pct = getattr(self, "_smoke_pct", self.gas_smoke_adapter._smoke_density_pct)
        reading = self.gas_smoke_adapter.step(self.rng)
        return [reading]

    def barometric_pressure_report(self) -> dict:
        """Structured comprehensive report from the barometric pressure module."""
        reading = self.barometric_adapter.read_sensor()
        return reading.to_dict()

    def generate_barometric_readings(self) -> list[BarometricPressureReading]:
        """Generate one cycle of validated barometric pressure readings."""
        reading = self.barometric_adapter.step(self.rng)
        self._pressure_hpa = reading.pressure_hpa
        return [reading]
