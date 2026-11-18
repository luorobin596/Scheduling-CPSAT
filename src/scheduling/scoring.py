from fractions import Fraction
def score(metrics):
    """Pure Python oracle: no calls to the CP-SAT objective builder."""
    def spread(values):
        return max(values, default=0) - min(values, default=0)

    def dispersion(values):
        return len(values) * sum(v * v for v in values) - sum(values) ** 2

    def deficit_summary(actual, targets):
        deficits = [max(0, target - value) for row, goals in zip(actual, targets, strict=True)
                    for value, target in zip(row, goals, strict=True)]
        return sum(deficits), sum(v * v for v in deficits)

    ratios = []
    for hours, capacity in zip(metrics.hours, metrics.capacities, strict=True):
        if capacity < 0 or hours < 0 or (capacity == 0 and hours != 0):
            raise ValueError("Invalid capacity or normal hours")
        if capacity:
            ratios.append(Fraction(hours, capacity))
    singles = [v for row in metrics.weekly_singles for v in row]
    ac_spreads = [spread(row) for row in metrics.ac]
    other_spreads = [spread(row) for row in (*metrics.bc, *metrics.ab)]
    return (
        spread(metrics.singles), dispersion(metrics.singles),
        spread(ratios), dispersion(ratios), max(singles, default=0),
        sum(v * v for v in singles),
        *deficit_summary(metrics.late, metrics.late_targets),
        *deficit_summary(metrics.ac, metrics.ac_targets),
        max(ac_spreads, default=0), sum(ac_spreads),
        sum(dispersion(row) for row in metrics.ac),
        *deficit_summary(metrics.early, metrics.early_targets),
        max(other_spreads, default=0), sum(other_spreads),
        sum(dispersion(row) for row in (*metrics.bc, *metrics.ab)),
        sum(metrics.singles),
    )
