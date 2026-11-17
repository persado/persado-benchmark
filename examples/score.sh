#!/usr/bin/env bash
# Any language works as a baseline: read JSON on stdin, print a JSON list of scores.
#   persado-benchmark run history.csv --baseline mine="cmd:./examples/score.sh"
python3 -c 'import json,sys; d=json.load(sys.stdin); print(json.dumps([len(v["text"]) for v in d["variants"]]))'
