#!/usr/bin/env python3
"""Automated validation of gt_composition.py classifier against human audit.

Compares classifier output on 50 randomly sampled issues vs human labels.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.gt_composition import classify as classify_gt_issue


def load_human_audit(audit_path: Path) -> dict[str, str]:
    """Load human audit labels from JSONL file."""
    audit = {}
    for line in audit_path.read_text().strip().split('\n'):
        if line.strip():
            record = json.loads(line)
            key = f"{record['repo']}#{record['number']}:{record['issue_id']}"
            audit[key] = record['human_label']
    return audit


def load_issues(input_path: Path) -> list[dict]:
    """Load issues from cohort JSONL."""
    issues = []
    for line in Path(input_path).read_text().strip().split('\n'):
        if line.strip():
            record = json.loads(line)
            for gt in record.get('gt_issues', []):
                key = f"{record['repo']}#{record['number']}:{gt['id']}"
                text = (gt.get('title', '') or '') + ' ' + (gt.get('description', '') or '')
                issues.append({
                    'key': key,
                    'text': text,
                    'classifier': classify_gt_issue(text),
                    'human': None,  # to be filled by audit
                })
    return issues


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", default="data/iterations/week15-cohort-v13-glm-low-conf05-v9.jsonl",
                    help="Input cohort JSONL with gt_issues")
    ap.add_argument("--audit", default="data/audit/human_labels.jsonl",
                    help="Human audit labels JSONL")
    ap.add_argument("--sample-size", type=int, default=50,
                    help="Number of issues to sample for validation")
    ap.add_argument("--output", default="data/audit/classifier_validation.jsonl",
                    help="Output validation results JSONL")
    args = ap.parse_args(argv)

    # Load issues
    issues = load_issues(Path(args.input))
    print(f"Loaded {len(issues)} issues from cohort")

    # Sample issues for validation
    if len(issues) > args.sample_size:
        sampled = random.sample(issues, args.sample_size)
    else:
        sampled = issues
    print(f"Sampled {len(sampled)} issues for validation")

    # Load human audit if available
    audit_path = Path(args.audit)
    audit = {}
    if audit_path.exists():
        audit = load_human_audit(audit_path)
        print(f"Loaded {len(audit)} human audit labels")

    # Run validation
    results = []
    for issue in sampled:
        classifier_label = issue['classifier']
        human_label = audit.get(issue['key'], 'unknown')
        
        results.append({
            'key': issue['key'],
            'classifier': classifier_label,
            'human': human_label,
            'agrees': classifier_label == human_label if human_label != 'unknown' else None,
        })

    # Compute agreement
    with_human = [r for r in results if r['agrees'] is not None]
    if with_human:
        agreement = sum(1 for r in with_human if r['agrees']) / len(with_human)
        print(f"Agreement on {len(with_human)} audited issues: {agreement:.1%}")

    # Save results
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(
        '\n'.join(json.dumps(r) for r in results) + '\n'
    )
    print(f"Results saved to {args.output}")

    return 0


if __name__ == "__main__":
    sys.exit(main())