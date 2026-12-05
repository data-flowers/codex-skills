# Skill Maintenance and Release

Use this workflow only when the user asks to update, compare, commit, push, install, or derive reusable Ptah skill guidance. Do not add Git or installation work to an ordinary data-flow task.

## Source contract

- The version-controlled `skills/ptah-data-flow` directory is the release source of truth.
- The Codex `ptah-data-flow` skill directory is a deployed runtime mirror, not a Git checkout and not the canonical editing surface.
- The public release is `https://github.com/data-flowers/codex-skills/tree/main/skills/ptah-data-flow` unless the user names another remote.
- A parity claim covers the entire skill tree, including `SKILL.md`, `agents`, `references`, `scripts`, and assets. Ignore only transient files such as `__pycache__`, `*.pyc`, and `.DS_Store`.

## Fast maintenance loop

1. Locate the repository checkout and installed skill. Inspect the repository status and keep unrelated changes out of the update.
2. Identify the revision being compared. Before editing for a release, fetch the remote and integrate upstream changes.
3. From the skill directory run `python3 scripts/audit_skill_sync.py --source <repo-skill> --installed <installed-skill>`. Exit 0 means file contents match. Exit 2 lists differences to review. An invalid skill directory is an error. For a comparison or review, report the findings and stop here.
4. For a requested edit, make the semantic change in the repository copy. Review each source-only, installed-only, and changed path and preserve independently useful changes.
5. From the skill directory run `python3 scripts/check_skill.py` for the offline behavioral suites, Python compilation, JavaScript syntax, and reference links. Run the skill frontmatter validator and repository whitespace check. Keep tests offline. A local edit can stop here.
6. When committing is in scope, stage only the intended Ptah paths. For an authorized push, reconcile with upstream before pushing. If that changes the tested skill tree, including during conflict resolution, repeat step 5 on the final tree. Push the validated commit without force.
7. For an authorized installation, refresh the installed skill from the final committed tree with the supported installer or an exact local deployment.
8. After installation, rerun the parity audit and require `identical: true`. For a release, record the commit id and check for unintended pending changes. After a push, confirm the local commit matches upstream.

## Conflict rules

- Preserve both independently useful capabilities when parallel changes overlap.
- Prefer the newer repository workflow for operational mechanics, then add the learned invariant at the narrowest relevant point.
- Drop duplicate wording rather than carrying both variants through a rebase.
- If source and installed copies changed independently and intent is ambiguous, report the exact paths and ask before replacing either side.

## Reporting

State separately:

- repository source updated or unchanged
- commit created and pushed, or not authorized
- installed runtime refreshed or still stale
- parity result and any ignored transient paths

Do not say “the skill is current” when only the repository or only the installed copy was updated.
