"""Fixtures for the proxy suite: the input files a task starts with.

Everything is generated, so the suite has no binary blobs in git and no licensed
content: a CSV takeoff, a Division-26 style spec excerpt, and a PDF equipment
schedule rendered with matplotlib.
"""

from __future__ import annotations

import csv
from pathlib import Path

DEVICES = [
    ("duplex receptacle", 42),
    ("quad receptacle", 10),
    ("occupancy sensor", 18),
    ("LED luminaire 2x4", 96),
    ("LED downlight 6in", 120),
    ("emergency battery unit", 12),
    ("data outlet cat6", 88),
]

SPEC_TEXT = """DIVISION 26 - ELECTRICAL
SECTION 26 05 19 - LOW-VOLTAGE ELECTRICAL POWER CONDUCTORS AND CABLING
PART 1 - GENERAL
1.1 SUMMARY
A. This Section includes building wire and cable, and wiring connectors.
1.2 SUBMITTALS
A. Product Data: for each type of conductor and cable.
PART 2 - PRODUCTS
2.1 CONDUCTORS AND CABLES
A. Comply with NFPA 70 (NEC) Article 310 for conductor ampacities.
B. Minimum conductor size for branch circuits shall be 12 AWG copper.
2.2 CONDUIT
A. Comply with NEC Article 358 for electrical metallic tubing.
B. Minimum conduit size for feeders shall be 3/4 inch.
PART 3 - EXECUTION
3.1 INSTALLATION
A. Support horizontal runs at intervals not exceeding NEC Article 300.11 requirements.
B. Provide equipment grounding per NEC Article 250.
3.2 TESTING
A. Insulation resistance test: minimum 1 megohm at 500 VDC per NEC Article 250.148.
B. Record all test results and submit within 5 days of completion.
END OF SECTION 26 05 19
"""

SCHEDULE = [
    ("AHU-1", 55.0),
    ("AHU-2", 55.0),
    ("CRAH-1", 90.0),
    ("CRAH-2", 90.0),
    ("PUMP-1", 22.5),
]


def make_takeoff_csv(workdir: Path) -> None:
    with open(workdir / "devices.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["device", "count"])
        for name, count in DEVICES:
            w.writerow([name, count])


def make_spec(workdir: Path) -> None:
    (workdir / "spec.txt").write_text(SPEC_TEXT, encoding="utf-8")


def make_schedule_pdf(workdir: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(5.0, 2.6))
    ax.axis("off")
    table = ax.table(
        cellText=[[tag, f"{kw:.1f}"] for tag, kw in SCHEDULE],
        colLabels=["Tag", "kW"],
        loc="center",
        cellLoc="center",
    )
    table.set_fontsize(11)
    ax.set_title("Mechanical equipment schedule", fontsize=11)
    fig.tight_layout()
    fig.savefig(workdir / "schedule.pdf")
    plt.close(fig)


BUILDERS = {
    "takeoff": make_takeoff_csv,
    "memo": make_spec,
    "pdf": make_schedule_pdf,
}
