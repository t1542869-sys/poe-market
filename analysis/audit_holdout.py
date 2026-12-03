"""Read-only audit of the temporal holdout used by the published research model."""

import argparse
import json
from pathlib import Path

from analysis.feedback import PRIOR, eligible_labels, loss, temporal_split


def audit(state, as_of, minimum=30):
    scopes = []
    for scope, source in sorted(state['labels'].items()):
        rows = eligible_labels(source, as_of)
        pivot, train, holdout = temporal_split(rows) if rows else (None, [], [])
        enough = min(len(train), len(holdout)) >= minimum
        result = dict(scope=json.loads(scope), eligible=len(rows), pivot=pivot,
                      train=len(train), holdout=len(holdout),
                      status='audit_ready' if enough else 'insufficient_samples')
        active = state.get('active', {}).get(scope)
        if active and active['activated_at'] <= as_of:
            result['active_model'] = active['id']
        if enough:
            result['fixed_prior_loss'] = loss(holdout, PRIOR)
            result['flat_baseline_loss'] = sum(abs(row['target']) for row in holdout) / len(holdout)
        scopes.append(result)
    return dict(as_of=as_of, minimum_per_split=minimum, scopes=scopes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    state = json.loads((args.directory / 'feedback.json').read_text())
    stamp = json.loads((args.directory / 'manifest.json').read_text())['as_of']
    print(json.dumps(audit(state, stamp), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
