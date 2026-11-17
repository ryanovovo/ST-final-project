"""Independently verify the saved Issue #12 measurements using AST and pstats.

Sources are read from the commit recorded in the report, not the working tree,
so the check keeps passing after the engine changes. Requires that commit in
the local git history.
"""
import ast
import hashlib
import json
from pathlib import Path
import pstats
import subprocess

root = Path(__file__).resolve().parent.parent
report_path = root / 'benchmarks/results/issue-12-profile.json'
report = json.loads(report_path.read_text())
commit = report['environment']['git_commit']


def source_at_commit(name):
    return subprocess.run(['git', 'show', f'{commit}:{name}'], cwd=root,
                          check=True, capture_output=True).stdout


expected_cases = {('sma_cross', 10000), ('sma_cross', 100000), ('sma_cross', 1000000),
                  ('bracket_orders', 10000), ('bracket_orders', 100000)}
assert {(r['workload'], r['bars']) for r in report['results']} == expected_cases
for name, sha in report['environment']['source_sha256'].items():
    assert hashlib.sha256(source_at_commit(name)).hexdigest() == sha, name
profiler_hash = hashlib.sha256((root / 'benchmarks/profile_engine.py').read_bytes()).hexdigest()
assert profiler_hash == report['environment']['profiler_sha256']

# Independently classify pstats by AST line ranges, rather than code.co_qualname.
ranges = []
for name in ('backtesting/backtesting.py', 'backtesting/_util.py', 'benchmarks/run_baseline.py'):
    tree = ast.parse(source_at_commit(name))
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            group = None
            if name.endswith('/backtesting.py'):
                if node.name in ('_Broker', 'Order', 'Trade', 'Position'):
                    group = 'broker'
                elif node.name == 'Strategy':
                    group = 'strategy'
                elif node.name == 'Backtest':
                    run = next(n for n in node.body if isinstance(n, ast.FunctionDef) and n.name == 'run')
                    ranges.append((name, run.lineno, run.end_lineno, 'python_loop'))
            elif node.name in ('_Data', '_Array', '_Indicator'):
                group = 'data_array'
            elif node.name in ('SmaCrossover', 'BracketOrders', 'NoOp'):
                group = 'strategy'
            if group:
                ranges.append((name, node.lineno, node.end_lineno, group))


def group_for(key):
    filename, line, _ = key
    return next((group for path, start, end, group in ranges
                 if filename.endswith('/' + path) and start <= line <= end), 'python_other')


checks = []
for result in report['results']:
    assert len(result['uninstrumented_s']['runs']) == 3
    assert len(result['profiles']) == 2
    for profile in result['profiles']:
        assert profile['fingerprint'] == result['fingerprint']
        assert profile['trades'] == result['trades']
        path = root / profile['profile_path']
        stats = pstats.Stats(str(path))
        buckets = {name: 0. for name in profile['exclusive_s']}
        for key, (_, _, self_s, _, callers) in stats.stats.items():
            buckets[group_for(key)] += self_s
            if key[0] == '~':
                for caller, values in callers.items():
                    group = group_for(caller)
                    if group != 'python_other':
                        buckets[group] += values[2]
                        buckets['python_other'] -= values[2]
        for name, seconds in buckets.items():
            assert abs(seconds - profile['exclusive_s'][name]) < 1e-8, (path, name)
        assert abs(stats.total_tt - profile['profile_total_s']) < 1e-8
        assert abs(sum(buckets.values()) - stats.total_tt) < 1e-8
        assert min(buckets.values()) >= 0
        assert abs(profile['amdahl_infinite'] - 1 / (1 - profile['broker_fraction'])) < 1e-10
        checks.append({'profile': profile['profile_path'], 'status': 'passed',
                       'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
output = {'status': 'passed', 'cases': len(report['results']),
          'uninstrumented_runs': 15, 'profiled_runs': 10,
          'checks': ['source hashes', 'profiler hash', 'output fingerprints',
                     'independent AST/pstats attribution', 'exclusive totals', 'Amdahl formula'],
          'profiles': checks}
(root / 'benchmarks/results/issue-12-verification.json').write_text(json.dumps(output, indent=2) + '\n')
print(json.dumps(output, indent=2))
