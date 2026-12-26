"""Shipping prices, in euro cents."""

from dataclasses import dataclass
from math import ceil

BASE_CENTS = 400
CENTS_PER_KG = 250
CUBIC_CM_PER_KG = 5000


@dataclass(frozen=True)
class Parcel:
    length_cm: int
    width_cm: int
    height_cm: int
    weight_kg: float


def billable_kg(parcel: Parcel) -> int:
    """Carriers charge for weight or volume, whichever is more, per started kilogram."""
    volume = parcel.length_cm * parcel.width_cm * parcel.height_cm
    return ceil(max(parcel.weight_kg, volume / CUBIC_CM_PER_KG))


def price_cents(parcel: Parcel) -> int:
    return BASE_CENTS + billable_kg(parcel) * CENTS_PER_KG
