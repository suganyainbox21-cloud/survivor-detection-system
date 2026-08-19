"""
scenario_intelligence.py
------------------------
End-to-end intelligence engine for disaster scenario assessment, multi-sensor
fusion, health monitoring, trend/anomaly analysis, multi-hazard cascading
inference, and alert lifecycle management.

Pipeline:
Sensor Readings -> Health Check -> Trend/Anomaly Tracking -> Semantic Evidence
  -> Scenario Inference Engine (19 Master Scenarios) -> Multi-Hazard Cascades
  -> Alert Lifecycle & Ledger Sync -> Commander & Rescue Intelligence
"""

from __future__ import annotations

import math
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any, Tuple

from models import (
    SensorType,
    SensorReading,
    SensorHealth,
    SensorHealthStatus,
    SensorTrend,
    SensorEvidence,
    ScenarioInferenceResult,
    DisasterAssessment,
    RiskLevel,
    VictimStatus,
    GasType,
    GasConcentrationLevel,
    SmokeLevel,
    GasSmokeReading,
    PressureTrend,
    PressureDropSeverity,
    PressureAnomalyLevel,
    PressureConfig,
    PRESSURE_CONFIG,
    BarometricPressureReading,
)
from scenarios_master import DISASTER_SCENARIOS, get_scenario_by_id
import db


# --------------------------------------------------------------------------- #
# Helper timestamp
# --------------------------------------------------------------------------- #
def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------- #
# Barometric Pressure Dedicated Analyzer
# --------------------------------------------------------------------------- #
class BarometricPressureAnalyzer:
    """
    Dedicated analyzer for Barometric Pressure environmental monitoring.
    Performs:
    - Strict input validation (rejects NaN, Inf, negative, impossible values)
    - Rate of change & time-series trend analysis (STABLE, RISING, FALLING, RAPIDLY_FALLING, RAPIDLY_RISING)
    - Pressure drop severity classification (NORMAL, SIGNIFICANT_DROP, RAPID_DROP, CRITICAL_DROP)
    - Statistical & physical anomaly detection (NORMAL, ABNORMAL, CRITICAL)
    - Sensor health & offline handling (OFFLINE -> UNAVAILABLE, confidence penalty)
    """
    def __init__(self, window_size: int = PRESSURE_CONFIG.history_window_size):
        self._history: deque[float] = deque(maxlen=window_size)
        self._window_size = window_size

    def validate_reading(self, reading: Any) -> bool:
        if reading is None:
            return False
        if hasattr(reading, "validate"):
            return reading.validate()
        if isinstance(reading, dict):
            p = reading.get("pressure_hpa") or reading.get("barometric_pressure_hpa")
            if p is None:
                return False
            try:
                p_f = float(p)
                if math.isnan(p_f) or math.isinf(p_f):
                    return False
                if p_f < PRESSURE_CONFIG.min_pressure_hpa or p_f > PRESSURE_CONFIG.max_pressure_hpa:
                    return False
                return True
            except (ValueError, TypeError):
                return False
        return False

    def analyze(
        self,
        pressure_hpa: float,
        status: SensorHealthStatus = SensorHealthStatus.ONLINE,
        elapsed_cycles: float = 1.0,
    ) -> Dict[str, Any]:
        if status in (SensorHealthStatus.OFFLINE, SensorHealthStatus.ERROR):
            return {
                "available": False,
                "status": status.value if hasattr(status, "value") else str(status),
                "pressure_hpa": "UNAVAILABLE",
                "unit": "hPa",
                "warning": "Barometric pressure detection unavailable",
                "trend": "UNAVAILABLE",
                "rate_of_change": 0.0,
                "drop_severity": "UNKNOWN",
                "anomaly_state": "UNKNOWN",
                "confidence_penalty": 0.25,
            }

        prev_pressure = self._history[-1] if self._history else pressure_hpa
        self._history.append(pressure_hpa)

        diff = pressure_hpa - prev_pressure
        rate = diff / max(elapsed_cycles, 0.1)

        # Multi-sample trend analysis
        if rate <= -PRESSURE_CONFIG.rapid_falling_threshold_hpa_per_cycle:
            trend = PressureTrend.RAPIDLY_FALLING
        elif rate <= -PRESSURE_CONFIG.falling_threshold_hpa_per_cycle:
            trend = PressureTrend.FALLING
        elif rate >= PRESSURE_CONFIG.rapid_rising_threshold_hpa_per_cycle:
            trend = PressureTrend.RAPIDLY_RISING
        elif rate >= PRESSURE_CONFIG.rising_threshold_hpa_per_cycle:
            trend = PressureTrend.RISING
        else:
            trend = PressureTrend.STABLE

        # If we have multiple historical readings, verify multi-step trajectory
        if len(self._history) >= 3:
            samples = list(self._history)
            overall_diff = samples[-1] - samples[0]
            if overall_diff <= -PRESSURE_CONFIG.rapid_falling_threshold_hpa_per_cycle * 2:
                trend = PressureTrend.RAPIDLY_FALLING
            elif overall_diff <= -PRESSURE_CONFIG.falling_threshold_hpa_per_cycle:
                if trend == PressureTrend.STABLE:
                    trend = PressureTrend.FALLING
            elif overall_diff >= PRESSURE_CONFIG.rapid_rising_threshold_hpa_per_cycle * 2:
                trend = PressureTrend.RAPIDLY_RISING
            elif overall_diff >= PRESSURE_CONFIG.rising_threshold_hpa_per_cycle:
                if trend == PressureTrend.STABLE:
                    trend = PressureTrend.RISING

        # Drop severity & anomaly detection
        cum_drop = (self._history[0] - pressure_hpa) if len(self._history) > 1 else abs(rate)
        if pressure_hpa <= PRESSURE_CONFIG.critical_plunge_threshold_hpa or rate <= -6.0 or cum_drop >= PRESSURE_CONFIG.critical_drop_threshold_hpa:
            drop_sev = PressureDropSeverity.CRITICAL_DROP
            anomaly_state = PressureAnomalyLevel.CRITICAL
        elif pressure_hpa <= PRESSURE_CONFIG.severe_cyclone_threshold_hpa or rate <= -PRESSURE_CONFIG.rapid_falling_threshold_hpa_per_cycle or cum_drop >= PRESSURE_CONFIG.anomaly_absolute_drop_hpa:
            drop_sev = PressureDropSeverity.RAPID_DROP
            anomaly_state = PressureAnomalyLevel.ABNORMAL
        elif rate <= -PRESSURE_CONFIG.falling_threshold_hpa_per_cycle or cum_drop >= 4.0:
            drop_sev = PressureDropSeverity.SIGNIFICANT_DROP
            anomaly_state = PressureAnomalyLevel.NORMAL
        else:
            drop_sev = PressureDropSeverity.NORMAL
            anomaly_state = PressureAnomalyLevel.NORMAL

        return {
            "available": True,
            "status": status.value if hasattr(status, "value") else str(status),
            "pressure_hpa": round(pressure_hpa, 2),
            "unit": "hPa",
            "previous_pressure_hpa": round(prev_pressure, 2),
            "pressure_difference": round(diff, 3),
            "rate_of_change": round(rate, 3),
            "rate_unit": f"hPa/{PRESSURE_CONFIG.rate_calculation_unit}",
            "trend": trend.value,
            "drop_severity": drop_sev.value,
            "anomaly_state": anomaly_state.value,
            "history_samples": len(self._history),
            "confidence_penalty": 0.0,
        }

    def reset(self):
        self._history.clear()


# --------------------------------------------------------------------------- #
# Gas & Smoke Dedicated Analyzer
# --------------------------------------------------------------------------- #
class GasSmokeAnalyzer:
    """
    Dedicated analyzer for gas and smoke hazards.
    Performs:
    - Input validation (rejects NaN, Inf, negative, impossible values)
    - Normalized concentration level grading (NORMAL, ELEVATED, HIGH, CRITICAL)
    - Smoke level grading (NO_SMOKE, LOW, MODERATE, HIGH, CRITICAL)
    - Rate of change & trend analysis
    - Anomaly detection (NORMAL, ABNORMAL, CRITICAL)
    - Sensor health verification (OFFLINE != safe; flags detection unavailable)
    """
    def __init__(self):
        self._gas_history: deque[float] = deque(maxlen=60)
        self._smoke_history: deque[float] = deque(maxlen=60)

    def validate_reading(self, reading: Any) -> bool:
        if reading is None:
            return False
        if hasattr(reading, "validate"):
            return reading.validate()
        if isinstance(reading, dict):
            gc = reading.get("gas_concentration")
            sm = reading.get("smoke_density_pct")
            if gc is None or sm is None:
                return False
            try:
                gc_f = float(gc)
                sm_f = float(sm)
                if math.isnan(gc_f) or math.isinf(gc_f) or math.isnan(sm_f) or math.isinf(sm_f):
                    return False
                if gc_f < 0.0 or sm_f < 0.0 or sm_f > 100.0:
                    return False
                return True
            except (ValueError, TypeError):
                return False
        return False

    def classify_gas(self, concentration: float) -> GasConcentrationLevel:
        if concentration >= 81.0:
            return GasConcentrationLevel.CRITICAL
        elif concentration >= 61.0:
            return GasConcentrationLevel.HIGH
        elif concentration >= 31.0:
            return GasConcentrationLevel.ELEVATED
        return GasConcentrationLevel.NORMAL

    def classify_smoke(self, density_pct: float) -> SmokeLevel:
        if density_pct >= 76.0:
            return SmokeLevel.CRITICAL
        elif density_pct >= 51.0:
            return SmokeLevel.HIGH
        elif density_pct >= 26.0:
            return SmokeLevel.MODERATE
        elif density_pct >= 1.0:
            return SmokeLevel.LOW
        return SmokeLevel.NO_SMOKE

    def analyze(
        self,
        gas_ppm: float,
        smoke_pct: float,
        status: SensorHealthStatus = SensorHealthStatus.ONLINE,
    ) -> Dict[str, Any]:
        if status in (SensorHealthStatus.OFFLINE, SensorHealthStatus.ERROR):
            return {
                "available": False,
                "status": status.value if hasattr(status, "value") else str(status),
                "warning": "Gas detection unavailable",
                "gas_level": "UNKNOWN",
                "smoke_level": "UNKNOWN",
                "gas_trend": "UNAVAILABLE",
                "smoke_trend": "UNAVAILABLE",
                "anomaly_state": "UNKNOWN",
                "confidence_penalty": 0.35,
            }

        prev_gas = self._gas_history[-1] if self._gas_history else gas_ppm
        prev_smoke = self._smoke_history[-1] if self._smoke_history else smoke_pct
        self._gas_history.append(gas_ppm)
        self._smoke_history.append(smoke_pct)

        rate_gas = gas_ppm - prev_gas
        rate_smoke = smoke_pct - prev_smoke

        # Trends
        if rate_gas >= 10.0:
            gas_trend = "RAPIDLY RISING"
        elif rate_gas >= 2.0:
            gas_trend = "RISING"
        elif rate_gas <= -2.0:
            gas_trend = "FALLING"
        else:
            gas_trend = "STABLE"

        if rate_smoke >= 10.0:
            smoke_trend = "RAPIDLY RISING"
        elif rate_smoke >= 2.0:
            smoke_trend = "RISING"
        elif rate_smoke <= -2.0:
            smoke_trend = "FALLING"
        else:
            smoke_trend = "STABLE"

        gas_level = self.classify_gas(gas_ppm)
        smoke_level = self.classify_smoke(smoke_pct)

        # Anomaly determination
        if gas_level == GasConcentrationLevel.CRITICAL or smoke_level == SmokeLevel.CRITICAL or rate_gas >= 20.0 or rate_smoke >= 20.0:
            anomaly_state = "CRITICAL"
        elif gas_level in (GasConcentrationLevel.HIGH, GasConcentrationLevel.ELEVATED) or smoke_level in (SmokeLevel.HIGH, SmokeLevel.MODERATE) or rate_gas >= 8.0 or rate_smoke >= 8.0:
            anomaly_state = "ABNORMAL"
        else:
            anomaly_state = "NORMAL"

        return {
            "available": True,
            "status": status.value if hasattr(status, "value") else str(status),
            "gas_concentration": round(gas_ppm, 2),
            "gas_level": gas_level.value,
            "smoke_density_pct": round(smoke_pct, 2),
            "smoke_level": smoke_level.value,
            "rate_of_change_gas": round(rate_gas, 3),
            "rate_of_change_smoke": round(rate_smoke, 3),
            "gas_trend": gas_trend,
            "smoke_trend": smoke_trend,
            "anomaly_state": anomaly_state,
            "confidence_penalty": 0.0,
        }


# --------------------------------------------------------------------------- #
# 1. Sensor Trend & Anomaly Tracker
# --------------------------------------------------------------------------- #
class SensorTrendTracker:
    """
    Maintains rolling time-series histories per sensor channel and evaluates:
    - Rate of change (per cycle)
    - Trend direction (RISING, FALLING, STABLE)
    - Sudden spike detection (Z-score / variance threshold)
    - Sustained abnormal condition tracking
    - Anomaly score (0.0 to 1.0)
    """

    def __init__(self, window_size: int = 60):
        self.window_size = window_size
        # key: (sensor_type, victim_id or 'SITE') -> deque of float values
        self._history: Dict[Tuple[str, str], deque[float]] = defaultdict(
            lambda: deque(maxlen=self.window_size)
        )
        self._consecutive_abnormal: Dict[Tuple[str, str], int] = defaultdict(int)

    def push_reading(self, reading: SensorReading) -> SensorTrend:
        st_val = reading.sensor_type.value if hasattr(reading.sensor_type, "value") else str(reading.sensor_type)
        vid = reading.victim_id or "SITE"
        key = (st_val, vid)
        val = float(reading.value)

        history = self._history[key]
        prev_val = history[-1] if history else val
        history.append(val)

        # Rate of change
        rate_of_change = val - prev_val

        # Trend direction
        threshold = 0.05 * max(abs(val), 1.0)
        if rate_of_change > threshold:
            trend_dir = "RISING"
        elif rate_of_change < -threshold:
            trend_dir = "FALLING"
        else:
            trend_dir = "STABLE"

        # Statistical spike & anomaly detection
        is_spike = False
        anomaly_score = 0.0
        if len(history) >= 2:
            prev_samples = list(history)[:-1]
            if prev_samples:
                mean = sum(prev_samples) / len(prev_samples)
                variance = sum((x - mean) ** 2 for x in prev_samples) / len(prev_samples)
                std_dev = math.sqrt(variance)
                z_score = abs(val - mean) / max(std_dev, 1e-4)
                anomaly_score = round(min(1.0, z_score / 3.0), 3)
                if z_score > 2.0 or abs(rate_of_change) > max(abs(mean) * 0.4, 5.0):
                    is_spike = True

        # Physical abnormal threshold evaluation
        is_abnormal = self._is_physically_abnormal(reading.sensor_type, val)
        if is_abnormal:
            self._consecutive_abnormal[key] += 1
        else:
            self._consecutive_abnormal[key] = max(0, self._consecutive_abnormal[key] - 1)

        is_sustained = self._consecutive_abnormal[key] >= 3

        return SensorTrend(
            sensor_type=reading.sensor_type,
            current_value=round(val, 3),
            rate_of_change_per_cycle=round(rate_of_change, 3),
            trend_direction=trend_dir,
            is_spike=is_spike,
            is_sustained_abnormal=is_sustained,
            anomaly_score=anomaly_score,
            history_samples=len(history),
        )

    update = push_reading

    def _is_physically_abnormal(self, st: SensorType, val: float) -> bool:
        if st == SensorType.THERMAL_IMAGING:
            return val > 38.0 or val < 20.0
        elif st == SensorType.WATER_LEVEL:
            return val > 30.0
        elif st == SensorType.WATER_FLOW:
            return val > 1.2
        elif st == SensorType.GAS_CONCENTRATION:
            return val > 50.0
        elif st == SensorType.SMOKE_DENSITY:
            return val > 20.0
        elif st == SensorType.BAROMETRIC_PRESSURE:
            return val < 995.0 or val > 1030.0
        elif st == SensorType.RAINFALL_INTENSITY:
            return val > 25.0
        elif st == SensorType.SOIL_MOISTURE:
            return val > 65.0
        elif st == SensorType.IMU_VIBRATION:
            return val > 0.15
        elif st == SensorType.IMU_TILT:
            return val > 5.0
        elif st == SensorType.CO2:
            return val > 1500.0
        return False

    def reset(self):
        self._history.clear()
        self._consecutive_abnormal.clear()


# --------------------------------------------------------------------------- #
# 2. Sensor Health Monitor
# --------------------------------------------------------------------------- #
class SensorHealthMonitor:
    """
    Evaluates operating health, fault detection, and signal degradation across
    all hardware and environmental channels.
    """

    def evaluate_node_health(
        self,
        node_id: str,
        battery_pct: float,
        readings: List[SensorReading],
    ) -> List[SensorHealth]:
        health_records: List[SensorHealth] = []
        for r in readings:
            status = r.status if hasattr(r, "status") and r.status != SensorHealthStatus.ONLINE else SensorHealthStatus.ONLINE
            error_msg = None
            quality = getattr(r, "quality", r.confidence)

            # Check if reading itself is offline/degraded
            if status in (SensorHealthStatus.OFFLINE, SensorHealthStatus.ERROR):
                error_msg = "Channel reporting offline/error"
            elif status == SensorHealthStatus.DEGRADED:
                error_msg = "Channel reporting degraded status"

            # Battery health check
            if battery_pct <= 0.0:
                status = SensorHealthStatus.OFFLINE
                error_msg = "Battery depleted (0.0%)"
                quality = 0.0
            elif battery_pct < 20.0:
                status = SensorHealthStatus.DEGRADED
                error_msg = f"Low battery ({round(battery_pct, 1)}%)"
                quality = min(quality, 0.6)

            # Noise / confidence degradation check
            if r.noisy or quality < 0.65 or r.confidence < 0.65:
                if status == SensorHealthStatus.ONLINE:
                    status = SensorHealthStatus.DEGRADED
                    error_msg = "Signal degraded / high jitter"

            # Check extreme clipping / corruption
            if self._is_corrupt_reading(r):
                status = SensorHealthStatus.ERROR
                error_msg = "Hardware ADC range clipping or parity fault"
                quality = 0.1

            health_records.append(
                SensorHealth(
                    sensor_id=f"{node_id}-{r.sensor_type.value}",
                    sensor_type=r.sensor_type,
                    status=status,
                    battery_pct=round(battery_pct, 1),
                    signal_quality=round(quality, 2),
                    error_message=error_msg,
                    last_heartbeat=_utc_now_iso(),
                )
            )
        return health_records

    def _is_corrupt_reading(self, r: SensorReading) -> bool:
        v = r.value
        st = r.sensor_type
        if st == SensorType.THERMAL_IMAGING and (v < -50.0 or v > 800.0):
            return True
        if st == SensorType.CO2 and (v < 0.0 or v > 100000.0):
            return True
        if st == SensorType.HEART_RATE_RADAR and (v < 0.0 or v > 300.0):
            return True
        if st == SensorType.WATER_LEVEL and (v < 0.0 or v > 5000.0):
            return True
        return False

    def evaluate_channels(
        self,
        readings: List[SensorReading],
        battery_map: Optional[Dict[str, float]] = None,
    ) -> List[SensorHealth]:
        if battery_map is None:
            battery_map = {}
        records: List[SensorHealth] = []
        for r in readings:
            vid = r.victim_id or "SITE"
            batt = battery_map.get(vid, 100.0)
            res = self.evaluate_node_health(vid, batt, [r])
            records.extend(res)
        return records

    def get_summary(self, records: List[SensorHealth]) -> Dict[str, Any]:
        online = sum(1 for r in records if r.status == SensorHealthStatus.ONLINE)
        degraded = sum(1 for r in records if r.status == SensorHealthStatus.DEGRADED)
        offline = sum(1 for r in records if r.status in (SensorHealthStatus.OFFLINE, SensorHealthStatus.ERROR))
        overall = "CRITICAL_FAULTS" if offline > 0 else ("DEGRADED" if degraded > 0 else "OPTIMAL")
        return {
            "online": online,
            "degraded": degraded,
            "offline": offline,
            "total": len(records),
            "overall_status": overall,
        }


# --------------------------------------------------------------------------- #
# 3. Semantic Sensor Evidence Extractor
# --------------------------------------------------------------------------- #
class SensorEvidenceExtractor:
    """
    Transforms multi-sensor streams, time-series trends, and environmental gauges
    into prioritized, semantic evidence tokens for scenario and risk inference.
    Handles sensor conflicts by weighting high-confidence, uncorrupted channels.
    """

    def extract_evidence(
        self,
        readings: List[SensorReading],
        trends: Optional[Any] = None,
        env_report: Optional[Dict[str, Any]] = None,
    ) -> List[SensorEvidence]:
        if env_report is None and isinstance(trends, dict):
            env_report = trends
            trends = []
        elif trends is None:
            trends = []
        elif isinstance(trends, dict):
            env_report = trends
            trends = []
        if env_report is None:
            env_report = {}
        evidence_list: List[SensorEvidence] = []
        trend_map: Dict[SensorType, SensorTrend] = {t.sensor_type: t for t in trends if hasattr(t, "sensor_type")}

        # 1. Thermal & Temperature Evidence
        thermal_readings = [r for r in readings if r.sensor_type == SensorType.THERMAL_IMAGING]
        if thermal_readings:
            max_thermal = max(r.value for r in thermal_readings)
            min_thermal = min(r.value for r in thermal_readings)
            avg_conf = sum(r.confidence for r in thermal_readings) / len(thermal_readings)

            if max_thermal >= 45.0:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.THERMAL_IMAGING,
                    observed_value=max_thermal,
                    threshold_triggered=">= 45.0 C",
                    evidence_label="EXTREME_THERMAL_SIGNATURE",
                    confidence=round(avg_conf, 2),
                    description="Thermal imaging detected intense elevated temperature consistent with active fire.",
                ))
            elif min_thermal < 15.0:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.THERMAL_IMAGING,
                    observed_value=min_thermal,
                    threshold_triggered="< 15.0 C",
                    evidence_label="HYPOTHERMIC_THERMAL_SIGNATURE",
                    confidence=round(avg_conf, 2),
                    description="Thermal signature indicates severe sub-normal body temperatures or snow burial.",
                ))

        # 2. Water Level & Surge Evidence
        water_readings = [r for r in readings if r.sensor_type == SensorType.WATER_LEVEL]
        flow_readings = [r for r in readings if r.sensor_type == SensorType.WATER_FLOW]
        if water_readings:
            max_water = max(r.value for r in water_readings)
            water_trend = trend_map.get(SensorType.WATER_LEVEL)
            if max_water >= 50.0:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.WATER_LEVEL,
                    observed_value=max_water,
                    threshold_triggered=">= 50.0 cm",
                    evidence_label="CRITICAL_FLOOD_SUBMERSION",
                    confidence=0.96,
                    description=f"Water level reached {max_water} cm at victim location.",
                ))
            if water_trend and water_trend.rate_of_change_per_cycle >= 1.5:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.WATER_LEVEL,
                    observed_value=water_trend.rate_of_change_per_cycle,
                    threshold_triggered=">= 1.5 cm/cycle rise",
                    evidence_label="RAPID_SURGE_WATER_RISE",
                    confidence=0.94,
                    description="Water level is surging rapidly, indicating flash flood or dam breach.",
                ))

        if flow_readings:
            max_flow = max(r.value for r in flow_readings)
            if max_flow >= 1.2:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.WATER_FLOW,
                    observed_value=max_flow,
                    threshold_triggered=">= 1.2 m/s",
                    evidence_label="HIGH_VELOCITY_FLOOD_CURRENT",
                    confidence=0.92,
                    description=f"Water flow velocity measured at {max_flow} m/s, hazardous current.",
                ))

        # 3. Gas & Smoke Evidence
        gas_ppm = float(env_report.get("gas_concentration_ppm", 0.0))
        smoke_pct = float(env_report.get("smoke_density_pct", 0.0))
        gas_trend = trend_map.get(SensorType.GAS_CONCENTRATION)
        smoke_trend = trend_map.get(SensorType.SMOKE_DENSITY)

        if gas_ppm >= 40.0:
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.GAS_CONCENTRATION,
                observed_value=gas_ppm,
                threshold_triggered=">= 40.0 ppm",
                evidence_label="TOXIC_COMBUSTIBLE_GAS_ALERT",
                confidence=0.95,
                description=f"Atmospheric gas concentration elevated at {gas_ppm} ppm.",
            ))
        if gas_ppm >= 80.0:
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.GAS_CONCENTRATION,
                observed_value=gas_ppm,
                threshold_triggered=">= 80.0 ppm",
                evidence_label="CRITICAL_GAS_CONCENTRATION",
                confidence=0.99,
                description=f"Atmospheric gas concentration reached CRITICAL level ({gas_ppm} ppm).",
            ))

        if gas_trend and gas_trend.rate_of_change_per_cycle >= 8.0:
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.GAS_CONCENTRATION,
                observed_value=gas_trend.rate_of_change_per_cycle,
                threshold_triggered=">= 8.0 ppm/cycle rise",
                evidence_label="RAPID_GAS_CONCENTRATION_SURGE",
                confidence=0.96,
                description=f"Gas concentration is surging rapidly (+{gas_trend.rate_of_change_per_cycle} ppm/cycle).",
            ))

        if smoke_pct >= 20.0:
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.SMOKE_DENSITY,
                observed_value=smoke_pct,
                threshold_triggered=">= 20.0 %",
                evidence_label="DENSE_SMOKE_OBSCURATION",
                confidence=0.95,
                description=f"Optical smoke density at {smoke_pct}%.",
            ))
        if smoke_pct >= 60.0:
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.SMOKE_DENSITY,
                observed_value=smoke_pct,
                threshold_triggered=">= 60.0 %",
                evidence_label="CRITICAL_SMOKE_OBSCURATION",
                confidence=0.99,
                description=f"Smoke particulate density reached critical obscuration ({smoke_pct}%).",
            ))

        if smoke_trend and smoke_trend.rate_of_change_per_cycle >= 8.0:
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.SMOKE_DENSITY,
                observed_value=smoke_trend.rate_of_change_per_cycle,
                threshold_triggered=">= 8.0 %/cycle rise",
                evidence_label="RAPID_SMOKE_DENSITY_SURGE",
                confidence=0.96,
                description=f"Smoke density is surging rapidly (+{smoke_trend.rate_of_change_per_cycle} %/cycle).",
            ))

        # 4. Barometric Pressure Drop & Weather Front Evidence
        baro_hpa = float(env_report.get("barometric_pressure_hpa", 1013.25))
        baro_trend = trend_map.get(SensorType.BAROMETRIC_PRESSURE)
        baro_status = env_report.get("barometric_status", "ONLINE")

        if baro_status in ("OFFLINE", "ERROR"):
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.BAROMETRIC_PRESSURE,
                observed_value=0.0,
                threshold_triggered="OFFLINE / SENSOR ERROR",
                evidence_label="BAROMETRIC_SENSOR_OFFLINE",
                confidence=0.50,
                description="Barometric pressure probe is OFFLINE; environmental confidence penalty applied.",
            ))
        else:
            if baro_hpa <= PRESSURE_CONFIG.critical_plunge_threshold_hpa:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.BAROMETRIC_PRESSURE,
                    observed_value=baro_hpa,
                    threshold_triggered=f"<= {PRESSURE_CONFIG.critical_plunge_threshold_hpa} hPa",
                    evidence_label="CRITICAL_BAROMETRIC_PRESSURE_PLUNGE",
                    confidence=0.99,
                    description=f"Atmospheric pressure plunged critically to {baro_hpa} hPa (severe cyclonic / storm surge threshold).",
                ))
            if baro_hpa <= PRESSURE_CONFIG.severe_cyclone_threshold_hpa:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.BAROMETRIC_PRESSURE,
                    observed_value=baro_hpa,
                    threshold_triggered=f"<= {PRESSURE_CONFIG.severe_cyclone_threshold_hpa} hPa",
                    evidence_label="SEVERE_BAROMETRIC_PRESSURE_DROP",
                    confidence=0.98,
                    description=f"Atmospheric pressure plunged to {baro_hpa} hPa.",
                ))
            elif baro_hpa <= 1004.0:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.BAROMETRIC_PRESSURE,
                    observed_value=baro_hpa,
                    threshold_triggered="<= 1004.0 hPa",
                    evidence_label="BAROMETRIC_PRESSURE_FALLING",
                    confidence=0.92,
                    description=f"Barometric pressure is falling ({baro_hpa} hPa), indicating approaching weather front.",
                ))
            else:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.BAROMETRIC_PRESSURE,
                    observed_value=baro_hpa,
                    threshold_triggered="1008 - 1018 hPa",
                    evidence_label="BAROMETRIC_PRESSURE_NORMAL",
                    confidence=0.95,
                    description=f"Atmospheric pressure is nominal ({baro_hpa} hPa).",
                ))

            if baro_trend and baro_trend.rate_of_change_per_cycle <= -PRESSURE_CONFIG.rapid_falling_threshold_hpa_per_cycle:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.BAROMETRIC_PRESSURE,
                    observed_value=baro_trend.rate_of_change_per_cycle,
                    threshold_triggered=f"<= -{PRESSURE_CONFIG.rapid_falling_threshold_hpa_per_cycle} hPa/cycle drop",
                    evidence_label="RAPID_PRESSURE_DROP_DETECTED",
                    confidence=0.96,
                    description=f"Atmospheric pressure is falling rapidly ({baro_trend.rate_of_change_per_cycle} hPa/cycle).",
                ))

            # Correlated weather deterioration (falling pressure + heavy rainfall/wind)
            rain_mm = float(env_report.get("rainfall_mm_hr", 0.0))
            if (baro_hpa <= 1004.0 or (baro_trend and baro_trend.rate_of_change_per_cycle <= -2.0)) and rain_mm >= 15.0:
                evidence_list.append(SensorEvidence(
                    sensor_type=SensorType.BAROMETRIC_PRESSURE,
                    observed_value=baro_hpa,
                    threshold_triggered="Low Pressure + Heavy Rainfall",
                    evidence_label="PRESSURE_WEATHER_DETERIORATION",
                    confidence=0.97,
                    description=f"Correlated weather deterioration: falling pressure ({baro_hpa} hPa) combined with {rain_mm} mm/hr precipitation.",
                ))

        # 5. Rainfall & Soil Moisture Evidence (Landslide / Cloudburst)
        rain_mm_hr = float(env_report.get("rainfall_mm_hr", 0.0))
        soil_pct = float(env_report.get("soil_moisture_pct", 0.0))

        if rain_mm_hr >= 25.0:
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.RAINFALL_INTENSITY,
                observed_value=rain_mm_hr,
                threshold_triggered=">= 25.0 mm/hr",
                evidence_label="TORRENTIAL_PRECIPITATION",
                confidence=0.97,
                description=f"Precipitation rate at {rain_mm_hr} mm/hr.",
            ))

        if soil_pct >= 65.0:
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.SOIL_MOISTURE,
                observed_value=soil_pct,
                threshold_triggered=">= 65.0 %",
                evidence_label="SOIL_SATURATION_INSTABILITY",
                confidence=0.95,
                description=f"Slope soil saturation reached {soil_pct}%, high landslide risk.",
            ))

        # 6. IMU Vibration & Tilt Evidence (Earthquake / Building Collapse)
        vib_mm_s = float(env_report.get("vibration_mm_s", 0.0))
        tilt_deg = float(env_report.get("tilt_deg", 0.0))

        if vib_mm_s >= 2.0 or env_report.get("aftershock_active", False):
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.IMU_VIBRATION,
                observed_value=vib_mm_s,
                threshold_triggered=">= 2.0 mm/s or aftershock",
                evidence_label="SEISMIC_TREMOR_DETECTED",
                confidence=0.96,
                description=f"Ground vibration at {vib_mm_s} mm/s with active tremors.",
            ))

        if tilt_deg >= 3.0:
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.IMU_TILT,
                observed_value=tilt_deg,
                threshold_triggered=">= 3.0 deg",
                evidence_label="STRUCTURAL_TILT_DEVIATION",
                confidence=0.95,
                description=f"Inclinometer tilt shifted to {tilt_deg} degrees.",
            ))

        # 7. Vital Signs & Radar / PIR Presence
        radar_readings = [r for r in readings if r.sensor_type == SensorType.HEART_RATE_RADAR]
        pir_readings = [r for r in readings if r.sensor_type == SensorType.PIR_MOTION]
        acoustic_readings = [r for r in readings if r.sensor_type == SensorType.ACOUSTIC]

        active_vitals = [r for r in radar_readings if r.value > 20.0]
        if active_vitals:
            avg_bpm = sum(r.value for r in active_vitals) / len(active_vitals)
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.HEART_RATE_RADAR,
                observed_value=round(avg_bpm, 1),
                threshold_triggered="> 20.0 bpm",
                evidence_label="SURVIVOR_VITALS_CONFIRMED",
                confidence=0.96,
                description=f"Doppler radar confirmed human vital signs (avg {round(avg_bpm, 1)} BPM).",
            ))

        active_motion = [r for r in pir_readings if r.value > 0.15]
        if active_motion:
            max_mot = max(r.value for r in active_motion)
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.PIR_MOTION,
                observed_value=round(max_mot, 2),
                threshold_triggered="> 0.15 index",
                evidence_label="MOTION_ACTIVITY_DETECTED",
                confidence=0.90,
                description=f"PIR motion sensor recorded activity (index {round(max_mot, 2)}).",
            ))

        acoustic_taps = [r for r in acoustic_readings if r.value >= 25.0]
        if acoustic_taps:
            max_db = max(r.value for r in acoustic_taps)
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.ACOUSTIC,
                observed_value=round(max_db, 1),
                threshold_triggered=">= 25.0 dB",
                evidence_label="ACOUSTIC_DISTRESS_SIGNALS",
                confidence=0.88,
                description=f"Acoustic microphones detected tapping/vocal distress at {round(max_db, 1)} dB.",
            ))

        # 8. Hazardous Area + Survivor Correlation
        if (gas_ppm >= 40.0 or smoke_pct >= 30.0) and (active_vitals or active_motion or acoustic_taps):
            evidence_list.append(SensorEvidence(
                sensor_type=SensorType.GAS_CONCENTRATION,
                observed_value=max(gas_ppm, smoke_pct),
                threshold_triggered="Gas/Smoke Elevated + Human Presence Detected",
                evidence_label="HAZARDOUS_AREA_SURVIVOR_DETECTED",
                confidence=0.98,
                description="Human survivor presence detected inside hazardous gas/smoke environment. Urgent life-safety rescue required.",
            ))

        return evidence_list


# --------------------------------------------------------------------------- #
# 4. Disaster Scenario Inference Engine (19 Master Scenarios)
# --------------------------------------------------------------------------- #
class DisasterScenarioInferenceEngine:
    """
    Evaluates evidence against all 19 Disaster Scenarios in the master catalog.
    Computes confidence score (0-100%), overall risk level, survivor status,
    and recommended tactical rescue response.
    """

    def infer_scenarios(
        self,
        evidence: List[SensorEvidence],
        env_report: Dict[str, Any],
        active_scenario_hint: Optional[str] = None,
    ) -> List[ScenarioInferenceResult]:
        evidence_labels = {e.evidence_label for e in evidence}
        results: List[ScenarioInferenceResult] = []

        for scenario in DISASTER_SCENARIOS:
            s_id = scenario["id"]
            s_name = scenario["name"]
            score, risk, primary_ev, action = self._evaluate_single_scenario(
                s_id, evidence_labels, env_report, active_scenario_hint
            )
            results.append(
                ScenarioInferenceResult(
                    scenario_id=s_id,
                    scenario_name=s_name,
                    confidence_pct=round(score, 1),
                    risk_level=risk,
                    primary_evidence=primary_ev,
                    secondary_hazards=self._get_cascading_candidates(s_id),
                    recommended_action=action,
                )
            )

        # Sort by confidence descending
        results.sort(key=lambda r: r.confidence_pct, reverse=True)
        return results

    def infer_scenario(
        self,
        evidence: List[SensorEvidence],
        readings: Optional[List[SensorReading]] = None,
        env_report: Optional[Dict[str, Any]] = None,
        active_scenario_hint: Optional[str] = None,
    ) -> DisasterAssessment:
        if env_report is None:
            env_report = {}
        all_results = self.infer_scenarios(evidence, env_report, active_scenario_hint)
        primary = all_results[0] if all_results else None
        secondaries = all_results[1:4] if len(all_results) > 1 else []
        ev_labels = {e.evidence_label for e in evidence}
        overall_risk = primary.risk_level if primary else RiskLevel.LOW
        if "HAZARDOUS_AREA_SURVIVOR_DETECTED" in ev_labels:
            overall_risk = RiskLevel.CRITICAL

        return DisasterAssessment(
            primary_scenario=primary,
            secondary_scenarios=secondaries,
            overall_risk=overall_risk,
            confidence_pct=primary.confidence_pct if primary else 0.0,
            active_evidence=evidence,
            recommended_action=primary.recommended_action if primary else "",
        )

    def _evaluate_single_scenario(
        self,
        scenario_id: str,
        ev_labels: set[str],
        env_report: Dict[str, Any],
        hint: Optional[str] = None,
    ) -> Tuple[float, RiskLevel, List[str], str]:
        score = 15.0  # baseline prior
        matched_ev: List[str] = []
        risk = RiskLevel.LOW
        action = "Maintain continuous perimeter monitoring."

        rain = float(env_report.get("rainfall_mm_hr", 0.0))
        soil = float(env_report.get("soil_moisture_pct", 0.0))
        vib = float(env_report.get("vibration_mm_s", 0.0))
        tilt = float(env_report.get("tilt_deg", 0.0))
        gas = float(env_report.get("gas_concentration_ppm", 0.0))
        smoke = float(env_report.get("smoke_density_pct", 0.0))
        baro = float(env_report.get("barometric_pressure_hpa", 1013.25))
        temp = float(env_report.get("ambient_temp_c", 20.0))

        # Check hint affinity
        if hint and (hint == scenario_id or hint.startswith(scenario_id)):
            score += 25.0

        if scenario_id == "earthquake":
            if "SEISMIC_TREMOR_DETECTED" in ev_labels or vib >= 2.0:
                score += 40.0
                matched_ev.append("High-amplitude ground vibration / aftershocks")
            if "STRUCTURAL_TILT_DEVIATION" in ev_labels or tilt >= 2.0:
                score += 25.0
                matched_ev.append("Ground / building tilt deviation")
            if "ACOUSTIC_DISTRESS_SIGNALS" in ev_labels or "SURVIVOR_VITALS_CONFIRMED" in ev_labels:
                score += 15.0
                matched_ev.append("Acoustic/Radar trapped survivor vitals")
            action = "Deploy Urban Search & Rescue (USAR), acoustic void probes, and heavy extrication equipment."

        elif scenario_id == "flood":
            if "CRITICAL_FLOOD_SUBMERSION" in ev_labels:
                score += 45.0
                matched_ev.append("Significant standing flood water level")
            if "RAPID_SURGE_WATER_RISE" in ev_labels or rain >= 15.0:
                score += 30.0
                matched_ev.append("Torrential rainfall driving water rise")
            if "HIGH_VELOCITY_FLOOD_CURRENT" in ev_labels:
                score += 15.0
                matched_ev.append("Swift water current")
            action = "Deploy swift-water rescue teams, motorized inflatable rescue boats, and high-ground staging."

        elif scenario_id == "cyclone":
            if "SEVERE_BAROMETRIC_PRESSURE_DROP" in ev_labels or baro <= 990.0:
                score += 50.0
                matched_ev.append("Steep barometric pressure plunge")
            if "TORRENTIAL_PRECIPITATION" in ev_labels or rain >= 30.0:
                score += 30.0
                matched_ev.append("Extreme precipitation rate")
            action = "Activate storm surge defenses, order mandatory coastal evacuation, and secure high-wind shelters."

        elif scenario_id == "landslide":
            if "SOIL_SATURATION_INSTABILITY" in ev_labels or soil >= 65.0:
                score += 45.0
                matched_ev.append("Critical slope soil saturation")
            if "STRUCTURAL_TILT_DEVIATION" in ev_labels or tilt >= 3.5:
                score += 25.0
                matched_ev.append("Inclinometer ground shift detected")
            if rain >= 20.0:
                score += 15.0
                matched_ev.append("Sustained rainfall saturating hillside")
            action = "Deploy geotechnical radar, clear debris blockage, and evacuate base-of-slope populated zones."

        elif scenario_id == "building_collapse":
            if "STRUCTURAL_TILT_DEVIATION" in ev_labels or tilt >= 4.0:
                score += 40.0
                matched_ev.append("Severe structural lean / tilt")
            if "ACOUSTIC_DISTRESS_SIGNALS" in ev_labels:
                score += 30.0
                matched_ev.append("Tapping / acoustic cries in rubble voids")
            if "SURVIVOR_VITALS_CONFIRMED" in ev_labels:
                score += 15.0
                matched_ev.append("Radar vitals in confined spaces")
            action = "Deploy canine search teams, structural shoring teams, and fiber-optic search cameras."

        elif scenario_id == "urban_fire":
            if "EXTREME_THERMAL_SIGNATURE" in ev_labels or temp >= 45.0:
                score += 45.0
                matched_ev.append("High ambient thermal radiation")
            if "DENSE_SMOKE_OBSCURATION" in ev_labels or "CRITICAL_SMOKE_OBSCURATION" in ev_labels or smoke >= 20.0:
                score += 30.0
                matched_ev.append("Dense particulate smoke obscuration")
            if "TOXIC_COMBUSTIBLE_GAS_ALERT" in ev_labels or gas >= 30.0:
                score += 15.0
                matched_ev.append("Combustion gas byproducts detected")
            if temp < 35.0 and smoke < 15.0:
                # Gas alone without heat or smoke is not fire
                score = min(score, 15.0)
            action = "Deploy fire suppression units, establish water relays, and deploy positive-pressure ventilation."

        elif scenario_id == "wildfire":
            if "EXTREME_THERMAL_SIGNATURE" in ev_labels or temp >= 40.0:
                score += 40.0
                matched_ev.append("Intense vegetation heat signature")
            if "DENSE_SMOKE_OBSCURATION" in ev_labels or "CRITICAL_SMOKE_OBSCURATION" in ev_labels or smoke >= 25.0:
                score += 35.0
                matched_ev.append("Widespread smoke plume")
            if soil <= 40.0 and rain <= 5.0:
                score += 15.0
                matched_ev.append("Arid dry soil and vegetation conditions")
            action = "Establish containment perimeter, deploy aerial water drops, and initiate wilderness evacuation."

        elif scenario_id == "chemical_leak":
            if "CRITICAL_GAS_CONCENTRATION" in ev_labels or gas >= 70.0:
                score += 65.0
                matched_ev.append("Critical atmospheric toxic gas concentration")
            elif "TOXIC_COMBUSTIBLE_GAS_ALERT" in ev_labels or gas >= 35.0:
                score += 50.0
                matched_ev.append("Elevated toxic gas concentration")
            if "RAPID_GAS_CONCENTRATION_SURGE" in ev_labels:
                score += 20.0
                matched_ev.append("Rapidly surging gas concentration")
            if temp <= 38.0 and smoke <= 20.0:
                score += 15.0
                matched_ev.append("Low smoke and ambient temperature confirm chemical leak rather than fire")
            action = "Establish HazMat hot zone perimeter, deploy self-contained breathing apparatus (SCBA) crews."

        elif scenario_id == "industrial_accident":
            if ("TOXIC_COMBUSTIBLE_GAS_ALERT" in ev_labels or "CRITICAL_GAS_CONCENTRATION" in ev_labels or gas >= 35.0):
                score += 40.0
                matched_ev.append("Industrial chemical/gas surge detected")
            if ("DENSE_SMOKE_OBSCURATION" in ev_labels or smoke >= 20.0 or "EXTREME_THERMAL_SIGNATURE" in ev_labels or temp >= 35.0):
                score += 35.0
                matched_ev.append("Industrial smoke/thermal footprint detected")
            if "RAPID_GAS_CONCENTRATION_SURGE" in ev_labels:
                score += 15.0
                matched_ev.append("Sudden industrial gas spike")
            action = "Isolate industrial plant valves, deploy foam suppression, and search factory floor."

        elif scenario_id == "avalanche":
            if "HYPOTHERMIC_THERMAL_SIGNATURE" in ev_labels or temp <= 0.0:
                score += 45.0
                matched_ev.append("Sub-freezing ambient temperature and cold signatures")
            if "SURVIVOR_VITALS_CONFIRMED" in ev_labels:
                score += 25.0
                matched_ev.append("Faint subsurface radar vitals under snowpack")
            action = "Deploy avalanche transceivers, probe search lines, and thermal re-warming medical teams."

        elif scenario_id == "tsunami":
            if "CRITICAL_FLOOD_SUBMERSION" in ev_labels and "HIGH_VELOCITY_FLOOD_CURRENT" in ev_labels:
                score += 55.0
                matched_ev.append("Violent sea surge current and deep water")
            action = "Evacuate all coastal sectors to elevation >= 30m immediately; deploy offshore rescue boats."

        elif scenario_id == "dam_failure":
            if "RAPID_SURGE_WATER_RISE" in ev_labels and "HIGH_VELOCITY_FLOOD_CURRENT" in ev_labels:
                score += 65.0
                matched_ev.append("Catastrophic water surge rate and extreme current")
            action = "Sound emergency valley sirens, clear downstream floodway, and deploy rapid boat evacuation."

        elif scenario_id == "cloudburst":
            if "TORRENTIAL_PRECIPITATION" in ev_labels and rain >= 40.0:
                score += 65.0
                matched_ev.append("Extreme precipitation rate (cloudburst threshold)")
            action = "Alert hillside communities, clear stormwater catchments, and rescue flash torrent victims."

        elif scenario_id == "heatwave":
            if temp >= 42.0:
                score += 60.0
                matched_ev.append("Extreme ambient air temperature anomaly")
            action = "Deploy mobile hydration stations, cooling centers, and vulnerable citizen checkups."

        elif scenario_id == "drought":
            if temp >= 35.0 and rain <= 0.5:
                score += 35.0
                matched_ev.append("Protracted arid heat with zero rainfall")
            action = "Coordinate bulk potable water distribution and agricultural emergency logistics."

        elif scenario_id == "stampede":
            if "MOTION_ACTIVITY_DETECTED" in ev_labels and "ACOUSTIC_DISTRESS_SIGNALS" in ev_labels:
                score += 40.0
                matched_ev.append("Crowd density motion spikes and acoustic crush screams")
            action = "Open emergency dispersal gates, deploy mass-casualty triage, and establish one-way flow."

        elif scenario_id == "transport_accident":
            if "ACOUSTIC_DISTRESS_SIGNALS" in ev_labels and "SURVIVOR_VITALS_CONFIRMED" in ev_labels:
                score += 35.0
                matched_ev.append("Extrication distress signals and multi-victim vitals")
            action = "Deploy hydraulic cutters, stabilize vehicle wreckage, and triage traumatic impact injuries."

        elif scenario_id == "infrastructure_entrapment":
            if "ACOUSTIC_DISTRESS_SIGNALS" in ev_labels and "SURVIVOR_VITALS_CONFIRMED" in ev_labels:
                score += 40.0
                matched_ev.append("Subterranean tapping acoustic signals and localized radar vitals")
            action = "Deploy technical confined-space SAR teams, borehole cameras, and atmospheric ventilation."

        elif scenario_id == "multi_hazard":
            compound_count = sum([
                1 if "SEISMIC_TREMOR_DETECTED" in ev_labels else 0,
                1 if "CRITICAL_FLOOD_SUBMERSION" in ev_labels or "TORRENTIAL_PRECIPITATION" in ev_labels else 0,
                1 if "EXTREME_THERMAL_SIGNATURE" in ev_labels or "DENSE_SMOKE_OBSCURATION" in ev_labels else 0,
                1 if "TOXIC_COMBUSTIBLE_GAS_ALERT" in ev_labels else 0,
                1 if "SOIL_SATURATION_INSTABILITY" in ev_labels else 0,
            ])
            if compound_count >= 2:
                score += 30.0 * compound_count
                matched_ev.append(f"Simultaneous detection across {compound_count} independent hazard modalities")
            action = "Execute Multi-Agency Incident Command System (ICS) and cross-domain task force deployment."

        score = min(100.0, max(5.0, score))

        # Risk classification
        if score >= 75.0:
            risk = RiskLevel.CRITICAL
        elif score >= 50.0:
            risk = RiskLevel.HIGH
        elif score >= 30.0:
            risk = RiskLevel.MEDIUM
        else:
            risk = RiskLevel.LOW

        return score, risk, matched_ev, action

    def _get_cascading_candidates(self, primary_id: str) -> List[str]:
        return MultiHazardCascadeEngine().evaluate_cascades(primary_id)


# --------------------------------------------------------------------------- #
# 4. Multi-Hazard Cascade Engine
# --------------------------------------------------------------------------- #
class MultiHazardCascadeEngine:
    """Evaluates cascading secondary hazards triggered by primary disasters."""
    def __init__(self):
        self.cascade_map = {
            "earthquake": ["building_collapse", "landslide", "urban_fire", "chemical_leak", "tsunami"],
            "flood": ["dam_failure", "landslide", "infrastructure_entrapment"],
            "cyclone": ["flood", "landslide", "building_collapse", "storm_surge"],
            "landslide": ["infrastructure_entrapment", "transport_accident", "flood"],
            "urban_fire": ["building_collapse", "chemical_leak"],
            "wildfire": ["urban_fire", "landslide", "smoke_hazard"],
            "industrial_accident": ["chemical_leak", "urban_fire", "building_collapse"],
            "cloudburst": ["flood", "landslide", "dam_failure", "flash_flood"],
            "tsunami": ["flood", "building_collapse", "coastal_inundation"],
            "avalanche": ["hypothermia", "trauma", "suffocation"],
            "volcanic_eruption": ["pyroclastic_flow", "lahar", "ash_fall", "toxic_gas"],
        }

    def evaluate_cascades(self, primary_id: str, env_report: Optional[Dict[str, Any]] = None) -> List[str]:
        candidates = list(self.cascade_map.get(primary_id, ["multi_hazard"]))
        if env_report:
            if env_report.get("rainfall_mm_hr", 0) > 30.0 and "landslide" not in candidates:
                candidates.append("landslide")
            if env_report.get("gas_concentration_ppm", 0) > 100.0 and "chemical_leak" not in candidates:
                candidates.append("chemical_leak")
        return candidates


# --------------------------------------------------------------------------- #
# 5. Alert Lifecycle Manager
# --------------------------------------------------------------------------- #
class AlertLifecycleManager:
    """
    Manages active alert lifecycles: deduplication, severity elevation,
    auto-escalation, and auto-resolution in the active alert ledger.
    """

    def evaluate_and_sync(
        self,
        session_id: str,
        cycle: int,
        assessment: DisasterAssessment,
        active_alerts_db: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        return self.sync_alerts(
            session_id=session_id,
            primary_scenario=assessment.primary_scenario,
            secondary_scenarios=assessment.secondary_scenarios,
            evidence=assessment.active_evidence,
        )

    def sync_alerts(
        self,
        session_id: str,
        primary_scenario: ScenarioInferenceResult,
        secondary_scenarios: List[ScenarioInferenceResult],
        evidence: List[SensorEvidence],
    ) -> List[Dict[str, Any]]:
        active_alerts: List[Dict[str, Any]] = []

        # 1. Primary Scenario Alert
        if primary_scenario.confidence_pct >= 40.0:
            alert_key = f"{session_id}-{primary_scenario.scenario_id}"
            title = f"DISASTER ALERT: {primary_scenario.scenario_name.upper()}"
            summary = "; ".join(primary_scenario.primary_evidence) if primary_scenario.primary_evidence else primary_scenario.recommended_action
            db.upsert_active_alert(
                alert_key=alert_key,
                session_id=session_id,
                hazard_type=primary_scenario.scenario_id,
                alert_title=title,
                severity=primary_scenario.risk_level.value,
                confidence_pct=primary_scenario.confidence_pct,
                evidence_summary=summary,
            )

        # 2. Secondary High-Confidence Cascading Alerts
        for sec in secondary_scenarios:
            if sec.confidence_pct >= 60.0 and sec.scenario_id != primary_scenario.scenario_id:
                alert_key = f"{session_id}-{sec.scenario_id}"
                title = f"CASCADING HAZARD: {sec.scenario_name.upper()}"
                summary = "; ".join(sec.primary_evidence) if sec.primary_evidence else f"Secondary risk resulting from {primary_scenario.scenario_name}."
                db.upsert_active_alert(
                    alert_key=alert_key,
                    session_id=session_id,
                    hazard_type=sec.scenario_id,
                    alert_title=title,
                    severity=sec.risk_level.value,
                    confidence_pct=sec.confidence_pct,
                    evidence_summary=summary,
                )

        # 3. Life-Safety Survivor Hazard Alert
        for ev in evidence:
            if ev.evidence_label == "HAZARDOUS_AREA_SURVIVOR_DETECTED":
                alert_key = f"{session_id}-survivor-hazard"
                db.upsert_active_alert(
                    alert_key=alert_key,
                    session_id=session_id,
                    hazard_type="hazardous_area_survivor",
                    alert_title="LIFE-SAFETY ALERT: SURVIVOR IN HAZARDOUS ATMOSPHERE",
                    severity="CRITICAL",
                    confidence_pct=98.0,
                    evidence_summary="Survivor vital signs detected within critical toxic gas / dense smoke plume.",
                )

        # 4. Dedicated Barometric Pressure & Weather Warnings
        for ev in evidence:
            if ev.evidence_label in ("CRITICAL_BAROMETRIC_PRESSURE_PLUNGE", "SEVERE_BAROMETRIC_PRESSURE_DROP"):
                alert_key = f"{session_id}-pressure-severe-drop"
                db.upsert_active_alert(
                    alert_key=alert_key,
                    session_id=session_id,
                    hazard_type="barometric_pressure_drop",
                    alert_title="WEATHER ALERT: SEVERE BAROMETRIC PRESSURE DROP",
                    severity="HIGH" if ev.evidence_label == "SEVERE_BAROMETRIC_PRESSURE_DROP" else "CRITICAL",
                    confidence_pct=ev.confidence * 100.0,
                    evidence_summary=ev.description,
                )
            elif ev.evidence_label == "RAPID_PRESSURE_DROP_DETECTED":
                alert_key = f"{session_id}-pressure-rapid-drop"
                db.upsert_active_alert(
                    alert_key=alert_key,
                    session_id=session_id,
                    hazard_type="rapid_pressure_drop",
                    alert_title="METEOROLOGICAL WARNING: RAPID PRESSURE PLUNGE",
                    severity="HIGH",
                    confidence_pct=ev.confidence * 100.0,
                    evidence_summary=ev.description,
                )
            elif ev.evidence_label == "PRESSURE_WEATHER_DETERIORATION":
                alert_key = f"{session_id}-pressure-weather-deterioration"
                db.upsert_active_alert(
                    alert_key=alert_key,
                    session_id=session_id,
                    hazard_type="weather_deterioration",
                    alert_title="WEATHER WARNING: ADVERSE CYCLONIC CONDITIONS",
                    severity="HIGH",
                    confidence_pct=ev.confidence * 100.0,
                    evidence_summary=ev.description,
                )

        # Retrieve active alerts from DB
        return db.list_active_alerts(session_id=session_id, status="ACTIVE")


# --------------------------------------------------------------------------- #
# 6. Unified Scenario Intelligence Coordinator
# --------------------------------------------------------------------------- #
class ScenarioIntelligenceEngine:
    """
    Unified end-to-end intelligence engine coordinating sensor validation,
    time-series trends, health checks, evidence extraction, scenario inference,
    cascading disaster assessment, and alert synchronization.
    """

    def __init__(self):
        self.trend_tracker = SensorTrendTracker(window_size=60)
        self.health_monitor = SensorHealthMonitor()
        self.evidence_extractor = SensorEvidenceExtractor()
        self.inference_engine = DisasterScenarioInferenceEngine()
        self.alert_manager = AlertLifecycleManager()

    def process_cycle(
        self,
        session_id: str,
        cycle: int,
        readings: List[SensorReading],
        env_report: Dict[str, Any],
        battery_map: Dict[str, float],
        active_scenario_hint: Optional[str] = None,
    ) -> DisasterAssessment:
        # Step 1: Push trends for all incoming readings
        trends: List[SensorTrend] = [self.trend_tracker.push_reading(r) for r in readings]

        # Step 2: Health evaluation per node
        health_records: List[SensorHealth] = []
        by_node: Dict[str, List[SensorReading]] = defaultdict(list)
        for r in readings:
            by_node[r.victim_id or "SITE"].append(r)

        for nid, n_readings in by_node.items():
            bat = battery_map.get(nid, 100.0)
            health_records.extend(self.health_monitor.evaluate_node_health(nid, bat, n_readings))

        # Step 3: Extract prioritized semantic evidence
        evidence_list = self.evidence_extractor.extract_evidence(readings, trends, env_report)

        # Step 4: Infer scenario matches
        scenario_matches = self.inference_engine.infer_scenarios(
            evidence_list, env_report, active_scenario_hint
        )

        primary = scenario_matches[0] if scenario_matches else ScenarioInferenceResult(
            scenario_id="unknown",
            scenario_name="Unknown Scenario",
            confidence_pct=0.0,
            risk_level=RiskLevel.LOW,
            primary_evidence=[],
            secondary_hazards=[],
            recommended_action="Monitor site.",
        )
        secondary = [s for s in scenario_matches[1:4] if s.confidence_pct >= 25.0]

        # Step 5: Determine survivor status summary
        has_vitals = any(e.evidence_label == "SURVIVOR_VITALS_CONFIRMED" for e in evidence_list)
        has_motion = any(e.evidence_label == "MOTION_ACTIVITY_DETECTED" for e in evidence_list)
        if has_vitals and has_motion:
            survivor_status = "DETECTED_ACTIVE_SURVIVORS"
        elif has_vitals:
            survivor_status = "DETECTED_IMMOBILE_SURVIVORS"
        elif has_motion:
            survivor_status = "POSSIBLE_SURVIVOR_MOVEMENT"
        else:
            survivor_status = "ACTIVE_SEARCH_IN_PROGRESS"

        # Step 6: Sync alerts into active ledger
        active_alerts = self.alert_manager.sync_alerts(
            session_id=session_id,
            primary_scenario=primary,
            secondary_scenarios=secondary,
            evidence=evidence_list,
        )

        assessment = DisasterAssessment(
            primary_scenario=primary,
            secondary_scenarios=secondary,
            active_evidence=evidence_list,
            overall_risk=primary.risk_level,
            confidence_pct=primary.confidence_pct,
            survivor_status=survivor_status,
            recommended_action=primary.recommended_action,
            assessed_at=_utc_now_iso(),
            cycle=cycle,
        )

        # Step 7: Persist intelligence batch to database
        try:
            db.log_sensor_health_batch(session_id, cycle, health_records)
            db.log_sensor_trends_batch(session_id, cycle, trends)
            db.log_scenario_intelligence(session_id, cycle, {
                "primary_scenario": {
                    "scenario_id": primary.scenario_id,
                    "scenario_name": primary.scenario_name,
                    "confidence_pct": primary.confidence_pct,
                    "risk_level": primary.risk_level.value,
                    "recommended_action": primary.recommended_action,
                },
                "secondary_scenarios": [
                    {
                        "scenario_id": s.scenario_id,
                        "scenario_name": s.scenario_name,
                        "confidence_pct": s.confidence_pct,
                        "risk_level": s.risk_level.value,
                    }
                    for s in secondary
                ],
                "active_evidence": [
                    {
                        "sensor_type": e.sensor_type.value,
                        "evidence_label": e.evidence_label,
                        "observed_value": e.observed_value,
                        "confidence": e.confidence,
                        "description": e.description,
                    }
                    for e in evidence_list
                ],
                "confidence_pct": primary.confidence_pct,
                "overall_risk": primary.risk_level.value,
                "survivor_status": survivor_status,
            })
        except Exception as e:
            # Soft fallback if DB connection fails in transient test runners
            pass

        return assessment

    def reset(self):
        self.trend_tracker.reset()


# Global singleton instance
global_scenario_intelligence = ScenarioIntelligenceEngine()
