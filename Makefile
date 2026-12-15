PY ?= python

.PHONY: install up up-detach down status reset test test-unit gate-m1

install:            ## editable install + dev deps
	$(PY) -m pip install -e ".[dev]"

up:                 ## start collector + 4 services + UI (foreground, Ctrl-C stops)
	$(PY) -m mock_erp up

up-detach:
	$(PY) -m mock_erp up --detach

down:
	$(PY) -m mock_erp down

status:
	$(PY) -m mock_erp status

reset:
	$(PY) -m mock_erp reset

test-unit:
	$(PY) -m pytest tests/unit -q

test:               ## unit + e2e (e2e boots its own isolated stack on ports 18100+/14318)
	$(PY) -m pytest tests -q

gate-m1:            ## Milestone-1 exit criteria against a running stack (make up-detach first)
	$(PY) -m erp_qa.cli gate m1 --runs 5 --tree

.PHONY: journeys fetch-data baseline-m2
journeys:           ## regenerate the generated golden journeys
	$(PY) journeys/generate_golden.py

fetch-data:         ## download pinned OCEL 2.0 / RCAEval / ScreenSpot-Pro subsets into data/external
	$(PY) -m benchmarks.datasets.fetch

baseline-m2:        ## static baseline on clean + every fault injector (stack must be up; ~25 min)
	$(PY) -m benchmarks.run_baseline --clean-repeats 3 --mutation-repeats 2
