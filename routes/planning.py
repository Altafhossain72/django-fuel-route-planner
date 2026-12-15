"""Pure fuel-plan assembly; no HTTP, Django, cache, or provider access."""
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_UP
from .engine import (CAPACITY, RECOMMENDATION_CORRIDOR, MPG, NoFuelPlan, _identity,
                     baseline_plan, estimated_consumed_cost, optimize)


def fewer_stops(distance, candidates, origin_price, minimum_stops, minimum_cost):
    """Bounded greedy subset search; not a globally optimal stop-count guarantee."""
    if not minimum_stops or len(minimum_stops) > 20:
        return None
    budget = min(Decimal('1.00'), Decimal(str(minimum_cost))*Decimal('0.005')).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
    limit = Decimal(str(minimum_cost)) + budget
    # The heuristic only removes selected stops. Index their original records
    # once, retaining CSV precision without rescanning the entire corridor.
    selected = {_identity(stop) for stop in minimum_stops}
    original = {}
    for candidate in candidates:
        key = _identity(candidate)
        if key in selected:
            original.setdefault(key, candidate)
    chosen = minimum_stops
    chosen_cost = Decimal(str(minimum_cost))
    while len(chosen) > 1:
        options = []
        records = [original[_identity(stop)] for stop in chosen]
        for index, remove in enumerate(chosen):
            subset = records[:index] + records[index+1:]
            try:
                candidate_stops, cost, _ = optimize(distance, subset, origin_price)
            except NoFuelPlan:
                continue
            if len(candidate_stops) < len(chosen) and Decimal(str(cost)) <= limit:
                options.append((len(candidate_stops), Decimal(str(cost)), str(remove.get('id', '')), candidate_stops))
        if not options:
            break
        _, chosen_cost, _, chosen = min(options, key=lambda item: item[:3])
    if len(chosen) >= len(minimum_stops):
        return None
    for number, stop in enumerate(chosen, start=1):
        stop['stop_number'] = number
    return {'total_purchase_cost_usd': float(chosen_cost), 'fuel_stops': chosen,
            'stop_count': len(chosen), 'stops_avoided': len(minimum_stops)-len(chosen),
            'additional_cost_usd': float(chosen_cost-Decimal(str(minimum_cost))),
            'additional_cost_limit_usd': float(budget),
            'method': 'greedy removal heuristic; route-only, detours unmeasured'}


def plan_fuel(distance_miles, candidates, origin_price):
    eligible = [station for station in candidates if station['offset_miles'] <= RECOMMENDATION_CORRIDOR]
    stops, total, remaining = optimize(distance_miles, eligible, origin_price)
    for number, stop in enumerate(stops, start=1):
        stop['stop_number'] = number
    alternative = fewer_stops(distance_miles, eligible, origin_price, stops, total)
    baseline = baseline_plan(distance_miles, eligible, origin_price)
    baseline['difference_from_optimized_usd'] = float(
        Decimal(str(baseline['total_purchase_cost_usd'])) - Decimal(str(total)))
    initial = (Decimal(str(CAPACITY)) * Decimal(str(origin_price))).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    en_route = sum((Decimal(str(stop['cost'])) for stop in stops), Decimal('0.00'))
    return {'fuel_stops': stops, 'initial_tank_cost_usd': float(initial),
            'fuel_purchased_en_route_usd': float(en_route), 'total_fuel_purchase_cost_usd': total,
            'estimated_fuel_consumed_gallons': round(distance_miles / MPG, 3),
            'estimated_fuel_consumed_cost_usd': estimated_consumed_cost(distance_miles, origin_price, total),
            'estimated_fuel_remaining_gallons': remaining, 'fewer_stops_plan': alternative,
            'baseline_comparison': baseline,
            'fuel_balance_validation': 'route-only; station access distances are not measured'}
