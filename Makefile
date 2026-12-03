# Entry points of the park_core project.  `make` (or `make help`) lists them.
#
# Every recipe runs in bash and sources env.sh itself, so the targets work from
# a fresh shell.  Simulator and synthesis scratch goes to build/; committed
# measurements go to results/.  A new target documents itself with a
# "## description" comment after its name, which `make help` lists.
#
# `make all` regenerates every committed result from an empty build/, and
# `make check` runs every inexpensive consistency check.  The steps of
# `make all`, in dependency order, and what each reads from an earlier step
# (docs/DESIGN.md section 8 has the same table):
#
#   step           writes                   reads from earlier steps
#   gen-check      (nothing)                rtl/gen, params/constants.json against their generator
#   netlists       build/syn/gls (DC)       results/synth as committed (the netlists' periods)
#   test           results/tests (VCS)      build/syn/gls (the gate-level netlists)
#   test-xrun      results/tests (Xcelium)  build/syn/gls
#   synth          results/synth            results/tests/summary_vcs.csv (observed cycles)
#   demo           results/robot            results/synth (achieved clocks, areas, tie thresholds)
#   gls            results/gls              results/synth (periods, rows, thresholds),
#                                           results/robot (the traces of the duty workloads)
#   pnr            results/pnr              results/synth (rows, achieved clocks, thresholds)
#   accuracy       results/accuracy         results/synth (areas, area tie threshold)
#   cycle          results/cycle            results/synth (clocks, thresholds), results/robot
#   figures        docs/figures             results/synth, results/pnr, results/tests
#   check          (nothing)                everything above
#   reproducibility  results/REPRODUCIBILITY.md  the commit make all started from, build/all
#
# The regression runs first: it reads only committed results, consistent at
# the starting commit (its stale-input tests check that), and synthesis reads
# its observed cycle counts.  Every later step reads only steps before it.

SHELL         := /bin/bash
.SHELLFLAGS   := -e -o pipefail -c
.DEFAULT_GOAL := help

# Simulator of `make test`: vcs runs the full regression, xrun the
# cross-simulator subset (tests marked cross_sim: the default configurations,
# rfold14, rpipe14 and the four 14u4 rows).
SIM ?= vcs
# Extra pytest arguments, e.g. PYTEST_ARGS="-k lut256 -x".
PYTEST_ARGS ?=
# Interpreter that creates .venv when uv is not installed.
PYTHON ?= python3.12
# Concurrent Design Compiler runs of `make synth` and `make netlists`.
JOBS ?= 8
# Concurrent place-and-route runs of `make pnr`.
PNR_JOBS ?= 4

ENV          := source env.sh &&
# Logs name the repository ".", the interpreter "python" and the Python
# installation "<venv>" / "<python>" instead of their absolute locations.
PORTABLE     := python scripts/portable_log.py
TEST_RESULTS := results/tests
# `make test` records here first and copies to TEST_RESULTS only if pytest
# recorded (it does not without the simulator), so the committed log survives.
TEST_STAGE   := build/test_record

.PHONY: help setup gen gen-check test figures figures-check sweep accuracy accuracy-report \
        cycle cycle-report synth synth-report netlists gls pnr pnr-report demo demo-report demo-model \
        summary summary-check report report-check slides slides-check media media-check clean \
        all check reproducibility reproducibility-report

help: ## list the targets and variables
	@echo "targets:"
	@awk 'BEGIN { FS = ":.*## " } /^[a-z][a-z-]*:.*## / { printf "  %-16s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)
	@echo "variables:"
	@echo "  SIM=vcs|xrun  simulator of 'make test' (now: $(SIM))"
	@echo "  PYTEST_ARGS   extra pytest arguments for 'make test'"
	@echo "  JOBS=N        concurrent Design Compiler runs of 'make synth' (now: $(JOBS))"
	@echo "  PNR_JOBS=N    concurrent place-and-route runs of 'make pnr' (now: $(PNR_JOBS))"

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
	rm -rf $(TEST_STAGE)/$(SIM) && mkdir -p $(TEST_STAGE)/$(SIM) $(TEST_RESULTS)
	if $(ENV) python -m pytest -v --sim=$(SIM) --record=$(TEST_STAGE)/$(SIM) $(PYTEST_ARGS) 2>&1 \
	        | $(PORTABLE) | tee $(TEST_STAGE)/$(SIM)/pytest_$(SIM).log; then status=0; else status=$$?; fi; \
	if [ -f $(TEST_STAGE)/$(SIM)/summary_$(SIM).json ]; then \
	    cp $(TEST_STAGE)/$(SIM)/*_$(SIM).* $(TEST_RESULTS)/; \
	else \
	    echo "make test: nothing recorded, $(TEST_RESULTS) left as it was" >&2; \
	fi; \
	exit $$status

figures: ## redraw docs/figures: diagrams, their CSV records and README (reads results/synth, results/pnr)
	$(ENV) python docs/figures/make_figures.py

figures-check: ## fail if an SVG, PNG (by pixel), CSV or README in docs/figures is stale or breaks the layout rules
	$(ENV) python docs/figures/make_figures.py --check

sweep: accuracy ## the brief's name for the accuracy and precision sweep

accuracy: ## accuracy sweep of all five architectures and schedule variants on the RTL (VCS); writes results/accuracy
	$(ENV) python -m experiments.accuracy run
	$(MAKE) accuracy-report

accuracy-report: ## rebuild results/accuracy: word-length model study, synthesis join, tables, figures, README (no simulator)
	$(ENV) python -m experiments.accuracy wordlength
	$(ENV) python -m experiments.accuracy report

cycle: ## cycle behaviour (continuous, gaps, resets), waveforms, unrolling, workload; writes results/cycle
	$(ENV) python -m experiments.cycle
	$(ENV) python -m experiments.cycle_gaps
	$(ENV) python -m experiments.waveform
	$(ENV) python -m experiments.workload
	$(ENV) python -m experiments.cycle_unroll
	$(ENV) python -m experiments.cycle_readme

cycle-report: ## rebuild results/cycle from the committed logs and today's results/synth, results/robot (no simulator)
	$(ENV) python -m experiments.cycle --from-logs
	$(ENV) python -m experiments.cycle_gaps --from-logs
	$(ENV) python -m experiments.waveform --from-extract
	$(ENV) python -m experiments.workload
	$(ENV) python -m experiments.cycle_unroll
	$(ENV) python -m experiments.cycle_readme

synth: ## every Design Compiler campaign, the regression netlists and the X-start check (hours), then synth-report
	$(ENV) python syn/run_synth.py sweep common hold inputs extension xinit --jobs $(JOBS)
	$(ENV) python syn/run_synth.py netlists --jobs $(JOBS)
	$(ENV) python syn/check_xinit.py
	$(MAKE) synth-report

synth-report: ## rebuild results/synth (tables, checks, figures, README) from the reports in build/syn
	$(ENV) python syn/parse_reports.py
	$(ENV) python syn/check_synth.py
	$(ENV) python syn/analyse_synth.py
	$(ENV) python syn/plot_synth.py
	$(ENV) python syn/write_readme.py

netlists: ## the gate-level netlists make test simulates (netlists and xinit campaigns, 7 configurations, a few minutes)
	$(ENV) python syn/run_synth.py xinit netlists --jobs $(JOBS)

gls: ## gate-level simulation and activity-based power of five designs and two hold ablations (8 jobs per step); writes results/gls
	$(ENV) python syn/gls/netlists.py
	$(ENV) python syn/gls/functional.py
	$(ENV) python syn/gls/timing.py
	$(ENV) python syn/gls/sdf_check.py
	$(ENV) python syn/gls/power.py
	$(ENV) python syn/gls/compare.py
	$(ENV) python syn/gls/plot.py
	$(ENV) python syn/gls/report.py

pnr: ## place and route the five default designs (IC Compiler, PrimeTime, PrimePower; hours), then pnr-report
	$(ENV) python pnr/run_pnr.py ladder --jobs $(PNR_JOBS) --fresh
	$(ENV) python pnr/run_pnr.py ladder --campaign ladder_nomargin --impl-margin-ns 0 --jobs $(PNR_JOBS) --fresh
	$(ENV) python pnr/run_pnr.py ladder --campaign repeat --at-common-of ladder --jobs $(PNR_JOBS) --fresh
	$(ENV) python pnr/run_pnr.py ladder --campaign perturb_m049 --at-common-of ladder --impl-margin-ns 0.049 --jobs $(PNR_JOBS) --fresh
	$(ENV) python pnr/run_pnr.py ladder --campaign perturb_m051 --at-common-of ladder --impl-margin-ns 0.051 --jobs $(PNR_JOBS) --fresh
	$(ENV) python pnr/probe_flow.py --jobs $(PNR_JOBS)
	$(ENV) python pnr/gls_pnr.py --random 4000
	$(ENV) python pnr/power_pnr.py
	$(MAKE) pnr-report

pnr-report: ## rebuild results/pnr from build/pnr (without it: only what results/synth feeds), then check it
	$(ENV) python pnr/parse_pnr.py
	$(ENV) python pnr/render_layout.py
	$(ENV) python pnr/write_readme.py
	$(ENV) python pnr/check_pnr.py

# Cores of `make demo` (each with the RTL simulator in the loop, plus a fault
# run) and the ones animated; the report step reads them from the record.
DEMO_CONFIGS := lut256 fold14 pipe14 rfold14 rpipe14
DEMO_ANIMATE := lut256 rfold14

demo: ## robot joint with the RTL of every default core in the loop, then demo-report; writes results/robot
	$(ENV) python -m robot.run_demo --backend rtl --configs $(DEMO_CONFIGS) --animate $(DEMO_ANIMATE)

demo-report: ## rebuild results/robot's metrics, tables, figures and animations from its traces and results/synth (no simulator)
	$(ENV) python -m robot.report

demo-model: ## the same closed loop with the integer model instead of a simulator; writes build/robot-model, never results/robot
	$(ENV) python -m robot.run_demo --backend model --configs $(DEMO_CONFIGS) --animate $(DEMO_ANIMATE) --out build/robot-model

# Deliverables built from the committed measurements (no EDA tool needed).
# `summary` joins every track's results into results/summary (one table per
# configuration, the Pareto analysis, the claims of report/claims.py); it
# stops when the tracks describe different RTL or a claim no longer holds.
summary: ## join results/* into results/summary: design table, Pareto tables and figures, claims, README
	$(ENV) python -m analysis

summary-check: ## fail if results/summary differs from what `make summary` builds
	$(ENV) python -m analysis --check

# `report` evaluates every claim of report/claims.py on results/summary and
# writes report/REPORT.md (from report/REPORT.template.md), the generated
# blocks of README.md and the measured blocks of docs/related_work.md; it
# stops when a claim no longer holds. `python -m report claims` lists them.
report: summary ## make summary, then report/REPORT.md and the generated blocks of README.md and docs/related_work.md
	$(ENV) python -m report

report-check: summary-check ## fail if a claim no longer holds, or the report, README or related work is stale or has a broken link
	$(ENV) python -m report --check

# `slides` builds the narrated deck slides/park_transform.pptx from the claims
# of report/claims.py: the slides, their speaker notes (the narration with
# its time budget), a preview image of every slide (slides/preview), the
# narration in English and Traditional Chinese (slides/script*.md) and the
# records of every number and figure. It stops when a claim no longer holds or
# a claim a slide relied on now states something else. No EDA tool is needed.
slides: report ## make report, then the narrated deck slides/park_transform.pptx, its previews and narration scripts
	$(ENV) python -m slides.build_slides

slides-check: report-check ## fail if the deck, previews or scripts are stale, or a slide breaks a rule (fit, fonts, timing, numbers)
	$(ENV) python -m slides.build_slides --check

# `media` draws the shareable images of docs/media (hero, design space,
# rotator), puts a caption band on the robot animation of the smallest core
# (arm.gif, arm.mp4), records every number drawn (docs/media/numbers.csv) and
# writes the drafts of posts for X and LinkedIn into social/ (not committed),
# all from the claims of report/claims.py. It stops when a claim no longer
# holds, a claim an image or post relied on now states something else, or an
# image or draft breaks a rule (size, legibility, numbers, post length).
media: report ## make report, then docs/media (images, captioned animation, README) and the post drafts in social/
	$(ENV) python -m analysis.media

media-check: report-check ## fail if docs/media is stale or an image or post draft breaks a rule
	$(ENV) python -m analysis.media --check

# ---- everything, and every inexpensive check --------------------------------
# The steps of `make all` (table at the top); test-xrun is `make test SIM=xrun`.
ALL_STEPS  := gen-check netlists test test-xrun synth demo gls pnr accuracy cycle figures check
ALL_DIR    := build/all
ALL_RECORD := $(ALL_DIR)/steps.csv

all: ## every result from an empty build/, in dependency order (hours: each step's time of the last run is in results/REPRODUCIBILITY.md), then check and compare
	@if [ -d build ] && [ -n "$$(ls -A build)" ]; then \
	    echo "make all starts from an empty build/; run 'make clean' first" >&2; exit 2; fi
	mkdir -p $(ALL_DIR)
	git rev-parse HEAD > $(ALL_DIR)/start_commit
	echo "step,command,start_utc,end_utc,wall_s,exit_status" > $(ALL_RECORD)
	for step in $(ALL_STEPS); do \
	    case $$step in \
	        test) args="test SIM=vcs";; \
	        test-xrun) args="test SIM=xrun";; \
	        *) args=$$step;; \
	    esac; \
	    start=$$(date -u +%s); \
	    if $(MAKE) --no-print-directory $$args; then status=0; else status=$$?; fi; \
	    end=$$(date -u +%s); \
	    echo "$$step,make $$args,$$(date -u -d @$$start +%FT%TZ),$$(date -u -d @$$end +%FT%TZ),$$((end - start)),$$status" \
	        >> $(ALL_RECORD); \
	    if [ $$status -ne 0 ]; then echo "make all: step $$step failed (exit $$status)" >&2; exit $$status; fi; \
	done
	$(MAKE) --no-print-directory reproducibility

check: ## every inexpensive check: constants, figures, layout, synthesis, stale inputs, model tests (no simulator)
	$(ENV) python scripts/gen_constants.py --check
	$(ENV) python docs/figures/make_figures.py --check
	$(ENV) python pnr/check_pnr.py
	$(ENV) python -m pytest -q -p no:cacheprovider -m "not rtl" $(PYTEST_ARGS)

reproducibility: ## compare results/ and docs/figures with the commit make all started from (build/all)
	$(ENV) python scripts/reproducibility.py compare --before "$$(cat $(ALL_DIR)/start_commit)" \
	    --steps $(ALL_RECORD)
	$(MAKE) --no-print-directory reproducibility-report

reproducibility-report: ## rewrite results/REPRODUCIBILITY.md from its CSV files and scripts/reproducibility_notes.csv
	$(ENV) python scripts/reproducibility.py report

clean: ## remove build/ (simulator and synthesis scratch) and Python caches
	rm -rf build .pytest_cache
	find . -path ./.venv -prune -o -type d -name __pycache__ -prune -exec rm -rf {} +
