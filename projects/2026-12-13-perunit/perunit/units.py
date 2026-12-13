"""Unit vocabulary: surface forms -> canonical unit, dimension and factor to the base unit.

Base units: grams (mass), millilitres (volume), items (count).
"""
from __future__ import annotations

import re

# canonical -> (dimension, factor to base unit)
CANONICAL: dict[str, tuple[str, float]] = {
    # mass
    "mg": ("mass", 0.001),
    "g": ("mass", 1.0),
    "kg": ("mass", 1000.0),
    "oz": ("mass", 28.349523125),  # ambiguous: may be a fluid ounce in context
    "lb": ("mass", 453.59237),
    # volume
    "floz": ("volume", 29.5735295625),
    "ml": ("volume", 1.0),
    "cl": ("volume", 10.0),
    "dl": ("volume", 100.0),
    "l": ("volume", 1000.0),
    "qt": ("volume", 946.352946),
    "pt": ("volume", 473.176473),
    "gal": ("volume", 3785.411784),
    # potency (never a package size)
    "mcg": ("strength", 0.0),
    "iu": ("strength", 0.0),
    # counted items
    "ct": ("count", 1.0),
    "tablet": ("count", 1.0),
    "capsule": ("count", 1.0),
    "roll": ("count", 1.0),
    "bag": ("count", 1.0),
    "pod": ("count", 1.0),
    "sheet": ("count", 1.0),
    "wipe": ("count", 1.0),
    "bar": ("count", 1.0),
    "can": ("count", 1.0),
    "bottle": ("count", 1.0),
    "egg": ("count", 1.0),
    "battery": ("count", 1.0),
    "piece": ("count", 1.0),
    # multipliers
    "pack": ("pack", 1.0),
    "x": ("mult", 1.0),
    "%": ("pct", 0.0),
}

FLOZ_PER_OZ_MASS = CANONICAL["floz"][1]

# surface form regex -> canonical. Longer / more specific forms first.
_SURFACE: list[tuple[str, str]] = [
    (r"fl\.?\s?oz\.?|fluid\s+ounces?", "floz"),
    (r"oz\.?|ounces?", "oz"),
    (r"lbs?\.?|pounds?", "lb"),
    (r"kgs?|kilos?|kilograms?", "kg"),
    (r"mg|milligrams?", "mg"),
    (r"mcg|µg", "mcg"),
    (r"iu", "iu"),
    (r"g|gr|grams?|gms?", "g"),
    (r"ml|millilitres?|milliliters?", "ml"),
    (r"cl", "cl"),
    (r"dl", "dl"),
    (r"l|ltrs?|litres?|liters?", "l"),
    (r"gal\.?|gallons?", "gal"),
    (r"qt\.?|quarts?", "qt"),
    (r"pt\.?|pints?", "pt"),
    (r"ct\.?|count", "ct"),
    (r"tablets?|tabs", "tablet"),
    (r"capsules?|caps|softgels?", "capsule"),
    (r"rolls?", "roll"),
    (r"bags?", "bag"),
    (r"pods?|pacs", "pod"),
    (r"sheets?", "sheet"),
    (r"wipes?", "wipe"),
    (r"bars?", "bar"),
    (r"cans?", "can"),
    (r"bottles?", "bottle"),
    (r"eggs?", "egg"),
    (r"batteries|battery", "battery"),
    (r"pcs\.?|pieces?|pc", "piece"),
    (r"multipack|packs?|pk", "pack"),
    (r"x|×", "x"),
    (r"%", "%"),
]

UNIT_ALTERNATION = "|".join(f"(?:{pat})" for pat, _ in _SURFACE)
_SURFACE_COMPILED = [(re.compile(rf"^(?:{pat})$", re.IGNORECASE), canon) for pat, canon in _SURFACE]


def canonical_unit(surface: str) -> str | None:
    s = surface.strip()
    for rx, canon in _SURFACE_COMPILED:
        if rx.match(s):
            return canon
    return None


def dimension(canon: str | None) -> str:
    if canon is None:
        return "none"
    return CANONICAL[canon][0]


def factor(canon: str) -> float:
    return CANONICAL[canon][1]
