"""Compatibility launcher for existing registrations. All handling lives in hook.py."""
import json
import sys
from hook import run

if __name__ == '__main__':
    try:
        print(json.dumps(run(sys.argv[1], json.load(sys.stdin))))
    except Exception:
        print('{}')
