# Batch operation guidance

roc-programmer-batch.py is the production batch wrapper. Use the shared root
skills/mu2e-roc-programmer/SKILL.md and references/commands-and-catalog.md for the
current selection, catalog, preview/execute and reset behavior. This package
contains source and dependency metadata; firmware images and compiled cores must
be supplied separately. Never treat information/discovery calls as state-preserving
without consulting that skill's link preparation and DTC reset semantics.
