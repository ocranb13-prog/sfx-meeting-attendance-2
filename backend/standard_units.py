"""Standard hospital departments / units, grouped by category (38 units)."""

CLINICAL = "Clinical and Outpatient Units"
DIAGNOSTIC = "Diagnostic Units"
SUPPORT = "Administrative and Support Units"

CATEGORY_ORDER = [CLINICAL, DIAGNOSTIC, SUPPORT]

STANDARD_UNITS = [
    (CLINICAL, [
        "Outpatient Department (OPD)", "Emergency Unit", "Medical Unit", "Surgical Unit", "Maternity Unit",
        "Newborn Care Unit", "Paediatric Unit", "Physiotherapy Unit", "Mental Health Unit", "Eye Unit",
        "Ear, Nose and Throat (ENT) Unit", "Dental Unit", "Family Planning Unit",
        "Reproductive and Child Health (RCH) Unit", "Child Welfare Clinic", "Antenatal Care (ANC) Unit",
        "Postnatal Care Unit",
    ]),
    (DIAGNOSTIC, [
        "Laboratory Unit", "Radiology/Imaging Unit", "Ultrasound Unit", "CT Scan Unit", "Pharmacy Unit",
        "Blood Bank", "Endoscopy Unit",
    ]),
    (SUPPORT, [
        "Information Technology (IT) Department", "Hospital Administration", "Human Resource Department",
        "Accounts/Finance Department", "Health Information Management/Records Unit", "Statistics Unit",
        "NHIS Unit", "Stores and Procurement Unit", "Maintenance Department", "Security Unit", "Mortuary",
        "Laundry Unit", "Transport/Ambulance Unit", "Environmental Health/Sanitation Unit",
    ]),
]


def category_rank(category):
    return CATEGORY_ORDER.index(category) if category in CATEGORY_ORDER else len(CATEGORY_ORDER)
