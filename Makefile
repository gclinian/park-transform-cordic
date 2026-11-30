# Entry points of the park_core project.  `make` (or `make help`) lists them.
#
# Every recipe runs in bash and sources env.sh itself, so the targets work from
# a fresh shell.  Simulator and synthesis scratch goes to build/; committed
# measurements go to results/.  A new target documents itself with a
# "## description" comment after its name, which `make help` lists.

SHELL         := /bin/bash
.SHELLFLAGS   := -e -o pipefail -c
.DEFAULT_GOAL := help

# Simulator of `make test`: vcs runs the full regression, xrun the
# cross-simulator subset (tests marked cross_sim, default configurations).
SIM ?= vcs
# Extra pytest arguments, e.g. PYTEST_ARGS="-k lut256 -x".
PYTEST_ARGS ?=
# Interpreter that creates .venv when uv is not installed.
PYTHON ?= python3.12
# Concurrent Design Compiler runs of `make synth`.
JOBS ?= 8

ENV          := source env.sh &&
# Logs name the repository as "." instead of its absolute location.
PORTABLE     := sed -e "s|$$PARK_ROOT|.|g"
TEST_RESULTS := results/tests

.PHONY: help setup gen gen-check test figures figures-check synth synth-report demo demo-model clean

help: ## list the targets and variables
	@echo "targets:"
	@awk 'BEGIN { FS = ":.*## " } /^[a-z][a-z-]*:.*## / { printf "  %-14s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)
	@echo "variables:"
	@echo "  SIM=vcs|xrun  simulator of 'make test' (now: $(SIM))"
	@echo "  PYTEST_ARGS   extra pytest arguments for 'make test'"
	@echo "  JOBS=N        concurrent Design Compiler runs of 'make synth' (now: $(JOBS))"

setup: ## create .venv and install requirements.txt from binary wheels only
	if command -v uv >/dev/null; then \
	    [ -x .venv/bin/python ] || uv venv --python 3.12 .venv; \
	    uv pip install --python .venv/bin/python --only-binary :all: -r requirements.txt; \
	else \
	    [ -x .venv/bin/python ] || $(PYTHON) -m venv .venv; \
	    .venv/bin/python -m pip install --only-binary :all: -r requirements.txt; \
	fi

gen: ## regenerate rtl/gen/park_const_pkg.sv and params/constants.json
	$(ENV) python scripts/gen_constants.py

gen-check: ## fail if the committed generated constants are stale
	$(ENV) python scripts/gen_constants.py --check

test: ## run the regression on SIM and record it in results/tests/*_<SIM>.*
	mkdir -p $(TEST_RESULTS)
	$(ENV) python -m pytest -v --sim=$(SIM) --record=$(TEST_RESULTS) $(PYTEST_ARGS) 2>&1 \
	    | $(PORTABLE) | tee $(TEST_RESULTS)/pytest_$(SIM).log

figures: ## redraw the architecture and timing diagrams in docs/figures
	$(ENV) python docs/figures/make_figures.py

figures-check: ## fail if a committed diagram is stale or breaks the layout rules
	$(ENV) python docs/figures/make_figures.py --check

synth: ## run both Design Compiler campaigns (about an hour), then synth-report
	$(ENV) python syn/run_synth.py sweep --jobs $(JOBS)
	$(ENV) python syn/run_synth.py common --jobs $(JOBS) --period-ns auto
	$(MAKE) synth-report

synth-report: ## rebuild results/synth (tables, checks, figures) from the reports in build/syn
	$(ENV) python syn/parse_reports.py
	$(ENV) python syn/check_synth.py
	$(ENV) python syn/plot_synth.py

demo: ## closed-loop robot joint with the RTL simulator in the loop; writes results/robot
	$(ENV) python -m robot.run_demo --backend rtl

demo-model: ## the same closed loop with the integer model instead of a simulator
	$(ENV) python -m robot.run_demo

clean: ## remove build/ (simulator and synthesis scratch) and Python caches
	rm -rf build .pytest_cache
	find . -path ./.venv -prune -o -type d -name __pycache__ -prune -exec rm -rf {} +
