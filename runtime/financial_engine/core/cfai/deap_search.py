"""Optional DEAP operators for a matched-budget constrained NSGA-II comparison.

DEAP performs exact Decimal nondominated sorting within exact violation groups,
its own crowding distance on per-front normalized floating coordinates, uniform
crossover and uniform integer mutation. CFAI retains its common evaluation,
constraint grouping, cache, budget, tournament loop and archive. This is an
external operator-based evolution comparison, not an independent financial engine.
"""
from collections import defaultdict
from decimal import Decimal as D
from types import SimpleNamespace
import random
from threading import Lock

_LOCK = Lock()


class DeapOperators:
    def __init__(self):
        try:
            from deap import base, tools
            from deap.tools.emo import assignCrowdingDist
        except ImportError as exc:
            raise ImportError('Optional DEAP runtime required: python -m pip install "deap>=1.4,<2"') from exc
        class FitnessMin(base.Fitness):
            weights = (D(-1),)*3
        self.fitness = FitnessMin
        self.tools = tools
        self.assign_crowding = assignCrowdingDist

    def ranking(self, items):
        groups = defaultdict(list)
        unavailable = []
        for i, item in enumerate(items):
            if item.score.objectives is None:
                unavailable.append(i)
            else:
                groups[item.score.violation].append(SimpleNamespace(index=i, fitness=self.fitness(item.score.objectives)))
        ranks = {}
        rank = 0
        for v in sorted(groups):
            group = groups[v]
            for front in self.tools.sortNondominated(group, len(group)):
                indices = sorted(x.index for x in front)
                vectors = [items[i].score.objectives for i in indices]
                lo = tuple(min(v[k] for v in vectors) for k in range(3))
                hi = tuple(max(v[k] for v in vectors) for k in range(3))
                # Normalize in Decimal before float conversion; rank itself is exact.
                wrappers = [SimpleNamespace(index=i, fitness=SimpleNamespace(values=tuple(float((x-a)/(b-a)) if a!=b else 0. for x,a,b in zip(vector,lo,hi)))) for i,vector in zip(indices,vectors)]
                self.assign_crowding(wrappers)
                for w in wrappers:
                    ranks[w.index] = (rank, -w.fitness.crowding_dist)
                rank += 1
        for i in unavailable:
            ranks[i] = (rank, 0.)
        return ranks

    def environmental(self, items, n):
        # Same canonical duplicate handling as native optimizer, different ranks/crowding.
        unique = {}
        for c in items:
            unique.setdefault(c.key, c)
        unique = list(unique.values())
        ranks = self.ranking(unique)
        chosen = [unique[i] for i in sorted(range(len(unique)), key=lambda i:(ranks[i],i))[:n]]
        if len(chosen) < n:
            chosen.extend(items[i % len(items)] for i in range(n-len(chosen)))
        return chosen

    def offspring(self, rng, a, b, limits, config):
        # DEAP operators use module-global random. Restore global state, and run
        # this adapter in serial or isolated processes (not unrelated RNG threads).
        g, h = list(a), list(b)
        cross = rng.random() < config.crossover_probability
        with _LOCK:
            state = random.getstate()
            random.setstate(rng.getstate())
            try:
                if cross:
                    self.tools.cxUniform(g, h, indpb=.5)
                self.tools.mutUniformInt(g, low=[0]*len(g), up=list(limits), indpb=config.mutation_probability)
                rng.setstate(random.getstate())
            finally:
                random.setstate(state)
        return tuple(g)
