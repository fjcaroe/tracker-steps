"""Classify the existing categories of the isolated RentaMaq candidate."""
company = env.company
assert company.name == "RentaMaq Teck" and company.step_mining_company
kinds = {
    "Excavadora": "machine",
    "Cargador frontal": "machine",
    "Bulldozer": "machine",
    "Retroexcavadora": "machine",
    "Motoniveladora": "machine",
    "Rodillo": "machine",
    "Camión": "truck",
    "Camioneta": "pickup",
}
for name, kind in kinds.items():
    category = env["fleet.vehicle.model.category"].search([("name", "=", name)])
    assert len(category) == 1 and category.step_mining_vehicle_kind in (False, kind)
    category.step_mining_vehicle_kind = kind
env.cr.commit()
