"""Explicit USD estimate provenance; never relabel an undeclared provider unit."""
def estimate_usd(usage):
    if 'cost_usd' in usage:
        return {'estimated_cost_usd':usage['cost_usd'],'cost_currency_basis':'provider_cost_usd'}
    if usage.get('currency')=='USD' and 'cost' in usage:
        return {'estimated_cost_usd':usage['cost'],'cost_currency_basis':'provider_declared_USD'}
    if 'cost' in usage and 'currency' not in usage:
        # Owner explicitly supplied the V2 baseline as USD in the V3 brief.
        # This is a comparable project estimate, not verified Chabokan billing.
        return {'estimated_cost_usd':usage['cost'],'cost_currency_basis':'owner_V3_USD_declaration_unverified_by_provider'}
    return {}
