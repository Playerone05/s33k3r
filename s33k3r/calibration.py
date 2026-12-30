"""Out-of-sample forecast diagnostics for research only."""
from collections import defaultdict

MIN_ROUNDS = 500


def mix(mid, forecast, weight):
    return mid + weight * (forecast - mid)


class Fit:
    """Minimize squared probability error along the midpoint-to-model line."""
    def __init__(self):
        self.rounds = set()
        self.xy = self.xx = 0.

    def add(self, ticker, mid, prediction, outcome):
        self.rounds.add(ticker)
        gap = prediction - mid
        self.xy += gap * (outcome - mid)
        self.xx += gap * gap

    def weight(self):
        if len(self.rounds) < MIN_ROUNDS or self.xx < 1e-10:
            return None
        return min(1., max(0., self.xy / self.xx))


class Scores:
    """Score the same eligible pre-entry forecasts for all alternatives."""
    def __init__(self):
        self.rounds = set()
        self.n = 0
        self.errors = defaultdict(float)
        self.residuals = defaultdict(lambda: defaultdict(float))
        self.bins = defaultdict(lambda: [0, 0., 0.])

    def add(self, ticker, outcome, mid, raw, fixed, learned):
        self.rounds.add(ticker)
        self.n += 1
        for key, p in (("market", mid), ("raw", raw), ("fixed", fixed), ("learned", learned)):
            self.errors[key] += (p - outcome) ** 2
            self.residuals[key][min(9, int(p * 10))] += p - outcome
            if key == "learned":
                b = self.bins[min(9, int(p * 10))]
                b[0] += 1
                b[1] += p
                b[2] += outcome

    def result(self):
        return dict(rounds=len(self.rounds), observations=self.n,
                    brier={k: v / self.n for k, v in self.errors.items()},
                    gap={key: sum(abs(x) for x in bins.values()) / self.n
                         for key, bins in self.residuals.items()},
                    bins=[dict(bucket=i, n=n, predicted=p/n, observed=y/n)
                          for i, (n, p, y) in sorted(self.bins.items())])
