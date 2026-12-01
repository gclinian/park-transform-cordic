"""Cross-track analysis of park_core: the joined design table and the Pareto analysis.

`python -m analysis` (``make summary``) reads the committed measurements under
``results/`` and writes ``results/summary/``: one row per configuration
(``designs.csv``) joining what every track measured, its column dictionary,
the Pareto tables and figures generated from it, the claims of
``report/claims.py`` evaluated on it, and the README. ``--check`` rebuilds
into a scratch directory and fails when a committed file differs.

Modules:

* ``sources``: every file read, with its SHA-256; the RTL revision each
  results directory records, checked against the checkout and each other.
* ``thresholds``: the one function that reads the synthesis variation
  thresholds below which a difference is a tie.
* ``join``: the joined design table and its column dictionary.
* ``pareto``: dominance and Pareto fronts with ties.
* ``tables``: the derived tables (fronts, cheapest qualifying points, the
  five default designs).
* ``figures``: the figures, drawn from the derived tables.
* ``readme``: ``results/summary/README.md``.
* ``build``: the command line.
"""
