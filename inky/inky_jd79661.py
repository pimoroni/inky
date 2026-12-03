"""Inky e-Ink Display Driver."""
import operator
import time
import warnings
from typing import ClassVar

import gpiod
import gpiodevice
import numpy
from gpiod.line import Bias, Direction, Value
from PIL import Image

from . import eeprom

BLACK = 0
WHITE = 1
YELLOW = 2
RED = 3

DESATURATED_PALETTE = [
    [0, 0, 0],
    [255, 255, 255],
    [255, 255, 0],
    [255, 0, 0]]

SATURATED_PALETTE = [
    [13, 13, 13],
    [71, 71, 71],
    [81, 62, 10],
    [42, 13, 10]]

RESET_PIN = 27  # PIN13
BUSY_PIN = 17   # PIN11
DC_PIN = 22     # PIN15

MOSI_PIN = 10
SCLK_PIN = 11
CS_PIN = 8

JD79661_PSR = 0x00
JD79661_PWR = 0x01
JD79661_POF = 0x02
JD79661_POFS = 0x03
JD79661_PON = 0x04
JD79661_BTST_P = 0x06
JD79661_DSLP = 0x07
JD79661_DTM = 0x10
JD79661_DRF = 0x12
JD79661_PLL = 0x30
JD79661_CDI = 0x50
JD79661_TCON = 0x60
JD79661_TRES = 0x61
JD79661_PTLW = 0x83
JD79661_PWS = 0xE3

JD79661_PTLW_ENABLE = 0x01
JD79661_PTLW_DISABLE = 0x00
JD79661_CDI_BORDER_FLOAT = 0x97


X_ADDR_START_H = 0x00
X_ADDR_START_L = 0x80
Y_ADDR_START_H = 0x00
Y_ADDR_START_L = 0xFA


_SPI_CHUNK_SIZE = 4096

_RESOLUTION_2_13_INCH = (250, 122)

_RESOLUTION = {
    _RESOLUTION_2_13_INCH: (_RESOLUTION_2_13_INCH[0], _RESOLUTION_2_13_INCH[1], 0, 0, 0, 0b01),
}


def _be16(value):
    return [(value >> 8) & 0xFF, value & 0xFF]


def _check_region(x, y, w, h, width, height):
    x, y, w, h = (operator.index(v) for v in (x, y, w, h))
    if w < 1 or h < 1 or x < 0 or y < 0 or x + w > width or y + h > height:
        raise ValueError(f"Region {x},{y} {w}x{h} must be inside the {width}x{height} display!")
    return x, y, w, h


def _pack(px):
    px = px.flatten()
    return (((px[::4] & 0x03) << 6) | ((px[1::4] & 0x03) << 4) | ((px[2::4] & 0x03) << 2) | (px[3::4] & 0x03)).astype("uint8").tolist()


class Inky:
    """Inky e-Ink Display Driver."""

    BLACK = 0
    WHITE = 1
    YELLOW = 2
    RED = 3

    # Refresh speeds, set via the PLL (0x30) frame rate
    NORMAL = 0x08  # dynamic frame rate
    MEDIUM = 0x05  # fixed 85Hz
    FAST = 0x07    # fixed 120Hz

    WIDTH = 0
    HEIGHT = 0

    DESATURATED_PALETTE: ClassVar = [
        [0, 0, 0],
        [255, 255, 255],
        [255, 255, 0],
        [255, 0, 0]]

    SATURATED_PALETTE: ClassVar = [
        [13, 13, 13],
        [71, 71, 71],
        [81, 62, 10],
        [42, 13, 10]]

    def __init__(self, resolution=None, colour="red/yellow", cs_pin=CS_PIN, dc_pin=DC_PIN, reset_pin=RESET_PIN, busy_pin=BUSY_PIN, h_flip=False, v_flip=False, spi_bus=None, i2c_bus=None, gpio=None, speed=NORMAL):
        """Initialise an Inky Display.

        :param resolution: (width, height) in pixels, default: (800, 480)
        :param colour: one of red, black or yellow, default: black
        :param cs_pin: chip-select pin for SPI communication
        :param dc_pin: data/command pin for SPI communication
        :param reset_pin: device reset pin
        :param busy_pin: device busy/wait pin
        :param h_flip: enable horizontal display flip, default: False
        :param v_flip: enable vertical display flip, default: False
        :param speed: refresh speed, one of NORMAL, MEDIUM or FAST, default: NORMAL
                      faster speeds give a darker red

        """
        self._spi_bus = spi_bus
        self._i2c_bus = i2c_bus
        self.eeprom = eeprom.read_eeprom(i2c_bus=i2c_bus)

        # Check for supported display variant and select the correct resolution
        if resolution is None:
            resolution = _RESOLUTION_2_13_INCH

        if resolution not in _RESOLUTION:
            raise ValueError(f"Resolution {resolution[0]}x{resolution[1]} not supported!")

        self.resolution = resolution
        self.width, self.height = resolution
        self.WIDTH, self.HEIGHT = resolution
        self.border_colour = WHITE
        self.cols, self.rows, self.rotation, self.offset_x, self.offset_y, self.resolution_setting = _RESOLUTION[resolution]

        if colour not in ("red/yellow"):
            raise ValueError(f"Colour {colour} is not supported!")

        if speed not in (self.NORMAL, self.MEDIUM, self.FAST):
            raise ValueError(f"Speed {speed} is not supported!")

        self.colour = colour
        self.lut = colour

        self.buf = numpy.zeros((self.rows, self.cols), dtype=numpy.uint8)
        self.overscan = numpy.zeros((6, self.cols), dtype=numpy.uint8)

        self.dc_pin = dc_pin
        self.reset_pin = reset_pin
        self.busy_pin = busy_pin
        self.cs_pin = cs_pin
        try:
            self.cs_channel = [8, 7].index(cs_pin)
        except ValueError:
            self.cs_channel = 0
        self.h_flip = h_flip
        self.v_flip = v_flip
        self.speed = speed

        self._gpio = gpio
        self._gpio_setup = False
        self.region = None

        self._luts = None

    def _palette_blend(self, saturation, dtype="uint8"):
        saturation = float(saturation)
        palette = []
        for i in range(4):
            rs, gs, bs = [c * saturation for c in self.SATURATED_PALETTE[i]]
            rd, gd, bd = [c * (1.0 - saturation) for c in self.DESATURATED_PALETTE[i]]
            if dtype == "uint8":
                palette += [int(rs + rd), int(gs + gd), int(bs + bd)]
            if dtype == "uint24":
                palette += [(int(rs + rd) << 16) | (int(gs + gd) << 8) | int(bs + bd)]
        return palette

    def setup(self):
        """Set up Inky GPIO and reset display."""
        if not self._gpio_setup:
            if self._gpio is None:
                gpiochip = gpiodevice.find_chip_by_platform()
                gpiodevice.friendly_errors = True
                if gpiodevice.check_pins_available(gpiochip, {
                        "Chip Select": self.cs_pin,
                        "Data/Command": self.dc_pin,
                        "Reset": self.reset_pin,
                        "Busy": self.busy_pin
                }):
                    self.cs_pin = gpiochip.line_offset_from_id(self.cs_pin)
                    self.dc_pin = gpiochip.line_offset_from_id(self.dc_pin)
                    self.reset_pin = gpiochip.line_offset_from_id(self.reset_pin)
                    self.busy_pin = gpiochip.line_offset_from_id(self.busy_pin)
                    self._gpio = gpiochip.request_lines(consumer="inky", config={
                        self.cs_pin: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE, bias=Bias.DISABLED),
                        self.dc_pin: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.INACTIVE, bias=Bias.DISABLED),
                        self.reset_pin: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE, bias=Bias.DISABLED),
                        self.busy_pin: gpiod.LineSettings(direction=Direction.INPUT, bias=Bias.PULL_UP)
                    })

            if self._spi_bus is None:
                import spidev
                self._spi_bus = spidev.SpiDev()

            self._spi_bus.open(0, self.cs_channel)
            self._spi_bus.max_speed_hz = 10000000

            self._gpio_setup = True

        self._gpio.set_value(self.reset_pin, Value.INACTIVE)
        time.sleep(0.03)
        self._gpio.set_value(self.reset_pin, Value.ACTIVE)
        time.sleep(0.03)

        self._busy_wait(0.3)

        self._send_command(0x4D, [0x78])
        self._send_command(JD79661_PSR, [0x0F, 0x29])
        self._send_command(JD79661_PWR, [0x07, 0x00])
        self._send_command(JD79661_POFS, [0x10, 0x54, 0x44])
        self._send_command(JD79661_BTST_P, [0x0F, 0x0A, 0x2F, 0x25, 0x22, 0x2E, 0x21])
        self._send_command(JD79661_CDI, [(self.border_colour << 5) | 0x17])
        self._send_command(JD79661_TCON, [0x02, 0x02])
        self._send_command(JD79661_TRES, [X_ADDR_START_H, X_ADDR_START_L, Y_ADDR_START_H, Y_ADDR_START_L])
        self._send_command(0xE7, [0x1C])
        self._send_command(JD79661_PWS, [0x22])
        self._send_command(0xB6, [0x6F])
        self._send_command(0xB4, [0xD0])
        self._send_command(0xE9, [0x01])
        self._send_command(JD79661_PLL, [self.speed])

    def _busy_wait(self, timeout=40.0):
        """Wait for busy/wait pin."""
        # If the busy_pin is *high* (pulled up by host)
        # then assume we're not getting a signal from inky
        # and wait the timeout period to be safe.
        if self._gpio.get_value(self.busy_pin) == Value.ACTIVE:
            time.sleep(timeout)
            return

        t_start = time.monotonic()
        while self._gpio.get_value(self.busy_pin) != Value.ACTIVE:
            time.sleep(0.1)
            if time.monotonic() - t_start > timeout:
                warnings.warn(f"Busy Wait: Timed out after {timeout:0.2f}s", stacklevel=2)
                return

    def _update(self, buf, window=None):
        """Update display.

        Dispatches display update to correct driver.

        """
        self.setup()

        if window is not None:
            # leave the border floating so it doesn't refresh with the window
            self._send_command(JD79661_CDI, [JD79661_CDI_BORDER_FLOAT])
            self._send_command(JD79661_PTLW, window)

        self._send_command(JD79661_DTM, buf)
        self._send_command(JD79661_PON)
        self._busy_wait()
        self._send_command(JD79661_DRF, [0x00])
        self._busy_wait()
        self._send_command(JD79661_POF, [0x00])
        self._busy_wait()

        if window is not None:
            self._send_command(JD79661_PTLW, [0x00] * 8 + [JD79661_PTLW_DISABLE])

        self._send_command(JD79661_DSLP, [0xA5])

    def _update_region(self, panel):
        r0, r1, c0, c1 = self._region_bounds()

        # window columns snap to 4
        c0, c1 = c0 & ~3, c1 | 3

        self._update(_pack(panel[r0:r1 + 1, c0:c1 + 1]), _be16(c0) + _be16(c1) + _be16(r0) + _be16(r1) + [JD79661_PTLW_ENABLE])

    def _transform(self, buf):
        if self.v_flip:
            buf = numpy.fliplr(buf)

        if self.h_flip:
            buf = numpy.flipud(buf)

        if self.rotation:
            buf = numpy.rot90(buf, self.rotation // 90)

        return numpy.rot90(buf, -1)

    def _region_bounds(self):
        x, y, w, h = self.region
        mask = numpy.zeros((len(self.overscan) + self.rows, self.cols), dtype=bool)
        mask[len(self.overscan) + y:len(self.overscan) + y + h, x:x + w] = True
        mask = self._transform(mask)
        rows = numpy.flatnonzero(mask.any(axis=1))
        cols = numpy.flatnonzero(mask.any(axis=0))
        return int(rows[0]), int(rows[-1]), int(cols[0]), int(cols[-1])

    def set_region(self, x, y, w, h):
        """Set a region for partial refresh.

        :param x: x position on display
        :param y: y position on display
        :param w: width of region
        :param h: height of region

        """
        self.region = _check_region(x, y, w, h, self.width, self.height)

    def reset_region(self):
        """Clear the partial refresh region."""
        self.region = None

    def set_pixel(self, x, y, v):
        """Set a single pixel.

        :param x: x position on display
        :param y: y position on display
        :param v: colour to set

        """

        if v in (WHITE, BLACK, RED, YELLOW):
            self.buf[y][x] = v

    def show(self, busy_wait=True):
        """Show buffer on display.

        :param busy_wait: If True, wait for display update to finish before returning.

        """
        panel = self._transform(numpy.vstack((self.overscan, self.buf)))

        if self.region is not None:
            self._update_region(panel)
            return

        self._update(_pack(panel))

    def set_border(self, colour):
        """Set the border colour."""
        if colour in (BLACK, WHITE, RED, YELLOW):
            self.border_colour = colour

    def set_image(self, image, saturation=0.5):
        """Copy an image to the display.

        :param image: PIL image to copy, must be 250x122
        :param saturation: Saturation for quantization palette - higher value results in a more saturated image

        """
        if not image.size == (self.width, self.height):
            raise ValueError(f"Image must be ({self.width}x{self.height}) pixels!")

        dither = Image.Dither.FLOYDSTEINBERG

        # Image size doesn't matter since it's just the palette we're using
        palette_image = Image.new("P", (1, 1))

        if image.mode == "P":
            # Create a pure colour palette from DESATURATED_PALETTE
            palette = numpy.array(DESATURATED_PALETTE, dtype=numpy.uint8).flatten().tobytes()
            palette_image.putpalette(palette)

            # Assume that palette mode images with an unset palette use the
            # default colour order and "DESATURATED_PALETTE" pure colours
            if not image.palette.colors:
                image.putpalette(palette)

            # Assume that palette mode images with exactly four colours use
            # all the correct colours, but not exactly in the right order.
            if len(image.palette.colors) == 4:
                dither = Image.Dither.NONE
        else:
            # All other image should be quantized and dithered
            palette = self._palette_blend(saturation)
            palette_image.putpalette(palette)

        image = image.convert("RGB").quantize(4, palette=palette_image, dither=dither)

        self.buf = numpy.array(image, dtype=numpy.uint8).reshape((self.rows, self.cols))

    def _spi_write(self, dc, values):
        """Write values over SPI.

        :param dc: whether to write as data or command
        :param values: list of values to write

        """
        self._gpio.set_value(self.cs_pin, Value.INACTIVE)
        self._gpio.set_value(self.dc_pin, Value.ACTIVE if dc else Value.INACTIVE)

        if isinstance(values, str):
            values = [ord(c) for c in values]

        try:
            self._spi_bus.xfer3(values)
        except AttributeError:
            for x in range(((len(values) - 1) // _SPI_CHUNK_SIZE) + 1):
                offset = x * _SPI_CHUNK_SIZE
                self._spi_bus.xfer(values[offset:offset + _SPI_CHUNK_SIZE])

        self._gpio.set_value(self.cs_pin, Value.ACTIVE)

    def _send_command(self, command, data=None):
        """Send command over SPI.
        :param command: command byte
        :param data: optional list of values
        """

        self._gpio.set_value(self.cs_pin, Value.INACTIVE)
        self._gpio.set_value(self.dc_pin, Value.INACTIVE)
        self._spi_bus.xfer3([command])

        if data is not None:
            self._gpio.set_value(self.dc_pin, Value.ACTIVE)
            self._spi_bus.xfer3(data)

        self._gpio.set_value(self.cs_pin, Value.ACTIVE)
        self._gpio.set_value(self.dc_pin, Value.INACTIVE)
