"""A search button must blend with the visible, scrolled pixels, not a dark rectangular backing."""
import unittest

import tests  # make the application's modules importable
from PIL import Image
import ui


class SearchBackdrop(unittest.TestCase):
    def test_artwork_is_clipped_to_both_picture_and_canvas_viewport(self):
        image = Image.new("RGB", (36, 34))
        for y in range(image.height):
            for x in range(image.width):
                image.putpixel((x, y), (x + 25, y + 38, 190))
        base = ui.floating_backdrop((18, 12, 44, 44), image, (5, -12), (9, 0, 60, 35))
        self.assertEqual(base.getpixel((0, 0)), image.getpixel((13, 24)))
        self.assertEqual(base.getpixel((22, 9)), image.getpixel((35, 33)))
        dark = Image.new("RGB", (1, 1), ui.BG).getpixel((0, 0))
        for point in ((23, 9), (0, 10), (43, 0), (0, 43)):
            self.assertEqual(base.getpixel(point), dark)

    def test_round_button_never_replaces_outside_corners(self):
        base = Image.new("RGB", (44, 44), "#406491")
        for hover in (False, True):
            with self.subTest(hover=hover):
                button = ui.render_round_button(base, "search", hover)
                for point in ((0, 0), (43, 0), (0, 43), (43, 43)):
                    self.assertEqual(button.getpixel(point), base.getpixel(point))
                self.assertNotEqual(button.getpixel((22, 14)), base.getpixel((22, 14)))

    def test_scrolled_tk_banner_supplies_actual_pixels_to_the_floating_button(self):
        import tkinter as tk
        from app import Zono

        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("no desktop display")
        self.addCleanup(root.destroy)
        root.geometry("480x360+0+0")
        subject = object.__new__(Zono)
        subject.main = tk.Frame(root)
        subject.main.pack(fill="both", expand=True)
        subject.canvas = tk.Canvas(subject.main, highlightthickness=0, yscrollincrement=1)
        subject.canvas.place(x=13, y=12, width=420, height=280)
        container = tk.Frame(subject.canvas, width=420, height=600)
        container.pack_propagate(False)
        subject.viewport = subject.canvas.create_window(0, 0, window=container, anchor="nw")
        subject.hero_canvas = tk.Canvas(container, borderwidth=0, highlightthickness=0)
        subject.hero_canvas.place(x=11, y=8, width=400, height=160)
        art = Image.new("RGB", (400, 160))
        for y in range(160):
            art.paste((50, y, 190), (0, y, 400, y + 1))
        subject.hero_canvas.visible_bg, subject.hero_canvas.look_token = art, 7
        subject.canvas.configure(scrollregion=(0, 0, 420, 600))
        root.update()
        for displacement in (0, 40, 100):
            subject.canvas.yview_moveto(displacement / 600)
            root.update()
            # First pixel of the magnifier's background is at (350, 22) in main-area coordinates.
            geometry = subject.backdrop_geometry()
            actual = subject.backdrop_under(350, 22, 44, 44, geometry)
            image_row = 22 - (12 + 8 - displacement)
            self.assertEqual(actual.getpixel((0, 0)), (50, image_row, 190))
            self.assertEqual(ui.render_round_button(actual, "search").getpixel((0, 0)), (50, image_row, 190))
