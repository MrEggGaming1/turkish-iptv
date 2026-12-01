"""Layout and progress maths for the start-up screen (no Qt, so it can be tested anywhere).

It mirrors pi/plymouth/xtream-tv/xtream-tv.script on purpose: the Pi's boot screen and the app's start-up screen use
the same picture at the same place, so the hand-over from one to the other doesn't visibly change."""

BG = (3, 1, 10)             # background colour (the boot screen's 0.010, 0.005, 0.040)
TEXT = (204, 212, 235)      # status text colour
BAR_TOP, BAR_BOTTOM = (255, 90, 120), (215, 15, 60)
TRACK_ALPHA = 40
START = 0.90                # the boot screen's bar is around here when it hands over
CAP = 0.985                 # the bar never reaches the end by itself


def layout(sw, sh, logo_w=1100, logo_h=1001):
    """Where everything goes on a screen of sw x sh pixels. Rectangles are (x, y, w, h)."""
    lh = int(sh * 0.78)
    lw = int(logo_w * lh / logo_h) if logo_h else 0
    if lw > sw * 0.96 and lw:  # narrow / tall screens: shrink the logo to fit the width instead of cropping it
        k = sw * 0.96 / lw
        lw, lh = int(lw * k), int(lh * k)
    lx, ly = (sw - lw) // 2, int(sh * 0.02)
    bw, bh = int(sw * 0.32), max(6, int(sh * 0.009))
    bx, by = (sw - bw) // 2, ly + lh + int(sh * 0.025)
    return {
        "logo": (lx, ly, lw, lh),
        "bar": (bx, by, bw, bh),
        "text_y": by + bh + int(sh * 0.022),
        "font_px": max(12, int(sh / 56)),
    }


class Progress:
    """The bar: eases toward a target that creeps forward by itself and jumps ahead as start-up steps finish."""

    def __init__(self, start=START):
        self.shown = start
        self.target = min(CAP, start + 0.03)

    def at_least(self, value):
        self.target = min(CAP, max(self.target, value))

    def tick(self):
        if self.target < CAP:
            self.target = min(CAP, self.target + 0.0006)
        self.shown += (self.target - self.shown) * 0.08
        return self.shown

    def state(self):
        return {"shown": self.shown, "target": self.target}

    def restore(self, state):
        self.shown = max(self.shown, float(state.get("shown", self.shown)))
        self.target = max(self.target, float(state.get("target", self.target)))
