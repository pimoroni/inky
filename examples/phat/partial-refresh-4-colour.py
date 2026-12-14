#!/usr/bin/env python3

from PIL import Image, ImageDraw

from inky.auto import auto

print("""Inky pHAT: Partial refresh

Draws the whole display, then refreshes one square with set_region().
""")

inky_display = auto(ask_user=True, verbose=True)

if not hasattr(inky_display, "set_region"):
    raise SystemExit("This example needs an Inky pHAT with a red/yellow display!")

# Fill the whole display and refresh it
image = Image.new("P", (inky_display.width, inky_display.height), inky_display.WHITE)
draw = ImageDraw.Draw(image)
inky_display.set_image(image)
inky_display.show()

# Draw a red square, then refresh only that area
draw.rectangle((100, 36, 149, 85), fill=inky_display.RED)
inky_display.set_image(image)
# The pHAT refreshes in 4-pixel steps from top to bottom, so this refreshes rows 34 to 85
inky_display.set_region(100, 36, 50, 50)
# Black outside the region slowly fades, so do a full refresh at least every 15 partials
inky_display.show()
