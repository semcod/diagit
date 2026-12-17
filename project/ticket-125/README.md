# Ticket 125: Route Diagit advisories through api.oqllm.com

- **ID**: ticket-125
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-17

## Goal and scope

Complete the api.oqllm.com routing for Diagit after ticket-124: replace SubLLM/LiteLLM advisory routing with the OQLLM OpenAI-compatible chat endpoint and the existing bearer credential lookup.

## Acceptance criteria

- [x] AC-01: Diagit advisory calls use https://api.oqllm.com/v1/chat/completions with qwen3.5:4b and fail closed to advisory_unavailable.
- [x] AC-02: Tests, mypy, ruff and the full suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
