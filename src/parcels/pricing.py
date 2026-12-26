"""Shipping prices, in euro cents."""

from dataclasses import dataclass
from math import ceil
import os

BASE_CENTS = 400
CENTS_PER_KG = 250
CUBIC_CM_PER_KG = 5000
FREE_FROM_CENTS = 10000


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


def is_free( parcel: Parcel, order_cents: int ) -> bool:
    """Large orders ship for free, unless the parcel is heavy."""
    return order_cents >= FREE_FROM_CENTS and billable_kg(parcel)<=10
