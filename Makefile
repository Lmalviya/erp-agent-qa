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

.PHONY: journeys fetch-data baseline-m2 calibrate-m3 eval-m3 impact-m3 rca-m4 rcaeval-m4 rca-llm-local-m4 eval-m5 report-m5 tier2-shadow-m5
journeys:           ## regenerate the generated golden journeys
	$(PY) journeys/generate_golden.py

fetch-data:         ## download pinned OCEL 2.0 / RCAEval / ScreenSpot-Pro subsets into data/external
	$(PY) -m benchmarks.datasets.fetch

baseline-m2:        ## static baseline on clean + every fault injector (stack must be up; ~25 min)
	$(PY) -m benchmarks.run_baseline --clean-repeats 3 --mutation-repeats 2

calibrate-m3:       ## Tier-1 shadow calibration on the clean system (stack must be up)
	$(PY) -m benchmarks.grounding_calibration

eval-m3:            ## static vs dom_only vs hybrid on clean + every mutation (stack must be up; ~45 min)
	$(PY) -m benchmarks.run_m3_eval

impact-m3:          ## impact agent vs keyword vs random (stack must be up; ~1 min)
	$(PY) -m benchmarks.run_impact_eval

rca-m4:             ## RCA agent vs baselines on every non-passing fault run (stack must be up; ~14 min)
	$(PY) -m benchmarks.run_rca_eval

rcaeval-m4:         ## RCAEval RE1-OB / RE3-OB / RE3-SS service localisation (~3 min)
	$(PY) -m benchmarks.run_rcaeval_eval

OLLAMA_MODEL ?= huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF:Q4_K_M
rca-llm-local-m4:   ## Raw-log LLM baseline on a local Ollama model, replaying m4_rca_v2 runs (needs `ollama serve`; ~1.7 h on 4 CPU cores)
	$(PY) -m benchmarks.run_rca_llm_eval --model $(OLLAMA_MODEL)

eval-m5:            ## M5 suite: static vs dom_only vs hybrid+RCA, 3 seeds, + impact (stack + ollama up; ~2.6 h on 4 cores)
	$(PY) -m benchmarks.run_eval --seeds 0 1 2

report-m5:          ## rebuild the M5 tables from benchmarks/results/m5_eval.json (seconds)
	$(PY) -m benchmarks.report --in m5_eval

tier2-shadow-m5:    ## Tier-2 VLM accuracy on clean-suite decisions, literal selector = truth (stack + ollama up; ~30 min on CPU)
	$(PY) -m benchmarks.tier2_shadow
