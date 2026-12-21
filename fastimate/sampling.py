import numpy as np


def draw(sizes, fraction, method, rng):
    if method == "srs":
        sizes = {0: sum(sizes.values())}
    elif method != "stratified":
        raise ValueError("Неизвестный метод выборки")
    total = sum(sizes.values())
    budget = min(total, max(1, round(total * fraction)))
    quotas = {h: min(2, size) for h, size in sizes.items()}
    remaining = budget - sum(quotas.values())
    if remaining < 0:
        raise ValueError("Недостаточный бюджет для дисперсии. Увеличьте долю.")
    deficits = {
        h: max(0, budget * size - quotas[h] * total) for h, size in sizes.items()
    }
    denominator = sum(deficits.values())
    if remaining:
        for h in quotas:
            quotas[h] += remaining * deficits[h] // denominator
        order = sorted(
            quotas, key=lambda h: (-(remaining * deficits[h] % denominator), h)
        )
        for h in order[: budget - sum(quotas.values())]:
            quotas[h] += 1
    ids = {
        h: np.sort(rng.choice(size, quotas[h], replace=False)) + 1
        for h, size in sizes.items()
    }
    return sizes, ids
