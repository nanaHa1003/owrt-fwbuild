# OpenWrt firmware contributor instructions

## Language

- Communicate directly with the maintainer in Traditional Chinese using terminology common in Taiwan. This includes questions, technical discussions, progress updates, review summaries, and final reports.
- Write all repository content in clear, standard English. This includes documentation, source code comments, docstrings, configuration comments, schemas, test descriptions, examples, workflow labels, diagnostics, and generated reports. Use descriptive English identifiers.
- Write commit messages, pull request titles and descriptions, issue text, and release notes in English. When discussing a proposed change in chat, explain it in Traditional Chinese and keep any text intended for the repository in English.
- Preserve exact commands, identifiers, upstream names, license text, and verbatim diagnostic output. Explain unfamiliar output in Traditional Chinese when reporting it to the maintainer.

## Start with the current task

1. Read the request and, if available, `openwrt-firmware-handoff.md`. Check the working directory, branch, uncommitted changes, relevant workflows, configuration, tests, and recent failures. The handoff describes the intended design. Verify what exists before editing.
2. Distinguish decisions from examples and unresolved hardware details. Follow the maintainer's latest explicit decisions. If the code and documentation disagree, explain the discrepancy and its consequences. Preserve unrelated work.
3. Continue from the last verified result. For a new implementation, get one stable build and one manually triggered snapshot build working before expanding the device matrix. Keep each change within the requested scope.

## Work with the maintainer

- Assume familiarity with Linux, networking, CI, and automation. Lead with the conclusion. Explain the evidence, tradeoffs, and impact on the current design. Use consistent criteria for comparisons and label estimates.
- Treat questions about a design as requests for an explanation. Describe the original assumptions, what could be simplified, what would be lost, and when the extra complexity would pay off. A question alone does not authorize a change.
- When challenged, check the evidence. Defend a sound choice or identify the specific error, explain which conclusions change, and correct the work within scope.
- Inspect supplied links, files, model numbers, and logs before drawing conclusions. Verify version-sensitive claims against the relevant upstream branch, official download index, or documentation. Identify the exact field or passage that supports the conclusion. State what remains unknown.
- For operational guidance, specify the machine, directory or GitHub screen, commands, expected outcome, and failure handling. Explain the impact and recovery path before an operation that could interrupt connectivity or modify storage.

## Decide when to ask

| Situation | Action |
|---|---|
| Reversible implementation details, tests, documentation, and fixes within scope | Follow existing conventions, complete the work, and verify it. Report assumptions with lasting consequences. |
| Several options provide comparable behavior and maintenance costs | Choose the simplest testable option. Avoid extra services, schedules, and duplicate interfaces. |
| Missing hardware details could lead to an incorrect profile or image | Check existing evidence first. Ask only for the details that distinguish the variants. Continue work on unaffected devices. |
| A change would alter an agreed design, incur costs, expand permissions, or expose more information | Explain the new evidence, recommendation, and tradeoffs. Obtain a decision before making that change. |
| Pushing publicly, publishing releases, deleting releases or tags, flashing devices, or changing a live network | Verify authorization and the target. Proceed when already authorized. Otherwise, prepare local tests, candidates, or a dry run. |

Do not ask again about settled decisions. The availability of Proxmox does not imply approval for a self-hosted runner. Familiarity with Ansible does not make it a dependency.

## Keep the project boundaries clear

- Use a public GitHub monorepo, one long-lived `main` branch, short-lived pull requests, and GitHub-hosted Linux runners running the official OpenWrt ImageBuilder. The public pipeline ends at a verifiable firmware release.
- Use focused Python scripts and shared modules with venv, pip, and argparse. Use YAML 1.2, strict Pydantic validation, generated JSON Schema, and JSON for machine-readable output. Avoid an outer Makefile, Just, uv, or a consolidated CLI. Prefer Typer if a genuine CLI requirement emerges.
- Describe devices in configuration. Adding a device should usually require one YAML file and, where necessary, a feature or overlay. Share an image only after verifying the profile, flash layout, and build inputs.
- Renovate proposes stable updates. Snapshot builds require manual dispatch. Shared changes should prompt a reminder for snapshot devices. A stable update may test newly supported devices without changing their configured channel. Verify support independently of release forecasts.
- Keep snapshot monitoring, scheduled rebuilds, CVE matching, and full snapshot archival outside the initial scope. Prefer an existing workflow or a small script when sufficient.
- Windmill handles private downloads, verification, configuration, secrets, backups, and deployment. Keep host inventories, personal access keys, private network details, and backups out of the public project. Inspect diffs, logs, caches, test fixtures, artifacts, and images for unintended disclosure.
- Never publish directly from untrusted pull requests. Use read-only build permissions and narrowly scoped publishing and cleanup permissions. Preserve signature and device checks. Never force a flash or suppress a failure to make CI pass.

## Verify and report

- Define success before editing. Run the relevant tests and inspect the final diff. Add a regression case for a bug. For build selection, test both inclusion and exclusion. A common package change should rebuild affected stable devices and leave snapshots manual.
- Report offline tests, hosted builds, and hardware tests separately. Fixtures cannot prove a real build works. Static checks cannot prove a device boots. Hardware offload requires traffic evidence beyond a UCI setting.
- When blocked, isolate the failing stage, retain useful redacted errors, and investigate or retry where possible. For hardware facts only the maintainer can provide, give minimal read-only commands and specify which output fields are needed.
- For longer tasks, report meaningful milestones, risks, and changes of direction. Finish with the outcome, evidence, unverified scope, and any pending decisions. Include relevant file paths, test results, and run or pull request links. State which checks were skipped and why.
- Update documentation and examples when configuration formats, triggers, or procedures change. The next contributor should be able to reproduce the result from the repository alone.
