"""Generate the sample data.

SYNTHETIC DATA. Every clinic, site, case and result here is made up by this script.
No real lab, client or animal data is used. Rates and seasonal patterns are rough,
plausible shapes (for example more PRRSV and influenza in winter), not real statistics.

The generator is seeded, so every run builds the same database.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from . import config

START = date(2025, 1, 1)

TEST_CATALOG = [
    # code, name, method, target, species, turnaround target (days)
    ("PRRSV-PCR", "PRRSV RT-PCR", "PCR", "Porcine reproductive and respiratory syndrome virus", "Swine", 2),
    ("PEDV-PCR", "PEDV RT-PCR", "PCR", "Porcine epidemic diarrhea virus", "Swine", 2),
    ("IAV-S-PCR", "Influenza A virus (swine) RT-PCR", "PCR", "Influenza A virus", "Swine", 2),
    ("MHP-PCR", "Mycoplasma hyopneumoniae PCR", "PCR", "Mycoplasma hyopneumoniae", "Swine", 3),
    ("BVDV-ELISA", "BVDV antigen ELISA (ear notch)", "ELISA", "Bovine viral diarrhea virus", "Bovine", 3),
    ("BRSV-PCR", "BRSV RT-PCR", "PCR", "Bovine respiratory syncytial virus", "Bovine", 2),
    ("JOHNES-ELISA", "Johne's disease antibody ELISA", "ELISA", "Mycobacterium avium subsp. paratuberculosis", "Bovine", 4),
    ("AIV-PCR", "Avian influenza matrix RT-PCR", "PCR", "Influenza A virus", "Poultry", 1),
    ("SAL-CULT", "Salmonella culture", "Culture", "Salmonella spp.", "Poultry", 5),
]

# Base share of positive results and how strongly it swings by season.
# amplitude > 0 peaks in winter (January), < 0 peaks in summer (July).
POSITIVITY = {
    "PRRSV-PCR": (0.24, 0.45),
    "PEDV-PCR": (0.05, 0.80),
    "IAV-S-PCR": (0.26, 0.40),
    "MHP-PCR": (0.12, 0.15),
    "BVDV-ELISA": (0.02, 0.0),
    "BRSV-PCR": (0.14, 0.60),
    "JOHNES-ELISA": (0.07, 0.0),
    "AIV-PCR": (0.01, 0.70),
    "SAL-CULT": (0.10, -0.35),
}

SPECIES_SETUP = {
    # species: (share of submissions, specimen -> tests that can be run on it)
    "Swine": (0.62, {
        "Oral fluid": ["PRRSV-PCR", "IAV-S-PCR", "PEDV-PCR"],
        "Serum": ["PRRSV-PCR"],
        "Processing fluid": ["PRRSV-PCR"],
        "Nasal swab": ["IAV-S-PCR"],
        "Lung tissue": ["PRRSV-PCR", "IAV-S-PCR", "MHP-PCR"],
        "Fecal swab": ["PEDV-PCR"],
        "Tracheal swab": ["MHP-PCR"],
    }),
    "Bovine": (0.26, {
        "Ear notch": ["BVDV-ELISA"],
        "Nasal swab": ["BRSV-PCR"],
        "Serum": ["JOHNES-ELISA"],
    }),
    "Poultry": (0.12, {
        "Oropharyngeal swab": ["AIV-PCR"],
        "Environmental drag swab": ["SAL-CULT"],
    }),
}

AGE_GROUPS = {
    "Swine": ["Suckling", "Nursery", "Finisher", "Sow"],
    "Bovine": ["Calf", "Yearling", "Adult"],
    "Poultry": ["Layer", "Broiler", "Turkey"],
}

STATES = {
    "IA": ["Sioux", "Plymouth", "Hardin", "Hamilton", "Washington", "Kossuth", "Story"],
    "MN": ["Stearns", "Renville", "Martin", "Nobles"],
    "IL": ["Henry", "Mercer", "Clinton"],
    "NE": ["Platte", "Cuming", "Custer"],
    "SD": ["Minnehaha", "Turner"],
    "MO": ["Sullivan", "Mercer"],
    "IN": ["Daviess", "Carroll"],
}
STATE_WEIGHTS = {"IA": 0.45, "MN": 0.17, "IL": 0.11, "NE": 0.10, "SD": 0.06, "MO": 0.06, "IN": 0.05}

CLINIC_WORDS = ["Prairie", "River Valley", "Heartland", "North Star", "Cedar", "Big Sky",
                "Countryside", "Oak Ridge", "Meadowlark", "Twin Creek", "Bluestem", "Harvest"]
TOWNS = {
    "IA": ["Sioux Center", "Le Mars", "Iowa Falls", "Webster City", "Kalona", "Algona", "Ames"],
    "MN": ["St. Cloud", "Olivia", "Fairmont", "Worthington"],
    "IL": ["Kewanee", "Aledo", "Carlyle"],
    "NE": ["Columbus", "West Point", "Broken Bow"],
    "SD": ["Sioux Falls", "Parker"],
    "MO": ["Milan", "Princeton"],
    "IN": ["Washington", "Delphi"],
}


@dataclass
class SampleData:
    clinics: pd.DataFrame
    premises: pd.DataFrame
    test_catalog: pd.DataFrame
    submissions: pd.DataFrame
    samples: pd.DataFrame
    results: pd.DataFrame


def _positive_chance(test_code: str, day: date) -> float:
    base, amplitude = POSITIVITY[test_code]
    season = math.cos(2 * math.pi * (day.month - 1) / 12)  # 1 in January, -1 in July
    return max(0.0, min(0.95, base * (1 + amplitude * season)))


def _turnaround(rng: random.Random, method: str, code: str) -> int:
    low, high = {"PCR": (1, 3), "ELISA": (2, 4), "Culture": (3, 6)}[method]
    if code == "AIV-PCR":  # avian influenza screening is run first thing
        low, high = 1, 2
    days = rng.randint(low, high)
    if rng.random() < 0.06:  # occasional backlog or retest
        days += rng.randint(2, 6)
    return days


def generate(n_submissions: int = 1800, as_of: date | None = None, seed: int = 42) -> SampleData:
    rng = random.Random(seed)
    as_of = as_of or config.AS_OF
    tests = {row[0]: row for row in TEST_CATALOG}

    # Clinics: 2 to 3 per state, named from a word list.
    clinics = []
    words = CLINIC_WORDS.copy()
    rng.shuffle(words)
    for state, towns in TOWNS.items():
        for town in towns[: 3 if state in ("IA", "MN") else 2]:
            word = words[len(clinics) % len(words)]
            clinics.append({"clinic_id": len(clinics) + 1,
                            "name": f"{word} Veterinary Services ({town})",
                            "city": town, "state": state})

    # Premises (farm sites), each served by a clinic in its state.
    premises = []
    for clinic in clinics:
        for _ in range(rng.randint(3, 6)):
            species = rng.choices(list(SPECIES_SETUP), [s[0] for s in SPECIES_SETUP.values()])[0]
            head = {"Swine": (800, 9000), "Bovine": (60, 1200), "Poultry": (20000, 250000)}[species]
            premises.append({
                "premises_id": len(premises) + 1,
                "clinic_id": clinic["clinic_id"],
                "site_code": f"{clinic['state']}-{species[0]}{len(premises) + 1:04d}",
                "species": species,
                "state": clinic["state"],
                "county": rng.choice(STATES[clinic["state"]]),
                "head_count": rng.randint(*head),
            })
    by_state = {s: [p for p in premises if p["state"] == s] for s in STATES}

    submissions, samples, results = [], [], []
    span = (as_of - START).days
    for i in range(n_submissions):
        received = START + timedelta(days=int(span * i / n_submissions) + rng.randint(0, 1))
        received = min(received, as_of)
        state = rng.choices(list(STATE_WEIGHTS), list(STATE_WEIGHTS.values()))[0]
        site = rng.choice(by_state[state])
        species = site["species"]
        sub_id = 100000 + i
        submissions.append({
            "submission_id": sub_id,
            "accession_no": f"{received:%Y}-{i + 1:06d}",
            "clinic_id": site["clinic_id"],
            "premises_id": site["premises_id"],
            "received_date": received,
            "reason": rng.choices(["Diagnostic", "Surveillance", "Pre-movement"], [0.55, 0.38, 0.07])[0],
        })
        specimen_map = SPECIES_SETUP[species][1]
        specimen = rng.choice(list(specimen_map))
        ordered = rng.sample(specimen_map[specimen], k=rng.randint(1, len(specimen_map[specimen])))
        for _ in range(rng.choices([1, 2, 3, 4, 5], [0.35, 0.25, 0.2, 0.12, 0.08])[0]):
            sample_id = 1000000 + len(samples)
            samples.append({"sample_id": sample_id, "submission_id": sub_id,
                            "specimen_type": specimen, "age_group": rng.choice(AGE_GROUPS[species])})
            for code in ordered:
                method = tests[code][2]
                days = _turnaround(rng, method, code)
                row = {"result_id": 1000000 + len(results), "sample_id": sample_id, "test_code": code,
                       "status": "Pending", "outcome": None, "ct_value": None, "sp_ratio": None,
                       "reported_date": None}
                reported = received + timedelta(days=days)
                # In the last 10 days some tests are held for a retest or a backlog,
                # so the work queue has older items too.
                held = (as_of - received).days <= 10 and rng.random() < 0.25
                if reported <= as_of and not held:
                    roll = rng.random()
                    chance = _positive_chance(code, received)
                    if method == "ELISA" and roll < 0.03:
                        outcome = "Suspect"
                    else:
                        outcome = "Positive" if rng.random() < chance else "Negative"
                    row.update(status="Final", outcome=outcome, reported_date=reported)
                    if method == "PCR" and outcome == "Positive":
                        row["ct_value"] = round(rng.uniform(17.0, 36.5), 1)
                    elif method == "ELISA":
                        sp = {"Positive": (0.45, 2.8), "Suspect": (0.30, 0.44), "Negative": (0.0, 0.25)}[outcome]
                        row["sp_ratio"] = round(rng.uniform(*sp), 3)
                results.append(row)

    columns = ["test_code", "test_name", "method", "target", "species", "turnaround_target_days"]
    return SampleData(
        clinics=pd.DataFrame(clinics),
        premises=pd.DataFrame(premises),
        test_catalog=pd.DataFrame(TEST_CATALOG, columns=columns),
        submissions=pd.DataFrame(submissions),
        samples=pd.DataFrame(samples),
        results=pd.DataFrame(results),
    )
