"""Tournament names: which surface each tour event is played on, and how people write the names.

Without this, ``--tournament Wimbledon`` alone was forecast as a hard-court match.
Surfaces are the most recent ones on record for each ATP tour event.
"""

from __future__ import annotations

import re
import unicodedata

_EVENTS_BY_SURFACE = {
    "Hard": """
        acapulco | adelaide | adelaide 1 | adelaide 2 | almaty | antalya | antwerp | astana
        | athens | athens olympics | atlanta | atlanta olympics | auckland | australian open
        | bangkok | basel | beijing | beijing olympics | belgrade | bogota | bordeaux |
        boston | brighton | brisbane | brussels | buzios | canada masters | chengdu |
        chennai | cincinnati masters | cologne 1 | cologne 2 | copenhagen | dallas | delray
        beach | doha | dubai | durban | florence | gijon | grand slam cup | great ocean road
        open | guaruja | hangzhou | hong kong | indian wells masters | indianapolis |
        jakarta | johannesburg | kuala lumpur | kuala lumpur 1 | kuala lumpur 2 | las vegas
        | london | long island | los angeles | los cabos | lyon | marseille | masters cup |
        melbourne | memphis | metz | miami masters | montpellier | moscow | mumbai | murray
        river open | naples | new delhi | new haven | new york | next gen finals | nextgen
        finals | nur sultan | oahu | osaka | paris masters | philadelphia | pune | rio
        olympics | rotterdam | san diego | san francisco | san jose | schenectady |
        scottsdale | seoul | shanghai | shanghai masters | shenzhen | singapore | sofia | st
        petersburg | stockholm | stuttgart masters | sun city | sydney | sydney indoor |
        sydney olympics | sydney outdoor | tashkent | tel aviv | tokyo | tokyo olympics |
        tokyo outdoor | toulouse | tour finals | united cup | us open | valencia | vienna |
        washington | wellington | winston salem | zagreb | zhuhai
    """,
    "Clay": """
        amersfoort | amsterdam | atp rio de janeiro | banja luka | barcelona | barcelona
        olympics | bastad | belgrade 2 | bermuda | birmingham | bologna | bournemouth |
        bucharest | budapest | buenos aires | cagliari | casablanca | charlotte | cologne |
        coral springs | cordoba | costa do sauipe | dusseldorf | estoril | geneva | genova |
        gstaad | hamburg | hamburg masters | hilversum | houston | istanbul | kitzbuhel |
        maceio | madrid | madrid masters | marbella | marrakech | merano | mexico city |
        monte carlo masters | montevideo | munich | nice | oporto | orlando | palermo |
        paris olympics | parma | pinehurst | poertschach | prague | quito | rio de janeiro |
        roland garros | rome masters | san marino | santiago | sao paulo | sardinia | sopot
        | st poelten | stuttgart outdoor | tampa | umag | vina del mar | warsaw
    """,
    "Grass": """
        eastbourne | halle | london olympics | mallorca | manchester | newport | nottingham
        | queen s club | rosmalen | s hertogenbosch | stuttgart | wimbledon
    """,
    "Carpet": """
        berlin | bolzano | brasilia | chicago | essen masters | ho chi minh city | milan |
        ostrava | split | stockholm masters | stuttgart indoor | taipei | tokyo indoor |
        zaragoza
    """,
}
TOURNEY_SURFACE: dict[str, str] = {
    " ".join(name.split()): surface
    for surface, names in _EVENTS_BY_SURFACE.items()
    for name in names.split("|")
}
SLAMS = frozenset({"australian open", "roland garros", "wimbledon", "us open"})
_ALIASES = {
    "atp finals": "tour finals",
    "atp next gen finals": "next gen finals",
    "canadian open": "canada masters",
    "den bosch": "s hertogenbosch",
    "french open": "roland garros",
    "internazionali bnl d italia": "rome masters",
    "italian open": "rome masters",
    "madrid": "madrid masters",  # not the 1990s Madrid event
    "montreal": "canada masters",
    "next gen atp finals": "next gen finals",
    "nitto atp finals": "tour finals",
    "paris bercy": "paris masters",
    "queen s": "queen s club",
    "queens": "queen s club",
    "queens club": "queen s club",
    "rio": "rio de janeiro",
    "shanghai": "shanghai masters",  # not the 1996-2004 Shanghai event
    "toronto": "canada masters",
    "u s open": "us open",
}
_EXTRA_WORDS = (
    " championships",
    " international",
    " masters",
    " open",
    " atp",
    " 1000",
    " 500",
    " 250",
)


def normalize(text: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain.lower()).split())


def canonical_name(tournament: str | None) -> str | None:
    """Return the name the model knows for ``tournament``, or ``None`` if it is not a known event."""
    name = normalize(tournament or "")
    while name:
        for option in (_ALIASES.get(name, name), f"{name} masters"):
            if option in TOURNEY_SURFACE:
                return option
        shorter = next((name[: -len(w)] for w in _EXTRA_WORDS if name.endswith(w)), None)
        if shorter is None:
            return None
        name = shorter.strip()
    return None


def is_slam(tournament: str | None) -> bool:
    return canonical_name(tournament) in SLAMS


def surface_for(tournament: str | None, tier: str = "tour") -> str:
    """Surface to use when none was given. Refuses to guess for an event it does not know."""
    if not (tournament or "").strip():
        return "Hard"
    name = canonical_name(tournament)
    if tier.strip().lower() == "challenger" and name not in SLAMS:
        name = None  # a Challenger in the same city may use another surface
    if name is None:
        raise ValueError(
            f"unknown surface for tournament {tournament!r} ({tier}); "
            "add --surface hard, clay or grass (surface=... in Python)"
        )
    return TOURNEY_SURFACE[name]
