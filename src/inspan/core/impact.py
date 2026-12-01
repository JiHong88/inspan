#!/usr/bin/env python3
"""Reverse confirmed-Edge impact candidates. Not a change executor.

Thin entry point over the Core Query API. It takes the `.inspan` store directory
and prints the same JSON as `inspan impact [--changed-path p] [--include-suggested]`.
"""
import argparse
import json
from pathlib import Path
from .query import ModelQuery


def impact(project_dir, root, changed_paths=None, include_suggested=False):
    return ModelQuery(project_dir).impact(root, changed_paths, include_suggested=include_suggested)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('project_dir',type=Path);p.add_argument('node_id')
    p.add_argument('--changed-path',action='append',dest='changed_paths')
    p.add_argument('--include-suggested',action='store_true')
    args=p.parse_args(argv)
    print(json.dumps(impact(args.project_dir,args.node_id,args.changed_paths,args.include_suggested),
                     ensure_ascii=False,indent=2))


if __name__=='__main__':main()
