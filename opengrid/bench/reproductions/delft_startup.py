"""Apply the current blade-minimum policy to native one-step Delft comparisons."""

import argparse
import hashlib
import json
from decimal import Decimal
from pathlib import Path


BLADE_COOLING_LIMIT_K = Decimal('0.000010')
DELFT_METHODS = {
    'aeb9042fbcfe9ff21d256398856463de3daafbfcd5bb80c8c1a88167441a5021',
    'dadf6214a96dde8681fa53370f05b98de98e90c48e0ee590953332caa1ff5d9c',
}


def assess(report):
    """Reclassify just the blade-to-blade comparison in the two original protocols."""
    if report['method'] not in DELFT_METHODS or not report['seven_controls_identical']:
        raise ValueError('Expected a matched native Delft one-step comparison')
    decision = report['decision']
    checks = dict(decision['checks'])
    rows = list(zip(report['stock_physical']['planes'], report['candidate_physical']['planes'],
                    decision['matched_thermal'], strict=True))
    if len(rows) != 2 or len(checks) != 9:
        raise ValueError('Incomplete two-row Delft control')
    blade_changes = []
    both_rows_healthy = True
    for stock, revised, previous in rows:
        change = Decimal(str(revised['wall_min'])) - Decimal(str(stock['wall_min']))
        blade_changes.append(float(change * 1_000_000))
        thermal = dict(previous, wall_matched=change >= -BLADE_COOLING_LIMIT_K)
        both_rows_healthy = both_rows_healthy and all(thermal.values())
    checks['wall_and_whole'] = both_rows_healthy
    return {'passed': all(checks.values()), 'checks': checks, 'blade_change_microkelvin': blade_changes,
            'allowed_blade_cooling_microkelvin': float(BLADE_COOLING_LIMIT_K * 1_000_000),
            'stock_native_flows_kg_per_s_m': report['stock_physical']['native_mass'],
            'revised_native_flows_kg_per_s_m': report['candidate_physical']['native_mass']}


def replay(run_dir):
    raw = (run_dir / 'read-01.json').read_bytes()
    witness = json.loads((run_dir / 'independent-readback.json').read_bytes())
    digest = hashlib.sha256(raw).hexdigest()
    if witness['sha256'] != digest:
        raise ValueError('Independent native readback belongs to a different comparison')
    report = json.loads(raw)
    if witness['fresh_updates_returned'] != report['native_updates']:
        raise ValueError('Native update count differs from the independent readback')
    return dict(assess(report), source_sha256=digest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path, help='Native Delft run containing both readbacks')
    result = replay(parser.parse_args().run_dir)
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result['passed'] else 1)
