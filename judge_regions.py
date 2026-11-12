#!/usr/bin/env python3
"""
Judge script for shard-02; reads files and returns regions for each comment with fields for line numbers.
Not intended for production; just to get the correct evidence strings for judging.
"""

import json
import subprocess
import re
import base64
from pathlib import Path

def gh_api_content(repo, path, sha):
    cmd = f'gh api "repos/{repo}/contents/{path}?ref={sha}" --jq .content'
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if r.returncode != 0:
        return "", f"ERROR: {r.stderr.strip()}"
    enc = re.sub(r'\s+', '', r.stdout.strip())
    return enc, ""

def region_lines(content, line_no, radius=10):
    lines = content.splitlines()
    start = max(0, line_no - radius)
    end = min(len(lines), line_no + radius + 1)
    return '\n'.join(f"{i+1}|{lines[i]}" for i in range(start, end))

def main():
    rows = []
    with open('/Users/alex/Downloads/Projects/Review-Agent/data/iterations/week15-v13-full/blind-shards/shard-02.jsonl') as f:
        for line in f:
            rows.append(json.loads(line.strip()))

    for r in rows:
        repo = r['repo']; sha = r['repo_head_sha']
        for c in r['comments']:
            enc, err = gh_api_content(repo, c['path'], sha)
            if err:
                region = f"ERROR {err}"
            else:
                try:
                    content = base64.b64decode(enc).decode('utf-8')
                    region = region_lines(content, c['line'])
                except Exception as e:
                    region = f"ERROR decode {e}"

            print(f"{repo}|{r.get('number','')}|{c['comment_index']}|{c['path']}:{c['line']}|{c['title']}|{region}")

if __name__ == "__main__":
    main()