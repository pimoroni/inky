"""Red/Yellow wHAT (JD79668) and pHAT (JD79661) speed, border and partial refresh tests."""
import importlib
import time
from unittest import mock

import pytest

DRIVERS = [
    ("inky_jd79668", "JD79668"),
    ("inky_jd79661", "JD79661"),
]


@pytest.fixture(autouse=True)
def fast_time(monkeypatch):
    clock = iter(range(0, 10**9, 10))
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(time, "monotonic", lambda: next(clock))


def make_inky(module_name, **kwargs):
    module = importlib.import_module(f"inky.{module_name}")
    import gpiodevice
    from gpiod.line import Value

    lines = gpiodevice.find_chip_by_platform.return_value.request_lines.return_value
    lines.get_value.return_value = Value.ACTIVE
    display = module.Inky(spi_bus=mock.MagicMock(), **kwargs)
    display._send_command = mock.MagicMock(wraps=display._send_command)
    return module, display


def commands(display, command):
    return [call for call in display._send_command.call_args_list if call.args[0] == command]


def window(first_row, last_row, first_column, last_column):
    return [
        first_column >> 8, first_column & 0xFF, last_column >> 8, last_column & 0xFF,
        first_row >> 8, first_row & 0xFF, last_row >> 8, last_row & 0xFF, 0x01,
    ]


@pytest.mark.parametrize("module_name,prefix", DRIVERS)
@pytest.mark.parametrize("speed", ["NORMAL", "MEDIUM", "FAST"])
def test_speed_sets_pll(GPIO, spidev, module_name, prefix, speed):
    module = importlib.import_module(f"inky.{module_name}")
    _, display = make_inky(module_name, speed=getattr(module.Inky, speed))
    display.show()

    pll = commands(display, getattr(module, f"{prefix}_PLL"))
    assert pll
    assert all(call.args[-1] == [getattr(module.Inky, speed)] for call in pll)


@pytest.mark.parametrize("module_name,prefix", DRIVERS)
def test_invalid_speed(GPIO, spidev, module_name, prefix):
    with pytest.raises(ValueError):
        make_inky(module_name, speed=0x99)


@pytest.mark.parametrize("module_name,prefix", DRIVERS)
@pytest.mark.parametrize("region", [
    (0, 0, 0, 10),
    (0, 0, 10, 0),
    (-1, 0, 10, 10),
    (0, -1, 10, 10),
    (0, 0, 10000, 10),
    (0, 0, 10, 10000),
])
def test_region_outside_display(GPIO, spidev, module_name, prefix, region):
    _, display = make_inky(module_name)
    with pytest.raises(ValueError):
        display.set_region(*region)


@pytest.mark.parametrize("module_name,prefix", DRIVERS)
def test_region_must_be_integers(GPIO, spidev, module_name, prefix):
    _, display = make_inky(module_name)
    with pytest.raises(TypeError):
        display.set_region(1.5, 0, 10, 10)


@pytest.mark.parametrize("module_name,prefix", DRIVERS)
def test_reset_region(GPIO, spidev, module_name, prefix):
    _, display = make_inky(module_name)
    display.set_region(0, 0, 10, 10)
    assert display.region == (0, 0, 10, 10)
    display.reset_region()
    assert display.region is None


@pytest.mark.parametrize("module_name,prefix", DRIVERS)
@pytest.mark.parametrize("colour,expected", [("BLACK", 0x17), ("WHITE", 0x37), ("YELLOW", 0x57), ("RED", 0x77)])
def test_border_colour(GPIO, spidev, module_name, prefix, colour, expected):
    module, display = make_inky(module_name)
    display.set_border(getattr(display, colour))
    display.show()

    assert commands(display, getattr(module, f"{prefix}_CDI"))[-1].args[-1] == [expected]


# the pHAT sends 6 hidden rows with its 122, rotated onto a 128 x 250 panel
@pytest.mark.parametrize("module_name,prefix,length", [
    ("inky_jd79668", "JD79668", 400 * 300 // 4),
    ("inky_jd79661", "JD79661", 128 * 250 // 4),
])
def test_full_refresh_has_no_window(GPIO, spidev, module_name, prefix, length):
    module, display = make_inky(module_name)
    display.show()

    assert commands(display, getattr(module, f"{prefix}_PTLW")) == []
    assert len(commands(display, getattr(module, f"{prefix}_DTM"))[0].args[-1]) == length


# wHAT columns 10 to 14 widen to 8 to 15, pHAT rows 20 to 22 land on panel columns 99 to 101 and widen to 96 to 103
@pytest.mark.parametrize("module_name,prefix,expected,length,index,shift", [
    ("inky_jd79668", "JD79668", window(20, 22, 8, 15), 3 * 8 // 4, 0, 2),
    ("inky_jd79661", "JD79661", window(10, 14, 96, 103), 5 * 8 // 4, 1, 4),
])
def test_partial_refresh_window(GPIO, spidev, module_name, prefix, expected, length, index, shift):
    module, display = make_inky(module_name)
    display.set_pixel(10, 20, display.RED)
    display.set_region(10, 20, 5, 3)
    display.show()

    ptlw = commands(display, getattr(module, f"{prefix}_PTLW"))
    assert ptlw[0].args[-1] == expected
    assert ptlw[-1].args[-1] == [0x00] * 9

    cdi = commands(display, getattr(module, f"{prefix}_CDI"))
    assert cdi[-1].args[-1] == [getattr(module, f"{prefix}_CDI_BORDER_FLOAT")]

    data = commands(display, getattr(module, f"{prefix}_DTM"))[0].args[-1]
    assert len(data) == length
    assert data[index] == display.RED << shift


@pytest.mark.parametrize("module_name,prefix,h_flip,v_flip,rotation,expected", [
    ("inky_jd79668", "JD79668", False, False, 0, window(0, 1, 0, 3)),
    ("inky_jd79668", "JD79668", True, False, 0, window(298, 299, 0, 3)),
    ("inky_jd79668", "JD79668", False, True, 0, window(0, 1, 396, 399)),
    ("inky_jd79668", "JD79668", True, True, 0, window(298, 299, 396, 399)),
    ("inky_jd79668", "JD79668", False, False, 180, window(298, 299, 396, 399)),
    ("inky_jd79661", "JD79661", False, False, 0, window(0, 3, 120, 123)),
    ("inky_jd79661", "JD79661", True, False, 0, window(0, 3, 4, 7)),
    ("inky_jd79661", "JD79661", False, True, 0, window(246, 249, 120, 123)),
    ("inky_jd79661", "JD79661", True, True, 0, window(246, 249, 4, 7)),
    ("inky_jd79661", "JD79661", False, False, 180, window(246, 249, 4, 7)),
])
def test_partial_refresh_window_orientation(GPIO, spidev, module_name, prefix, h_flip, v_flip, rotation, expected):
    module, display = make_inky(module_name, h_flip=h_flip, v_flip=v_flip)
    display.rotation = rotation
    display.set_region(0, 0, 4, 2)
    display.show()

    assert commands(display, getattr(module, f"{prefix}_PTLW"))[0].args[-1] == expected
