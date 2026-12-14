#!/usr/bin/env python3

from PIL import Image, ImageDraw

from inky.auto import auto

print("""Inky wHAT: Partial refresh

Draws the whole display, then refreshes one square with set_region().
""")

inky_display = auto(ask_user=True, verbose=True)

if not hasattr(inky_display, "set_region"):
    raise SystemExit("This example needs an Inky wHAT with a red/yellow display!")

# Fill the whole display and refresh it
image = Image.new("P", (inky_display.width, inky_display.height), inky_display.WHITE)
draw = ImageDraw.Draw(image)
inky_display.set_image(image)
inky_display.show()

# Draw a red square, then refresh only that area
draw.rectangle((150, 100, 249, 199), fill=inky_display.RED)
inky_display.set_image(image)
inky_display.set_region(150, 100, 100, 100)
inky_display.show()
