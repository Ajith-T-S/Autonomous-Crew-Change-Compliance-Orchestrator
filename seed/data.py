"""Demo seed data.

Read this file when you need to know "what does the demo see?". Every
row uses a stable id so cross-references (mariner -> certificate) and
verifier assertions are deterministic.

Demo facts encoded here (and relied on by `scripts/verify_*`):
    M001  Juan Dela Cruz   PH  Chief Engineer    medical expires 2026-05-28
    M002  Anand Pillai     IN  Chief Engineer    STCW EXPIRED (drives the chasing branch)
    M003  Petar Ivanov     BG  Master            all green
    M004  Mei Chen         SG  Second Officer    NO certificates on file
    M005-M008 add variety; deliberately NOT Chief Engineers so rank=CE
        filter results remain [M001, M002] for the existing verifiers.

The 60-mariner production-scale seed comes later; 8 is enough to
exercise filters, rank/availability scoring, and the cert branches.
"""

from __future__ import annotations

from datetime import date
from typing import Any, TypedDict


class MarinerRow(TypedDict):
    id: str
    name: str
    rank: str
    nationality: str
    dp_class: str | None
    available_from: date | None
    last_assignment_at: date | None
    home_airport: str | None
    attributes: dict[str, Any] | None


class CertificateRow(TypedDict):
    id: str
    mariner_id: str
    kind: str
    status: str
    valid_from: date | None
    valid_until: date | None
    attributes: dict[str, Any] | None


class VisaRuleRow(TypedDict):
    id: str
    nationality: str
    destination_country: str
    requirement: str
    lead_time_days: int | None
    notes: str | None


class FlightRow(TypedDict):
    id: str
    origin: str
    dest: str
    depart_at: str  # ISO8601 with tz; passed through to TIMESTAMPTZ
    arrive_at: str
    carrier: str
    price_usd: str  # decimal as string to avoid float surprises
    status: str
    attributes: dict[str, Any] | None


class PortRuleRow(TypedDict):
    id: str
    port_code: str
    rule_kind: str
    description: str
    attributes: dict[str, Any] | None


# ---------------------------------------------------------------------------
# Mariners (8) -- two Chief Engineers, rest varied so CE filters stay stable.
# ---------------------------------------------------------------------------
MARINERS: list[MarinerRow] = [
    {
        "id": "M001",
        "name": "Juan Dela Cruz",
        "rank": "Chief Engineer",
        "nationality": "Philippines",
        "dp_class": "DP2",
        "available_from": date(2026, 5, 15),
        "last_assignment_at": date(2026, 2, 10),
        "home_airport": "MNL",
        "attributes": {"years_experience": 18, "languages": ["en", "tl"]},
    },
    {
        "id": "M002",
        "name": "Anand Pillai",
        "rank": "Chief Engineer",
        "nationality": "India",
        "dp_class": "DP3",
        "available_from": date(2026, 6, 1),
        "last_assignment_at": date(2026, 4, 20),
        "home_airport": "BLR",
        "attributes": {"years_experience": 12, "languages": ["en", "hi"]},
    },
    {
        "id": "M003",
        "name": "Petar Ivanov",
        "rank": "Master",
        "nationality": "Bulgaria",
        "dp_class": None,
        "available_from": date(2026, 5, 20),
        "last_assignment_at": date(2026, 1, 5),
        "home_airport": "SOF",
        "attributes": {"years_experience": 22, "languages": ["en", "bg", "ru"]},
    },
    {
        "id": "M004",
        "name": "Mei Chen",
        "rank": "Second Officer",
        "nationality": "Singapore",
        "dp_class": None,
        "available_from": date(2026, 7, 1),
        "last_assignment_at": None,  # never assigned -- fresh
        "home_airport": "SIN",
        "attributes": {"years_experience": 4, "languages": ["en", "zh"]},
    },
    {
        "id": "M005",
        "name": "Rasmus Lindqvist",
        "rank": "Master",
        "nationality": "Norway",
        "dp_class": "DP2",
        "available_from": date(2026, 6, 10),
        "last_assignment_at": date(2026, 3, 1),
        "home_airport": "OSL",
        "attributes": {"years_experience": 17, "languages": ["en", "no"]},
    },
    {
        "id": "M006",
        "name": "Aisha Al-Mansouri",
        "rank": "Second Officer",
        "nationality": "UAE",
        "dp_class": None,
        "available_from": date(2026, 6, 15),
        "last_assignment_at": date(2026, 2, 28),
        "home_airport": "AUH",
        "attributes": {"years_experience": 6, "languages": ["en", "ar"]},
    },
    {
        "id": "M007",
        "name": "Diego Souza",
        "rank": "Chief Officer",
        "nationality": "Brazil",
        "dp_class": "DP1",
        "available_from": date(2026, 7, 5),
        "last_assignment_at": date(2026, 4, 12),
        "home_airport": "GRU",
        "attributes": {"years_experience": 10, "languages": ["en", "pt"]},
    },
    {
        "id": "M008",
        "name": "Tomasz Kowalski",
        "rank": "Bosun",
        "nationality": "Poland",
        "dp_class": None,
        "available_from": date(2026, 6, 20),
        "last_assignment_at": date(2026, 3, 15),
        "home_airport": "WAW",
        "attributes": {"years_experience": 8, "languages": ["en", "pl"]},
    },
]


# ---------------------------------------------------------------------------
# Certificates -- exactly what the cert_registry verifier expects for
# M001-M004; M005-M008 all green with assorted future expiries.
# ---------------------------------------------------------------------------
CERTIFICATES: list[CertificateRow] = [
    # M001 -- medical expiring 2026-05-28 (5 days out from 2026-05-23 demo date)
    {"id": "C001", "mariner_id": "M001", "kind": "stcw",
     "status": "valid", "valid_from": date(2023, 1, 1),
     "valid_until": date(2028, 1, 1), "attributes": None},
    {"id": "C002", "mariner_id": "M001", "kind": "medical",
     "status": "valid", "valid_from": date(2024, 5, 28),
     "valid_until": date(2026, 5, 28), "attributes": None},
    {"id": "C003", "mariner_id": "M001", "kind": "vaccination",
     "status": "valid", "valid_from": date(2024, 1, 1),
     "valid_until": date(2027, 1, 1), "attributes": None},

    # M002 -- STCW expired: drives the demo chasing flow (design.md sec 6 phase 2)
    {"id": "C004", "mariner_id": "M002", "kind": "stcw",
     "status": "expired", "valid_from": date(2020, 1, 1),
     "valid_until": date(2026, 4, 1), "attributes": None},
    {"id": "C005", "mariner_id": "M002", "kind": "medical",
     "status": "valid", "valid_from": date(2024, 9, 1),
     "valid_until": date(2027, 9, 1), "attributes": None},
    {"id": "C006", "mariner_id": "M002", "kind": "vaccination",
     "status": "valid", "valid_from": date(2024, 1, 1),
     "valid_until": date(2027, 1, 1), "attributes": None},

    # M003 -- all green, no warnings within 30 days of demo date
    {"id": "C007", "mariner_id": "M003", "kind": "stcw",
     "status": "valid", "valid_from": date(2024, 1, 1),
     "valid_until": date(2029, 1, 1), "attributes": None},
    {"id": "C008", "mariner_id": "M003", "kind": "medical",
     "status": "valid", "valid_from": date(2025, 6, 1),
     "valid_until": date(2027, 6, 1), "attributes": None},
    {"id": "C009", "mariner_id": "M003", "kind": "vaccination",
     "status": "valid", "valid_from": date(2024, 1, 1),
     "valid_until": date(2029, 1, 1), "attributes": None},

    # M004 -- intentionally no rows; exercises "missing required" blockers.

    # M005-M008 -- all green
    {"id": "C010", "mariner_id": "M005", "kind": "stcw",
     "status": "valid", "valid_from": date(2024, 3, 1),
     "valid_until": date(2029, 3, 1), "attributes": None},
    {"id": "C011", "mariner_id": "M005", "kind": "medical",
     "status": "valid", "valid_from": date(2025, 9, 1),
     "valid_until": date(2027, 9, 1), "attributes": None},
    {"id": "C012", "mariner_id": "M005", "kind": "vaccination",
     "status": "valid", "valid_from": date(2024, 3, 1),
     "valid_until": date(2029, 3, 1), "attributes": None},

    {"id": "C013", "mariner_id": "M006", "kind": "stcw",
     "status": "valid", "valid_from": date(2024, 6, 1),
     "valid_until": date(2029, 6, 1), "attributes": None},
    {"id": "C014", "mariner_id": "M006", "kind": "medical",
     "status": "valid", "valid_from": date(2025, 11, 1),
     "valid_until": date(2027, 11, 1), "attributes": None},
    {"id": "C015", "mariner_id": "M006", "kind": "vaccination",
     "status": "valid", "valid_from": date(2024, 6, 1),
     "valid_until": date(2029, 6, 1), "attributes": None},

    {"id": "C016", "mariner_id": "M007", "kind": "stcw",
     "status": "valid", "valid_from": date(2024, 9, 1),
     "valid_until": date(2029, 9, 1), "attributes": None},
    {"id": "C017", "mariner_id": "M007", "kind": "medical",
     "status": "valid", "valid_from": date(2025, 12, 1),
     "valid_until": date(2027, 12, 1), "attributes": None},
    {"id": "C018", "mariner_id": "M007", "kind": "vaccination",
     "status": "valid", "valid_from": date(2024, 9, 1),
     "valid_until": date(2029, 9, 1), "attributes": None},

    {"id": "C019", "mariner_id": "M008", "kind": "stcw",
     "status": "valid", "valid_from": date(2024, 1, 15),
     "valid_until": date(2029, 1, 15), "attributes": None},
    {"id": "C020", "mariner_id": "M008", "kind": "medical",
     "status": "valid", "valid_from": date(2025, 7, 1),
     "valid_until": date(2027, 7, 1), "attributes": None},
    {"id": "C021", "mariner_id": "M008", "kind": "vaccination",
     "status": "valid", "valid_from": date(2024, 1, 15),
     "valid_until": date(2029, 1, 15), "attributes": None},
]


# ---------------------------------------------------------------------------
# Visa rules -- enough to cover demo nationalities into the 4 demo ports.
# Source country names match the `nationality` values in MARINERS.
# ---------------------------------------------------------------------------
VISA_RULES: list[VisaRuleRow] = [
    # Philippines (Juan, the demo candidate)
    {"id": "V001", "nationality": "Philippines", "destination_country": "Singapore",
     "requirement": "transit_visa", "lead_time_days": 5,
     "notes": "Seaman's transit visa via embassy; 5-7 working days lead."},
    {"id": "V002", "nationality": "Philippines", "destination_country": "Netherlands",
     "requirement": "visa_required", "lead_time_days": 14,
     "notes": "Schengen seaman visa."},
    {"id": "V003", "nationality": "Philippines", "destination_country": "United States",
     "requirement": "visa_required", "lead_time_days": 30,
     "notes": "C1/D crewmember visa."},
    {"id": "V004", "nationality": "Philippines", "destination_country": "UAE",
     "requirement": "visa_free", "lead_time_days": None,
     "notes": "Seaman visa on arrival for cleared crew."},

    # India
    {"id": "V005", "nationality": "India", "destination_country": "Singapore",
     "requirement": "transit_visa", "lead_time_days": 5,
     "notes": "Seaman's transit pass."},
    {"id": "V006", "nationality": "India", "destination_country": "Netherlands",
     "requirement": "visa_required", "lead_time_days": 10, "notes": "Schengen."},
    {"id": "V007", "nationality": "India", "destination_country": "United States",
     "requirement": "visa_required", "lead_time_days": 21, "notes": "C1/D."},

    # Bulgaria (Petar) -- EU citizen
    {"id": "V008", "nationality": "Bulgaria", "destination_country": "Singapore",
     "requirement": "visa_free", "lead_time_days": None, "notes": None},
    {"id": "V009", "nationality": "Bulgaria", "destination_country": "Netherlands",
     "requirement": "visa_free", "lead_time_days": None, "notes": "EU/Schengen."},

    # Norway (Rasmus)
    {"id": "V010", "nationality": "Norway", "destination_country": "Singapore",
     "requirement": "visa_free", "lead_time_days": None, "notes": None},

    # Singapore (Mei) -- home country
    {"id": "V011", "nationality": "Singapore", "destination_country": "Singapore",
     "requirement": "visa_free", "lead_time_days": None, "notes": "Citizen."},

    # UAE (Aisha)
    {"id": "V012", "nationality": "UAE", "destination_country": "Singapore",
     "requirement": "visa_free", "lead_time_days": None, "notes": None},
]


# ---------------------------------------------------------------------------
# Flights -- the demo scenario centers on MNL->SIN. F003 is the injected
# cancellation that the Travel agent must rebook around (design.md sec 6
# phase 4).
# ---------------------------------------------------------------------------
FLIGHTS: list[FlightRow] = [
    # MNL -> SIN cluster (demo route for Juan, the chosen candidate).
    # F001 carries the demo cancellation trigger: it shows scheduled in
    # search, returns on_time on the FIRST watch, then cancelled on the
    # SECOND watch -- matching design.md sec 6 Phase 4 "second poll".
    {"id": "F001", "origin": "MNL", "dest": "SIN",
     "depart_at": "2026-06-02T08:30:00+08:00",
     "arrive_at": "2026-06-02T12:45:00+08:00",
     "carrier": "PR", "price_usd": "412.00", "status": "scheduled",
     "attributes": {"cancel_after_watches": 2}},
    {"id": "F002", "origin": "MNL", "dest": "SIN",
     "depart_at": "2026-06-02T15:10:00+08:00",
     "arrive_at": "2026-06-02T19:25:00+08:00",
     "carrier": "SQ", "price_usd": "498.00", "status": "scheduled",
     "attributes": None},
    # F003 is ALREADY cancelled in the registry (status=cancelled);
    # search_flights hides it. Distinct from F001's evolving cancellation.
    {"id": "F003", "origin": "MNL", "dest": "SIN",
     "depart_at": "2026-06-03T07:55:00+08:00",
     "arrive_at": "2026-06-03T12:05:00+08:00",
     "carrier": "PR", "price_usd": "405.00", "status": "cancelled",
     "attributes": None},
    {"id": "F004", "origin": "MNL", "dest": "SIN",
     "depart_at": "2026-06-03T13:20:00+08:00",
     "arrive_at": "2026-06-03T17:35:00+08:00",
     "carrier": "SQ", "price_usd": "510.00", "status": "scheduled",
     "attributes": None},

    # BLR -> SIN (backup candidate Anand)
    {"id": "F005", "origin": "BLR", "dest": "SIN",
     "depart_at": "2026-06-04T01:15:00+05:30",
     "arrive_at": "2026-06-04T08:40:00+08:00",
     "carrier": "SQ", "price_usd": "385.00", "status": "scheduled",
     "attributes": None},
    {"id": "F006", "origin": "BLR", "dest": "SIN",
     "depart_at": "2026-06-04T22:30:00+05:30",
     "arrive_at": "2026-06-05T05:55:00+08:00",
     "carrier": "AI", "price_usd": "362.00", "status": "scheduled",
     "attributes": None},

    # MNL -> RTM (via DXB or AMS) -- demo doesn't use it but proves the
    # Travel agent can plan multi-stop routes.
    {"id": "F007", "origin": "MNL", "dest": "AMS",
     "depart_at": "2026-06-05T23:55:00+08:00",
     "arrive_at": "2026-06-06T07:10:00+02:00",
     "carrier": "KL", "price_usd": "1240.00", "status": "scheduled",
     "attributes": None},
    {"id": "F008", "origin": "AMS", "dest": "RTM",
     "depart_at": "2026-06-06T10:00:00+02:00",
     "arrive_at": "2026-06-06T10:35:00+02:00",
     "carrier": "KL", "price_usd": "95.00", "status": "scheduled",
     "attributes": None},

    # MNL -> HOU
    {"id": "F009", "origin": "MNL", "dest": "HOU",
     "depart_at": "2026-06-05T21:00:00+08:00",
     "arrive_at": "2026-06-05T22:30:00-05:00",
     "carrier": "UA", "price_usd": "1480.00", "status": "scheduled",
     "attributes": None},

    # SIN -> FJR
    {"id": "F010", "origin": "SIN", "dest": "FJR",
     "depart_at": "2026-06-07T09:15:00+08:00",
     "arrive_at": "2026-06-07T12:50:00+04:00",
     "carrier": "EK", "price_usd": "520.00", "status": "scheduled",
     "attributes": None},
]


# ---------------------------------------------------------------------------
# Port rules -- the 4 demo ports.
# ---------------------------------------------------------------------------
PORT_RULES: list[PortRuleRow] = [
    # SGSIN - Singapore
    {"id": "P001", "port_code": "SGSIN", "rule_kind": "embark_doc",
     "description": "Valid seaman's book (SID) required at MPA boarding control.",
     "attributes": None},
    {"id": "P002", "port_code": "SGSIN", "rule_kind": "embark_doc",
     "description": "Yellow fever certificate required for arrivals from endemic countries.",
     "attributes": {"applies_to_countries": ["Brazil", "Nigeria", "Angola"]}},
    {"id": "P003", "port_code": "SGSIN", "rule_kind": "restriction",
     "description": "No shore leave after 22:00 local time at Jurong terminals.",
     "attributes": None},
    {"id": "P004", "port_code": "SGSIN", "rule_kind": "embark_doc",
     "description": "Pre-arrival declaration (MPA SafeShipForm) lodged 24h before ETA.",
     "attributes": None},

    # NLRTM - Rotterdam
    {"id": "P005", "port_code": "NLRTM", "rule_kind": "embark_doc",
     "description": "Schengen seaman visa for non-EU nationalities.",
     "attributes": None},
    {"id": "P006", "port_code": "NLRTM", "rule_kind": "embark_doc",
     "description": "Valid seaman's book + employer letter at gate.",
     "attributes": None},
    {"id": "P007", "port_code": "NLRTM", "rule_kind": "restriction",
     "description": "STS operations between 23:00 and 06:00 require harbour master pre-approval.",
     "attributes": None},

    # USHOU - Houston
    {"id": "P008", "port_code": "USHOU", "rule_kind": "embark_doc",
     "description": "Valid US C1/D crewmember visa required.",
     "attributes": None},
    {"id": "P009", "port_code": "USHOU", "rule_kind": "embark_doc",
     "description": "Crew list submitted via eNOA/D 96 hours before arrival.",
     "attributes": None},
    {"id": "P010", "port_code": "USHOU", "rule_kind": "restriction",
     "description": "Shore leave at CBP discretion; all crew must hold TWIC or escort.",
     "attributes": None},

    # AEFJR - Fujairah
    {"id": "P011", "port_code": "AEFJR", "rule_kind": "embark_doc",
     "description": "Seaman's book + employer NoC required for sign-on at anchorage.",
     "attributes": None},
    {"id": "P012", "port_code": "AEFJR", "rule_kind": "embark_doc",
     "description": "Pre-employment medical valid within 6 months for first-time sign-on.",
     "attributes": None},
    {"id": "P013", "port_code": "AEFJR", "rule_kind": "restriction",
     "description": "No crew change permitted during Friday prayers 12:00-14:00 local.",
     "attributes": None},
]
