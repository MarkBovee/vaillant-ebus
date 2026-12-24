"""Long-term statistics: live temperature and pressure sensors keep a state class, settings do not (issue #311)."""

from __future__ import annotations

import pytest

from tests import test_coordinator as tc

assert tc  # the import loads the integration against the Home Assistant mocks

from vaillant_ebus.backend.mapping import REGISTER_MAP, SETTING_SENSORS_WITHOUT_STATISTICS, get_meta  # noqa: E402


# Intent: every register the reporters named has statistics, also on the circuit names of their controllers.
# Why: without a state class Home Assistant drops the history at the recorder purge.
@pytest.mark.parametrize(
    ("circuit", "name", "field"),
    [
        ("hmu", "SourceTempInput", "value"),
        ("hmu", "FlowTemp", "value"),
        ("hmu", "Status01", "temp_2"),
        ("vwz", "Status01", "temp"),
        ("ctlv2", "HwcStorageTemp", "value"),
        ("ctlv3", "Hc1ActualFlowTempDesired", "value"),
        ("700", "OutsideTempAvg", "value"),
        ("700", "WaterPressure", "value"),
        ("700", "Hc1FlowTemp", "value"),
        ("broadcast", "Outsidetemp", "value"),
    ],
)
def test_live_temperatures_and_pressures_keep_statistics(circuit: str, name: str, field: str) -> None:
    assert get_meta(circuit, name, field).state_class == "measurement"


# Intent: settings and limits stay without statistics, and every excluded key exists.
# Why: a chosen value is not a measurement, and a renamed key would silently lose its exclusion.
def test_settings_stay_without_statistics() -> None:
    assert SETTING_SENSORS_WITHOUT_STATISTICS <= set(REGISTER_MAP)
    assert [key for key in SETTING_SENSORS_WITHOUT_STATISTICS if REGISTER_MAP[key].state_class] == []
    assert get_meta("ctlv2", "Hc1HeatingFlowTempMax").state_class == ""
    assert get_meta("ctlv2", "Z1DayTemp").state_class == ""
