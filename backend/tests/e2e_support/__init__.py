"""Test doubles for the end-to-end stack (docker-compose.ci.yml only; never in the runtime image).

The stub gateway stands in for Bifrost and the LLM providers, and the fixture search and fetcher
stand in for the web, so the UI can be driven end to end without LLM quota or internet access.
"""
