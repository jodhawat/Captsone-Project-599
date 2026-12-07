# Process Log: Dhruvi Jodhawat

## AI tools used

I used Claude Code as my implementation assistant throughout the project: I set the direction and checked the results, and it wrote and debugged most of the code. The application itself uses NVIDIA NIM (nemotron-3-ultra).

## Development narrative

I chose to build a CSV repair agent because I have worked with datasets before and found cleaning inconsistent data quite tedious. I wanted to see how much of that process an AI agent could handle on its own, while still giving users control over changes.

I set up the NVIDIA account and API key, and the application was deployed locally using Docker. The first live run on December 4 exposed two problems: the agent was not informed about remaining duplicate rows, and the command allowlist blocked cat data.csv, wasting the model's execution budget. Both issues were fixed and tested again. When the live model ignored all six injection attacks, harder attacks and a scripted model were introduced to properly test the guardrails.

## AI-generated code attribution

Claude generated most of the source code, tests, evaluation scripts, and documentation under my direction. No code was directly copied from external sources.

## Verification narrative

The verification included 37 passing offline tests, comparing single-attempt and self-correcting results across 12 tables, and testing container security and persistence. One interesting finding from the live execution was how a seemingly small command restriction prevented the agent from inspecting the CSV and completing its task efficiently.

## What I learned

I initially thought that a model refusing malicious instructions was enough to demonstrate security. This project helped me understand the difference between a reliable model and a secure application. The guardrails need to work even when the model makes the wrong decision.
