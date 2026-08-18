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
    VictimProfile,
    GPSCoordinate,
    HIMALAYA_VICTIMS,
)
from scenario_loader import SiteEnvironment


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

# Solar charging + Battery Management System (BMS) model (optional realism
# feature, independent of the drain model above - a field kit with a solar
# panel + BMS drains during the mission just like a battery-only kit, but
# also recovers charge during daylight, capped by the BMS to protect the cells).
SOLAR_CYCLE_LENGTH_CYCLES = 60         # simulated cycles per full day/night cycle
SOLAR_PEAK_CHARGE_PCT = 0.55           # max panel charge added per cycle at solar noon, before BMS cap
SOLAR_CLOUD_VARIATION = 0.30           # cloud cover attenuates panel output cycle-to-cycle (0-1 fraction)
BMS_MAX_CHARGE_RATE_PCT = 0.35         # BMS hard cap on charge accepted per cycle (protects cells from fast-charge damage)
BMS_OVERCHARGE_CEILING_PCT = 100.0     # BMS cuts the charging circuit at/above this (anti-overcharge)

# Tilt/inclinometer chain-coupling threshold (Step 9): kept in sync with
# fusion_engine.SOIL_SATURATION_LANDSLIDE_THRESHOLD_PCT. Duplicated here
# (rather than imported) to avoid a circular import between
# sensor_simulator.py and fusion_engine.py.
SOIL_SATURATION_COUPLING_THRESHOLD_PCT = 60.0   # kept in sync with fusion_engine.SOIL_SATURATION_LANDSLIDE_THRESHOLD_PCT

# Kit-level IMU (Step 10): per-victim accelerometer/gyroscope built into
# that victim's own sensor kit - distinct from the site-wide seismic/tilt
# sensors above (_step_seismic/_step_tilt), which report ground movement
# for the whole zone. These constants are kit/device characteristics, not
# scenario config, so (like the battery model above) they live here as
# module-level tunables rather than on SiteEnvironment.
KIT_VIBRATION_BASELINE_G = 0.02             # ambient micro-vibration when the kit is undisturbed (g) - fallback/default, mirrors SiteEnvironment.kit_vibration_baseline_g
KIT_VIBRATION_BASELINE_NOISE_G = 0.008      # cycle-to-cycle jitter around baseline
KIT_VIBRATION_SPIKE_PROB_PER_CYCLE = 0.01   # chance of a disturbance event per cycle (debris, animal, rescuer, victim tapping the unit) - fallback/default, mirrors SiteEnvironment.kit_vibration_spike_probability
KIT_VIBRATION_SPIKE_PEAK_MIN_G = 0.15
KIT_VIBRATION_SPIKE_PEAK_MAX_G = 0.7
KIT_VIBRATION_SPIKE_DECAY_CYCLES = 4        # cycles for a spike to decay back to baseline

KIT_TILT_CREEP_RATE_DEG_PER_CYCLE = 0.01    # ambient slow drift of an undisturbed kit - fallback/default, mirrors SiteEnvironment.kit_tilt_creep_rate_deg_per_cycle
KIT_TILT_SHIFT_PROBABILITY = 0.01           # baseline chance of the kit tipping/shifting per cycle - fallback/default, mirrors SiteEnvironment.kit_tilt_shift_probability
KIT_TILT_SHIFT_RANGE_DEG = (1.0, 6.0)       # how far tilt jumps when the kit tips - a light handheld unit can tip much further than a slope shifts
KIT_TILT_VIBRATION_COUPLING_MULTIPLIER = 4.0   # shift-probability boost when this kit's own vibration just spiked this cycle


def _sensor_range(sig, sensor_type: SensorType) -> tuple:
    """Look up the (min, max) expected range for a sensor type on a signature."""
    mapping = {
        SensorType.THERMAL_IMAGING: sig.thermal_imaging_c,
        SensorType.PIR_MOTION: sig.pir_motion,
        SensorType.ACOUSTIC: sig.acoustic_db,
        SensorType.CO2: sig.co2_ppm,
        SensorType.HEART_RATE_RADAR: sig.heart_rate_radar_bpm,
        SensorType.RGB_CAMERA: sig.rgb_camera_conf,
        SensorType.WATER_LEVEL: sig.water_level_cm,
        SensorType.WATER_FLOW: sig.water_flow_ms,
        # NOTE: IMU_TILT / IMU_VIBRATION are intentionally NOT in this
        # mapping - they're kit/device-health signals (like battery_pct),
        # not physiological signature fields, so they don't route through
        # _SensorTrack/_sensor_range at all. Their value/confidence
        # generation is special-cased directly from node.kit_tilt_deg /
        # node.kit_vibration_g in generate_cycle() via
        # _step_kit_tilt()/_step_kit_vibration().
    }
    return mapping[sensor_type]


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
    }[sensor_type]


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

    # Kit-level IMU (Step 10): this victim's own accelerometer/gyroscope
    # state - NOT the site-wide seismic/tilt sensors on SensorSimulator.
    # Always-on (like thermal/PIR/acoustic), not scenario-gated like water.
    kit_tilt_deg: float = 0.0
    kit_vibration_g: float = 0.0
    kit_vibration_spike_active: bool = False    # mirrors SensorSimulator._aftershock_active, but per-kit
    kit_vibration_peak_g: float = 0.0
    kit_vibration_cycles_remaining: int = 0
    last_kit_tilt_shift: bool = False           # True only on the exact cycle this kit's tilt just shifted
    last_kit_vibration_spike: bool = False      # True only on the exact cycle this kit's vibration just spiked

    def __post_init__(self):
        sig = self.victim.signature_range
        for st in SensorType:
            # WATER_LEVEL is scenario-gated: it's meaningless (and misleading)
            # on a dry scenario like the Himalaya avalanche, so unless the
            # simulator was explicitly told this run has a water sensor,
            # skip creating a track for it entirely - no fake water readings.
            if st == SensorType.WATER_LEVEL and not self.enable_water_sensor:
                continue
            # WATER_FLOW is likewise scenario-gated: it's meaningless (and
            # misleading) unless the simulator was explicitly told this run
            # has a flow sensor - no fake current readings on dry scenarios.
            if st == SensorType.WATER_FLOW and not self.enable_water_flow_sensor:
                continue
            # IMU_TILT / IMU_VIBRATION never get a _SensorTrack: they're not
            # physiological signature fields (no signature_range entry to
            # look up), they're kit/device-health signals driven directly
            # by kit_tilt_deg/kit_vibration_g via _step_kit_tilt()/
            # _step_kit_vibration() instead.
            if st in (SensorType.IMU_TILT, SensorType.IMU_VIBRATION):
                continue
            lo, hi = _sensor_range(sig, st)
            self.tracks[st] = _SensorTrack(
                current_value=(lo + hi) / 2.0, range_min=lo, range_max=hi
            )
        self.location = GPSCoordinate(
            latitude=self.victim.location.latitude,
            longitude=self.victim.location.longitude,
            altitude_m=self.victim.location.altitude_m,
        )
        if self.enable_water_sensor and SensorType.WATER_LEVEL in self.tracks:
            # Water starts at the victim's actual initial water level, not
            # the midpoint of the signature range (which is a physical
            # sensor calibration band, not "where the water starts").
            self.tracks[SensorType.WATER_LEVEL].current_value = max(
                0.0, self.victim.initial_water_level_cm
            )
        if self.enable_water_flow_sensor and SensorType.WATER_FLOW in self.tracks:
            # Current velocity starts at the victim's actual initial flow
            # speed, not the midpoint of the signature range (which is a
            # physical sensor calibration band, not "where the current starts").
            self.tracks[SensorType.WATER_FLOW].current_value = max(
                0.0, self.victim.initial_water_flow_ms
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

        Creep rate and shift probability come from self.site_environment
        (kit_tilt_creep_rate_deg_per_cycle / kit_tilt_shift_probability),
        same pattern _step_tilt() uses env.tilt_creep_rate_deg_per_cycle /
        env.tilt_shift_probability.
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
        """
        Ambient air temperature - site-wide, one reading for the whole
        zone (not a per-victim track like thermal_imaging, which measures
        a specific victim's body-heat signature). Mean-reverts toward the
        scenario baseline plus a diurnal swing that peaks at "solar noon"
        (reusing the same day/night phase as the solar-charging model, so
        temperature and daylight stay in sync without a second clock).
        """
        env = self.site_environment
        diurnal = env.temp_diurnal_swing_c * self._solar_irradiance_factor()
        target = env.initial_ambient_temp_c + diurnal
        theta = 0.2
        noise = self.rng.gauss(0, env.ambient_temp_volatility_c)
        self._ambient_temp_c = self._ambient_temp_c + theta * (target - self._ambient_temp_c) + noise
        return self._ambient_temp_c

    def _step_humidity(self) -> float:
        """
        Relative humidity - site-wide, one shared reading. Mean-reverts
        toward a rain-driven target (heavier rain -> higher target
        humidity), the same coupling pattern _step_soil_moisture() uses,
        rather than the static scenario baseline alone.
        """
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

    def _solar_irradiance_factor(self) -> float:
        """
        Simple day/night cycle: 0.0 through the night, rising and falling
        smoothly to a peak of 1.0 at "solar noon". One full day/night
        cycle spans SOLAR_CYCLE_LENGTH_CYCLES simulated cycles - the first
        half of that window is daylight, the second half is night.
        Independent of victim state; models sunlight available to the
        panel this cycle, before cloud cover or the BMS get involved.
        """
        phase = (self.cycle_count % SOLAR_CYCLE_LENGTH_CYCLES) / SOLAR_CYCLE_LENGTH_CYCLES
        raw = math.sin(math.pi * phase * 2)
        return max(0.0, raw)

    def _apply_solar_charging(self, node: _VictimNode) -> None:
        """
        Solar charging + Battery Management System (BMS) model.

        Each cycle: available sunlight (irradiance) drives how much charge
        the panel could deliver; cloud cover attenuates that; the BMS then
        (a) caps how much of it is actually accepted into the cells this
        cycle (protects against fast-charge damage) and (b) cuts the
        charging circuit entirely once the pack is full (anti-overcharge).
        Resets per-cycle diagnostic fields first so a caller polling
        power_report() always sees this cycle's true state, not a stale one.
        """
        node.charging = False
        node.bms_capped = False
        node.last_solar_input_pct = 0.0

        irradiance = self._solar_irradiance_factor()
        if irradiance <= 0.0:
            return  # nighttime - panel produces nothing, nothing for the BMS to manage

        if node.battery_pct >= BMS_OVERCHARGE_CEILING_PCT:
            return  # BMS: pack full, charging circuit held open (anti-overcharge)

        cloud_factor = 1.0 - self.rng.random() * SOLAR_CLOUD_VARIATION
        raw_charge = irradiance * SOLAR_PEAK_CHARGE_PCT * cloud_factor

        capped_charge = min(raw_charge, BMS_MAX_CHARGE_RATE_PCT)
        bms_capped = capped_charge < raw_charge

        headroom = BMS_OVERCHARGE_CEILING_PCT - node.battery_pct
        applied_charge = min(capped_charge, headroom)
        if applied_charge < capped_charge:
            bms_capped = True  # BMS also capped it here, to avoid overshooting 100%

        node.battery_pct = min(BMS_OVERCHARGE_CEILING_PCT, node.battery_pct + applied_charge)
        node.charging = applied_charge > 0.0
        node.bms_capped = bms_capped
        node.last_solar_input_pct = round(applied_charge, 3)

    def _degraded_confidence(self, node: _VictimNode) -> float:
        """Sensor confidence falls off as battery drains, independent of victim state."""
        if not self.enable_degradation:
            return 1.0
        # linear falloff below 70% battery, floored so it never reports total certainty
        # once the unit has been in the field a while
        if node.battery_pct >= 70.0:
            return 1.0
        frac = node.battery_pct / 70.0
        return max(CONFIDENCE_FLOOR, frac)

    def _should_drop_reading(self, node: _VictimNode) -> bool:
        if not (self.enable_degradation and self.dropout_enabled):
            return False
        if node.battery_pct >= DROPOUT_BATTERY_THRESHOLD_PCT:
            return False
        # probability scales up linearly as battery -> 0
        severity = 1.0 - (node.battery_pct / DROPOUT_BATTERY_THRESHOLD_PCT)
        prob = severity * DROPOUT_PROB_AT_ZERO_BATTERY
        return self.rng.random() < prob

    def _noise_multiplier(self, node: _VictimNode) -> float:
        """Low battery -> noisier raw signal (jitter), on top of confidence loss."""
        if not self.enable_degradation:
            return 1.0
        if node.battery_pct >= 50.0:
            return 1.0
        return 1.0 + (50.0 - node.battery_pct) / 50.0 * 1.5  # up to 2.5x noisier near 0%

    def _jitter_location(self, node: _VictimNode) -> GPSCoordinate:
        node.location.latitude += self.rng.gauss(0, GPS_JITTER_DEG)
        node.location.longitude += self.rng.gauss(0, GPS_JITTER_DEG)
        return node.location

    def _step_water_level(self, node: _VictimNode) -> float:
        """
        Rising flood water is NOT a mean-reverting process like the other
        sensor tracks - real flood water climbs (or holds steady) over the
        course of a rescue window, it doesn't wander back down to a midpoint.
        So water level gets its own monotonic (non-decreasing) random-walk
        step instead of _SensorTrack.step()'s OU-process behaviour.
        """
        rate = node.victim.water_rising_rate_cm_per_cycle
        rate += self._rain_mm_hr * self.site_environment.rain_to_water_rise_amplifier
        jitter = self.rng.gauss(0, max(rate * 0.15, 0.3))
        track = node.tracks[SensorType.WATER_LEVEL]
        track.current_value = max(0.0, track.current_value + rate + jitter)
        return track.current_value

    def _step_water_flow(self, node: _VictimNode) -> float:
        """
        Current velocity fluctuates around a base speed that scales loosely
        with how fast the water level is rising (a flash flood with a steep
        rise rate typically has faster current too) - NOT a monotonic climb
        like water level itself. Flow naturally mean-reverts (eddies,
        debris, channel narrowing), so it gets its own lightweight
        mean-reverting step rather than the water-level monotonic walk.
        """
        track = node.tracks[SensorType.WATER_FLOW]
        rising_rate = node.victim.water_rising_rate_cm_per_cycle
        # faster-rising water nudges the mean-reversion target upward a bit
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
        self._step_rainfall()   # site-wide, once per cycle, before the per-victim loop
        self._step_soil_moisture()   # site-wide, once per cycle, driven by current rain
        self._vibration_mm_s, vibration_spike_this_cycle = self._step_seismic()   # site-wide, event-based (not rain/soil-driven)
        # Must be set BEFORE _step_tilt() runs, so the soil/vibration
        # coupling inside it reads *this* cycle's spike, not last cycle's.
        self._last_vibration_spike = vibration_spike_this_cycle
        self._tilt_deg, tilt_shift_this_cycle = self._step_tilt()   # site-wide, chain-coupled to soil + vibration
        self._last_tilt_shift = tilt_shift_this_cycle
        self._step_temperature()   # site-wide, diurnal-cycle-driven
        self._step_humidity()      # site-wide, rain-coupled
        readings: list[SensorReading] = []

        for victim_id, node in self.nodes.items():
            if self.enable_degradation:
                self._drain_battery(node)
            if self.enable_solar_charging:
                self._apply_solar_charging(node)

            if self._should_drop_reading(node):
                # entire node goes silent this cycle (e.g. buried under fresh snow,
                # transmitter iced over) - no readings emitted at all
                node.last_kit_tilt_shift = False
                node.last_kit_vibration_spike = False
                continue

            confidence = self._degraded_confidence(node)
            noise_mult = self._noise_multiplier(node)
            location = self._jitter_location(node)
            is_noisy = noise_mult > 1.0 or confidence < 0.9

            # Kit-level IMU (Step 10): must run before _step_kit_tilt() so
            # the vibration-coupling inside it reads *this* cycle's spike,
            # not last cycle's - same ordering _step_seismic()/_step_tilt()
            # use site-wide, just scoped to this one node.
            kit_vibration_g, kit_vibration_spike = self._step_kit_vibration(node)
            node.last_kit_vibration_spike = kit_vibration_spike
            kit_tilt_deg, kit_tilt_shift = self._step_kit_tilt(node)
            node.last_kit_tilt_shift = kit_tilt_shift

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
                )
                readings.append(reading)

            # IMU sensors aren't in node.tracks (see __post_init__), so they're
            # emitted separately here - but reuse the same confidence/noisy
            # flags computed above rather than duplicating the degradation logic.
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
                )
                readings.append(reading)

        return readings

    def battery_report(self) -> dict:
        """Convenience accessor for current battery levels, e.g. for a dashboard widget."""
        return {vid: round(node.battery_pct, 1) for vid, node in self.nodes.items()}

    def power_report(self) -> dict:
        """
        Convenience accessor for the solar + BMS power state per victim
        sensor node - battery_pct plus whether the panel is actively
        charging this cycle, how much charge was actually applied
        (post-BMS-cap), whether the BMS limited/capped that charge, and
        which power source is in play. All charging fields report as
        false/0.0 and power_source as "battery" when solar charging is
        disabled for this run (battery-only kit).
        """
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
        """Whether the simulated site is currently in its solar-charging daylight window."""
        return self.enable_solar_charging and self._solar_irradiance_factor() > 0.0

    def water_report(self) -> dict:
        """Convenience accessor for current water levels (cm), e.g. for a dashboard widget.
        Returns an empty dict when the water sensor is disabled for this run."""
        if not self.enable_water_sensor:
            return {}
        return {
            vid: round(node.tracks[SensorType.WATER_LEVEL].current_value, 1)
            for vid, node in self.nodes.items()
            if SensorType.WATER_LEVEL in node.tracks
        }

    def rain_report(self) -> dict:
        """Current site-wide rainfall intensity (mm/hr) - one shared gauge, same value for all victims."""
        return {"rainfall_mm_hr": round(self._rain_mm_hr, 2)}

    def soil_report(self) -> dict:
        """Current site-wide soil-saturation level (%) - shared probe network reading."""
        return {"soil_moisture_pct": round(self._soil_moisture_pct, 1)}

    def seismic_report(self) -> dict:
        """Current site-wide ground vibration (mm/s PGV) + whether an aftershock is actively decaying."""
        return {
            "vibration_mm_s": round(self._vibration_mm_s, 2),
            "aftershock_active": self._aftershock_active,
        }

    def tilt_report(self) -> dict:
        """Current site-wide ground/structure tilt (degrees) from the shared
        inclinometer, plus whether this cycle is a fresh shift event. Unlike
        seismic_report()'s vibration reading, tilt_deg does not decay - once
        shifted, it stays shifted."""
        return {
            "tilt_deg": round(self._tilt_deg, 2),
            "shift_detected": bool(getattr(self, "_last_tilt_shift", False)),
        }

    def imu_report(self) -> dict:
        """Convenience accessor for each victim's own kit-level IMU state
        (tilt + vibration), e.g. for a dashboard widget. Unlike
        tilt_report()/seismic_report() (the shared site-wide inclinometer/
        vibration sensors), this is one reading per victim's own kit -
        "this specific unit got knocked over / is shaking" - not "the
        whole slope is moving." kit_disturbed is True only on the exact
        cycle this kit's own tilt shift or vibration spike just fired
        (mirrors the _last_tilt_shift tracking already used site-wide)."""
        return {
            vid: {
                "kit_tilt_deg": round(node.kit_tilt_deg, 2),
                "kit_vibration_g": round(node.kit_vibration_g, 3),
                "kit_disturbed": bool(node.last_kit_tilt_shift or node.last_kit_vibration_spike),
            }
            for vid, node in self.nodes.items()
        }

    def temperature_report(self) -> dict:
        """Current site-wide ambient air temperature (deg C) - one shared thermometer for the whole zone."""
        return {"ambient_temp_c": round(self._ambient_temp_c, 1)}

    def humidity_report(self) -> dict:
        """Current site-wide relative humidity (%) - one shared hygrometer for the whole zone."""
        return {"humidity_pct": round(self._humidity_pct, 1)}

    def water_flow_report(self) -> dict:
        """Convenience accessor for current water-flow velocity (m/s). Empty dict when disabled."""
        if not self.enable_water_flow_sensor:
            return {}
        return {
            vid: round(node.tracks[SensorType.WATER_FLOW].current_value, 2)
            for vid, node in self.nodes.items()
            if SensorType.WATER_FLOW in node.tracks
        }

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
