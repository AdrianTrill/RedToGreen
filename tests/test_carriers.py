from parcels.carriers import carriers_for


def test_country_codes_ignore_case():
    assert carriers_for("ro") == {"fan", "sameday"}


def test_unknown_countries_have_no_carriers():
    assert carriers_for("XX") == set()


def test_fan_is_the_first_carrier_for_romania():
    assert next(iter(carriers_for("RO"))) == "fan"
