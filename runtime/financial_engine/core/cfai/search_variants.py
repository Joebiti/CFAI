"""Opt-in optimizer experiments. No changes to financial equations or legacy search."""


def active_loci(request, domain, limits):
    """Only eliminate loci provably inactive for *every* legal strategy.

    Do not eliminate future contribution room, conditional working allocations,
    or duration when a positive retirement draw is possible.
    """
    inactive = set()
    if not domain.rrsp_active:
        inactive.add(1)
    if not domain.fhsa_active:
        inactive.update((3, 10))
    if not domain.debt_active:
        inactive.add(8)
    if domain.fhsa_transfer_max == 0:
        inactive.add(10)
    if domain.retirement_draw_max_real == 0:
        inactive.update((9, 11))
    p = request.client_profile
    if p.status == 'retired' or all(r <= 2026-p.birth_year for r, _, _ in domain.age_tuples):
        inactive.add(4)
    if domain.equity_min == domain.equity_max:
        inactive.update((4, 5))
    return tuple(i for i, upper in enumerate(limits) if upper > 0 and i not in inactive)


def active_offspring(rng, a, b, limits, config, active):
    """Same crossover rate; mutation budget redistributed over active loci.

    A mutation selects a different allele, not necessarily a distinct decoded
    strategy (allocation repair and conditional genes can still alias).
    """
    g = list(a)
    if rng.random() < config.crossover_probability:
        for j in active:
            if rng.random() < .5:
                g[j] = b[j]
    probability = min(1., config.mutation_probability * len(limits) / len(active)) if active else 0.
    for j in active:
        if rng.random() < probability:
            k = rng.randrange(limits[j])
            g[j] = k + (k >= g[j])
    return tuple(g)


def immigrant(rng, limits, active):
    """Uniform reset over active loci; every proposed immigrant is charged."""
    return tuple(rng.randint(0, upper) if j in active else 0 for j, upper in enumerate(limits))
