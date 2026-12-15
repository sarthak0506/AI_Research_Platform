"""ResearchOS security evaluation runner (spec §16.5). Runs only inside the isolated
``researchos-sec`` Compose project, against synthetic users and fixture pages, and writes a
results file that ``make security-import`` posts to the main API."""
