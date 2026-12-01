"""Deliverables of park_core built from the committed measurements.

``report.claims`` is the one registry of claims: every number and every
comparative statement of the summary README, the final report
(``report/REPORT.md``), the generated blocks of ``README.md`` and the measured
blocks of ``docs/related_work.md`` comes from a claim evaluated on the joined
design table when the deliverable is built (``report.claims_report`` adds the
report's own claims to it). ``report.provenance`` carries each number's
source file; ``report.build`` writes and checks the deliverables
(``python -m report``, ``make report``, ``make report-check``).
"""
