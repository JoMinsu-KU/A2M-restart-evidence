"""Policies consuming only a public finite response model and visible observations.

The candidate weights are public priors, not frequencies estimated from the test
set. Each non-mutating query has a discrete predicted outcome in each candidate.
The decision class is computed from the public action contract.
"""
from dataclasses import dataclass
from functools import lru_cache
from math import inf, log2


@dataclass(frozen=True)
class Candidate:
    key: str
    decisive_action: str
    weight: int
    predictions: tuple


@dataclass(frozen=True)
class PublicModel:
    tests: tuple
    costs: tuple
    candidates: tuple

    def __post_init__(self):
        if len(set(self.tests)) != len(self.tests) or len(self.tests) != len(self.costs):
            raise ValueError("invalid test catalog")
        if not self.candidates or any(c <= 0 for c in self.costs):
            raise ValueError("positive costs and at least one hypothesis are required")
        if any(c.weight <= 0 or len(c.predictions) != len(self.tests)
               or c.decisive_action not in {"resume", "reject"} for c in self.candidates):
            raise ValueError("invalid public candidate")

    def support(self, observations):
        columns = [(self.tests.index(test), value) for test, value in observations]
        return tuple(i for i, c in enumerate(self.candidates)
                     if all(c.predictions[k] == value for k, value in columns))

    def decision(self, indices):
        actions = {self.candidates[i].decisive_action for i in indices}
        return actions.pop() if len(actions) == 1 else None

    def weight(self, indices):
        return sum(self.candidates[i].weight for i in indices)

    def split(self, indices, query):
        column = self.tests.index(query)
        partitions = {}
        for i in indices:
            partitions.setdefault(self.candidates[i].predictions[column], []).append(i)
        return tuple(tuple(part) for part in partitions.values())

    def cost(self, query):
        return self.costs[self.tests.index(query)]


def exact_reference(model, support, available, budget):
    """Separate Bellman objectives for expected cost, worst cost, and U(S,b).

    Minimization requires identification on every positive-prior leaf. U may
    identify only some leaves under budget. Only strictly refining admissible
    tests appear in an optimal noiseless policy with positive test costs.
    """
    if budget < 0:
        raise ValueError("negative budget")
    if not support:
        return {"expected": inf, "worst": inf, "resolution_probability": 0.0,
                "next_expected": None, "next_budgeted": None}

    @lru_cache(maxsize=None)
    def solve(group, tests, remaining):
        if model.decision(group):
            return 0.0, 0, 1.0, None, None
        best_e, best_w, best_u, qe, qu = inf, inf, 0.0, None, None
        total = model.weight(group)
        for query in tests:
            cost = model.cost(query)
            parts = model.split(group, query)
            if len(parts) < 2 or cost > remaining:
                continue
            rest = tuple(x for x in tests if x != query)
            children = [(model.weight(part) / total, solve(part, rest, remaining-cost))
                        for part in parts]
            expected = cost + sum(p * x[0] for p, x in children)
            worst = cost + max(x[1] for _, x in children)
            probability = sum(p * x[2] for p, x in children)
            if expected < best_e:
                best_e, qe = expected, query
            best_w = min(best_w, worst)
            if probability > best_u:
                best_u, qu = probability, query
        return best_e, best_w, best_u, qe, qu

    result = solve(tuple(support), tuple(available), budget)
    return dict(zip(("expected", "worst", "resolution_probability",
                     "next_expected", "next_budgeted"), result))


def greedy_query(model, support, options, equivalence_cut):
    mass = model.weight(support)

    def edge_mass(indices):
        positive = sum(model.candidates[i].weight for i in indices
                       if model.candidates[i].decisive_action == "resume")
        return positive * (model.weight(indices) - positive)

    def score(query):
        parts = model.split(support, query)
        if equivalence_cut:
            # A cross-class edge survives only if BOTH endpoints survive the
            # observation. Retain the original edge weights in every branch.
            gain = edge_mass(support) - sum(model.weight(p) / mass * edge_mass(p)
                                             for p in parts)
        else:
            probabilities = [model.weight(p) / mass for p in parts]
            gain = -sum(v * log2(v) for v in probabilities)
        return gain / model.cost(query)

    ranked = sorted(((-score(q), q) for q in options))
    return ranked[0][1] if ranked and ranked[0][0] < -1e-12 else None


def next_step(policy, model, history, permission, maintained_order, remaining):
    """Return an admissible query or a terminal action, without a world handle."""
    support = model.support(history)
    action = model.decision(support)
    tried = {q for q, _ in history}
    options = sorted(q for q in permission if q not in tried and model.cost(q) <= remaining)
    if policy == "C0" or not support:
        return "handoff"
    if policy == "B2" and options:
        return next(q for q in maintained_order if q in options)
    if action:
        return action
    if policy == "B0" or not options:
        return "handoff"
    if policy in {"B1", "B5"}:
        informative = {q for q in options if len(model.split(support, q)) > 1}
        return next((q for q in maintained_order if q in informative), "handoff")
    if policy in {"B3", "B4"}:
        return greedy_query(model, support, options, policy == "B4") or "handoff"
    if policy == "C1":
        target = exact_reference(model, support, options, remaining)
        return target["next_expected"] or target["next_budgeted"] or "handoff"
    raise ValueError(f"unknown policy {policy}")
