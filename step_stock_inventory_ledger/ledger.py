"""Location projection of the company-wide native stock valuation ledger."""
from collections import defaultdict


class InventoryLedger:
    """Replay native quantities and amounts, attributing them to locations.

    Location None preserves valuation for which Odoo has no physical location.
    The sum across locations is always the same as the native valuation layers.
    Internal transfers move the historical company average without creating value.
    """

    def __init__(self, round_amount):
        self.round_amount = round_amount
        self.quantities = defaultdict(float)
        self.values = defaultdict(float)

    def _split(self, total, weights):
        weight_sum = sum(weights.values())
        if not weight_sum:
            return {None: total}
        result = {}
        accumulated_weight = allocated = 0.0
        for location, weight in list(weights.items())[:-1]:
            accumulated_weight += weight
            target = self.round_amount(total * accumulated_weight / weight_sum)
            result[location] = target - allocated
            allocated = target
        result[next(reversed(weights))] = total - allocated
        return result

    def apply_layer(self, quantity, value, locations):
        """Return signed postings per location, preserving each SVL exactly."""
        if quantity:
            weights = locations or {None: abs(quantity)}
            total = sum(weights.values())
            if abs(total - abs(quantity)) < 1e-7:
                parts = {loc: q if quantity > 0 else -q for loc, q in weights.items()}
            else:
                parts = {loc: quantity * q / total for loc, q in weights.items()}
        else:
            # Revaluations are company-wide. Attribute them to positive stock
            # held on the valuation date; preserve unlocated amounts explicitly.
            weights = {loc: q for loc, q in self.quantities.items() if q > 1e-7}
            if not weights:
                weights = locations or {None: 1}
            parts = dict.fromkeys(weights, 0.0)
        amounts = self._split(value, weights)
        for loc, qty in parts.items():
            self.quantities[loc] += qty
            self.values[loc] += amounts[loc]
        return [(loc, qty, amounts[loc]) for loc, qty in parts.items()]

    def apply_transfer(self, source, dest, qty):
        quantity = sum(self.quantities.values())
        average = sum(self.values.values()) / quantity if abs(quantity) > 1e-7 else 0.0
        value = self.round_amount(average * qty)
        self.quantities[source] -= qty
        self.quantities[dest] += qty
        self.values[source] -= value
        self.values[dest] += value
        return value

    def balance(self, selection):
        keys = self.quantities.keys() | self.values.keys()
        if selection is not None:
            keys = keys & selection
        return (sum(self.quantities[k] for k in keys), sum(self.values[k] for k in keys))

