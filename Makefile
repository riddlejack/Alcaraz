.PHONY: setup lint test reproduce-small reproduce-tier reproduce-current reproduce-v5 check results-figure benchmarks numbers

UV ?= uv

setup:
	$(UV) sync --locked --group dev

lint:
	$(UV) run ruff check .
	$(UV) run ruff format --check .

test:
	$(UV) run pytest

reproduce-small:
	$(UV) run tennislab reproduce-small

reproduce-tier:
	$(UV) run tennislab reproduce-small --scenario tier

# The previous version on the tier sample, then the current Alcaraz on its run root: the
# all-tier table, the all-tier model and the pool (synthetic data only).
reproduce-current:
	$(UV) run tennislab reproduce-small --scenario current

# Alcaraz 5.0 end-to-end replay, 3-family fit, heads, and symmetry check (MIT synthetic data).
reproduce-v5:
	$(UV) run tennislab reproduce-small --scenario v5

check: lint test numbers reproduce-small reproduce-tier reproduce-current reproduce-v5

# Render the README and benchmark SVG figures directly from committed JSONs (stdlib only).
results-figure:
	python3 tools/render_results_figure.py
	python3 tools/render_readme_figures.py

# Product benchmark JSONs from the archive result files named in docs/benchmarks/sources.json
# (hash-verified). Needs the research archive: TENNISLAB_ARCHIVE=<archive root>; the current
# version's results also TENNISLAB_RESEARCH=<archive checkout holding them>.
benchmarks:
	$(UV) run python tools/build_benchmark_aggregates.py --archive-root "$(TENNISLAB_ARCHIVE)" \
		$(if $(TENNISLAB_RESEARCH),--root research="$(TENNISLAB_RESEARCH)")

# Every number on the README and the benchmark pages must come from a committed JSON
# (docs/numbers.json). Pages with a template in docs/templates are rendered with --render.
numbers:
	$(UV) run python tools/check_readme_numbers.py
