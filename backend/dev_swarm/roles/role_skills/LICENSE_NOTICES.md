# Open-Source Skill Attribution & Licenses

`dev-swarm` bundles curated engineering skills privately inside `role_skills/` so subagents receive zero global skill bloat and load only the exact skill needed for their role and card stage.

## Upstream Sources

1. **Superpowers Skills (`writing-plans`, `test-driven-development`, `systematic-debugging`, `receiving-code-review`, `verification-before-completion`)**
   - Repository: `https://github.com/obra/superpowers`
   - Copyright (c) 2025 Jesse Vincent
   - License: **MIT License**

2. **Anthropic Official Skills (`frontend-design`)**
   - Repository: `https://github.com/anthropics/skills` (`skills/frontend-design`)
   - License: **Apache License 2.0**

3. **Hermes Agent Built-in Skills (`claude-design`, `dogfood`)**
   - Repository: `https://github.com/NousResearch/hermes-agent`
   - `claude-design`: Author `BadTechBandit` — **MIT License** (adapted concisely for non-interactive subagent prototype execution)
   - `dogfood`: Author `Teknium / Hermes Agent` — **MIT License**

4. **Dev Swarm Original Skills (`repo-recon`)**
   - Purpose-built read-only codebase topology and migration readiness checklist for `dev-swarm`.
