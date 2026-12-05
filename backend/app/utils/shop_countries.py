"""The countries the Shopping list can shop in, and which country a shop's address is for."""

import re

# ISO 3166-1 alpha-2 code -> English name, for the search prompt.
SHOP_COUNTRIES = {
    "AE": "United Arab Emirates",
    "SA": "Saudi Arabia",
    "QA": "Qatar",
    "KW": "Kuwait",
    "BH": "Bahrain",
    "OM": "Oman",
    "GB": "United Kingdom",
    "IE": "Ireland",
    "US": "United States",
    "CA": "Canada",
    "AU": "Australia",
    "NZ": "New Zealand",
    "FR": "France",
    "DE": "Germany",
    "IT": "Italy",
    "ES": "Spain",
    "NL": "Netherlands",
    "IN": "India",
    "SG": "Singapore",
    "JP": "Japan",
}
# Address spellings that differ from the code.
ALIASES = {"UK": "GB"}
# A subdomain or path part naming a country: "ae", "en-ae", "en_gb", "ae-en".
PART = re.compile(r"^[a-z]{2}(?:[-_][a-z]{2})?$")


def code_for(country: str) -> str | None:
    """The code for a code or an English country name, or None."""
    value = country.strip()
    code = ALIASES.get(value.upper(), value.upper())
    if code in SHOP_COUNTRIES:
        return code
    return next((c for c, name in SHOP_COUNTRIES.items() if name.lower() == value.lower()), None)


def _country(piece: str) -> str | None:
    return code_for(piece) if len(piece) == 2 else None


def url_country(url: str) -> str | None:
    """The country a shop's address says it is for (its domain ending, a country subdomain or
    first path part such as /ae/ or /en-gb/), or None when it does not say."""
    host, _, path = url.split("://", 1)[-1].partition("/")
    labels = host.split(":")[0].lower().split(".")
    if len(labels) >= 2 and (found := _country(labels[-1])):
        return found
    parts = [labels[0]] if len(labels) >= 3 else []
    parts.append(path.split("/", 1)[0].split("?", 1)[0].lower())
    for part in parts:
        if PART.match(part):
            for piece in re.split(r"[-_]", part):
                if found := _country(piece):
                    return found
    return None
