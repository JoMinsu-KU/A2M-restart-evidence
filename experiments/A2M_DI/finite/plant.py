"""Procedural discrete instrument and independent qualification monitor.

This module has no imports from the public predictor or policy code.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class DiscretePlant:
    family: str
    base: str
    variant: int
    state: int
    misconnected: bool
    orientation: int

    @classmethod
    def initialize(cls, family, base, variant):
        # V7 retains several nuisance mechanisms but the same action. Native
        # contact/flow are evaluated separately from this construction.
        state = int(variant in (0, 2, 4, 6, 7))
        return cls(family, base, variant, state, variant in (2, 3, 4, 5),
                   int(base[-2:], 16) % 2)

    def target_bin(self):
        offset = int(self.base[-4:], 16) % 3 - 1
        if self.family == "F3":
            return offset + (2 if self.state else 31)
        if self.family == "F2":
            return offset + (16 if self.state else 4)
        return offset + (20 if self.state else 4)

    def measure(self, query):
        if query == "inspect":
            return self.orientation
        if query == "challenge":
            observed = 1 if self.state else -1
            return -observed if self.orientation else observed
        if query == "local" or query == "read" and not self.misconnected:
            return self.target_bin()
        if query != "read":
            raise ValueError("unregistered instrument")
        shift = int(self.base[-4:], 16) % 3 - 1
        if self.family == "F1":
            neighbor = 20 + shift
            return neighbor
        if self.family == "F2":
            branch_b = (4 if self.state else 16) + shift
            return self.target_bin() + branch_b
        return 0  # normalized actuator-pressure deviation, not workpiece displacement

    def qualify(self):
        actual = self.target_bin()
        return actual < 13 if self.family == "F3" else actual > (10 if self.family == "F2" else 12)
