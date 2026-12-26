from parcels.pricing import Parcel, billable_kg, is_free, price_cents


def test_every_started_kilogram_counts():
    assert billable_kg(Parcel(10, 10, 10, weight_kg=1.2)) == 2


def test_large_light_parcels_are_charged_by_volume():
    assert billable_kg(Parcel(50, 40, 30, weight_kg=2)) == 12


def test_price_has_a_base_and_a_weight_part():
    assert price_cents(Parcel(10, 10, 10, weight_kg=3)) == 1150


def test_large_orders_ship_for_free_unless_heavy():
    assert is_free(Parcel(10, 10, 10, weight_kg=3), order_cents=12000)
    assert not is_free(Parcel(10, 10, 10, weight_kg=30), order_cents=12000)
