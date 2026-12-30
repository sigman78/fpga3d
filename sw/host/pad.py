"""A gamepad: the sticks and buttons of whichever is connected, also of one that comes later or goes away.

SDL knows how the common ones are laid out, so A is the lower button and the left stick is the left stick on all of them. What it does not
know as a gamepad is left alone: the pointer of a remote desktop, for one, says that it is a joystick.
"""

import collections
import math
import os

# The picture is on another monitor than the window: the pad works whichever window has the focus. SDL reads this in pygame.init(), and not later.
os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")

DEAD, FULL = 0.18, 0.95              # a stick this near its middle is at rest; and from here on it is all the way out, since many do not get to 1
FULL_SCALE = 32767

Held = collections.namedtuple("Held", "right forward left up lift fast", defaults=(0.0, 0.0, 0.0, 0.0, 0, False))
Held.__doc__ = """What is held now. `right` and `forward`: the left stick; `left` and `up`: where to turn, the right stick; each from -1 to 1.
`lift`: 1 with A, -1 with B. `fast`: the right trigger."""


def stick(x, y, power=1):
    """What a stick at x, y (each -1 to 1) asks for: nothing near the middle, then from 0 up to 1, in the direction it points to.
    `power`: above 1, small movements are finer."""
    length = math.hypot(x, y)
    if length <= DEAD:
        return 0.0, 0.0
    wanted = min((length - DEAD) / (FULL - DEAD), 1.0) ** power
    return x / length * wanted, y / length * wanted


class Pad:
    """The first gamepad there is. Make it before the window's events are read; `event` wants to see all of them."""

    def __init__(self):
        import pygame
        from pygame._sdl2 import controller

        self.pygame, self.controller, self.device = pygame, controller, None
        controller.init()
        self._choose()

    @property
    def name(self):
        return self.device.name if self.device else None

    def _choose(self):
        if self.device and self.device.attached():
            return
        self.device = None
        for n in range(self.controller.get_count()):
            if self.controller.is_controller(n):
                self.device = self.controller.Controller(n)
                return

    def event(self, event):
        """The button that this event is the press of, as pygame.CONTROLLER_BUTTON_...; None if it is something else."""
        if event.type in (self.pygame.CONTROLLERDEVICEADDED, self.pygame.CONTROLLERDEVICEREMOVED):
            self._choose()
        return event.button if event.type == self.pygame.CONTROLLERBUTTONDOWN else None

    def held(self):
        if not self.device:
            return Held()
        pygame = self.pygame
        axis = lambda n: self.device.get_axis(n) / FULL_SCALE  # noqa: E731
        button = lambda n: int(self.device.get_button(n))  # noqa: E731
        right, back = stick(axis(pygame.CONTROLLER_AXIS_LEFTX), axis(pygame.CONTROLLER_AXIS_LEFTY))
        aside, down = stick(axis(pygame.CONTROLLER_AXIS_RIGHTX), axis(pygame.CONTROLLER_AXIS_RIGHTY), power=2)
        return Held(right, -back, -aside, -down, button(pygame.CONTROLLER_BUTTON_A) - button(pygame.CONTROLLER_BUTTON_B),
                    axis(pygame.CONTROLLER_AXIS_TRIGGERRIGHT) > 0.5)
