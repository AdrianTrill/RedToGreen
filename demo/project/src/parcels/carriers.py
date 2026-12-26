"""Which carriers deliver where."""

CARRIERS = {
    "BG": {"econt", "speedy"},
    "RO": {"fan", "sameday"},
}


def carriers_for(country: str) -> set[str]:
    return CARRIERS.get(country.upper(), set())
