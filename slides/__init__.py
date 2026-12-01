"""The narrated deck of park_core, built from the registry of claims.

``slides.content`` holds what the slides and the narration say (templates
with no number of their own), ``slides.numbers`` resolves their numbers from
``report.claims``, ``slides.figures`` draws the figures for the slide,
``slides.layout`` writes the deck and its previews from one layout
description, ``slides.rules`` checks the rules of the course and of the
project, and ``slides.build_slides`` runs it all (``make slides``,
``make slides-check``).
"""
