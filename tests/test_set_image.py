"""Set image tests for Inky."""
import importlib

import pytest


@pytest.mark.parametrize('resolution', [(800, 480), (600, 448), (400, 300), (212, 104), (250, 122)])
def test_inky_set_image(GPIO, spidev, smbus2, resolution):
    from PIL import Image

    from inky.inky import Inky

    phat = Inky(resolution)

    width, height = phat.resolution

    image = Image.new("P", (width, height))

    for x in range(width):
        image.putpixel((x, 0), x % 3)

    assert image.size == (width, height)

    phat.set_image(image)
    phat.set_pixel(0, 0, 2)

    data = [x % 3 for x in range(width)]
    data[0] = 2

    assert phat.buf.flatten().tolist()[0:width] == data


@pytest.mark.parametrize('driver, kwargs, set_image_kwargs', [
    ('inky', {'colour': 'red'}, {}),
    ('inky_ssd1608', {'colour': 'red'}, {}),
    ('inky_ssd1683', {'colour': 'red'}, {}),
    ('inky_uc8159', {}, {'saturation': 0.0}),
    ('inky_ac073tc1a', {}, {'saturation': 0.0}),
])
def test_set_image_converts_rgb(GPIO, spidev, smbus2, driver, kwargs, set_image_kwargs):
    """Test that an RGB image is converted to the display palette."""
    from PIL import Image

    display = importlib.import_module(f'inky.{driver}').Inky(**kwargs)
    display.set_image(Image.new("RGB", display.resolution, (255, 0, 0)), **set_image_kwargs)

    width, height = display.resolution
    assert (display.buf == display.RED).sum() == width * height


def test_mock_impression_set_image_converts_rgb(GPIO, spidev, smbus2, tkinter):
    """Test that the simulator converts an RGB image to the display palette."""
    from PIL import Image

    from inky.mock import InkyMockImpression

    display = InkyMockImpression()
    display.set_image(Image.new("RGB", display.resolution, (255, 0, 0)), saturation=0.0)

    assert (display.buf == display.RED).all()
