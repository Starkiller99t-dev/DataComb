## What changed and why

## How it was checked
- [ ] `make lint` and `make test`
- [ ] `make eval` (analyst) and `make bench` (messy-file benchmark) if detectors or the analyst changed
- [ ] No cell that was right before cleaning is made wrong (the benchmark reports "made worse: 0")
