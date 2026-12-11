# Skills installed (project-local, .opencode/skills/)

Installed 2026-12-11 by copying upstream skill directories verbatim into
`.opencode/skills/<id>/`. OpenCode precedence: project `.opencode/skills`
overrides global sources, so `unslop` here overrides the older global copy.

| Source repo | Commit | What was copied | Skills |
|---|---|---|---|
| https://github.com/nextlevelbuilder/ui-ux-pro-max-skill | 95b29e8302d486bb41278b3e0d3602637d7e059a | `.claude/skills/*` (ui-ux-pro-max `scripts/tests/` dropped) | banner-design, brand, design, design-system, slides, ui-styling, ui-ux-pro-max (7) |
| https://github.com/mattpocock/skills | 26fa27ad68141638ee4bc87a99b37dbca79a13da | `skills/productivity/wait-what/` only (user-linked file) | wait-what (1) |
| https://github.com/emilkowalski/skills | 8191efe18fc813cc77854c0b7dc10960d18130fa | `skills/*` | 23 skills (animate, apple-design, emil-design-eng, ...) |
| https://github.com/dietrichgebert/ponytail | 14f133a35df6c6e629faaec19135c0aa79d05665 | `skills/*` | ponytail, ponytail-audit, ponytail-debt, ponytail-gain, ponytail-help, ponytail-review (6) |
| https://github.com/miqdadbadjuber/anti-slop | aff9f88931fd0b168d4d350e6a94c17cd9682c7e | `skills/*` | antislop, antislop-code, antislop-copywriting, antislop-human, antislop-layoutmobile, antislop-pixel, antislop-ui (7) |
| https://github.com/heydamir/unslop | 896748a3220f50b16070b065941d9abba9e9b4f3 | `skills/unslop/` | unslop (1) |

Total: 44 skills, each with SKILL.md verified on disk.

Notes:
- Ponytail plugin (`@dietrichgebert/ponytail`) was already installed in the
  global OpenCode config (`~/.config/opencode/opencode.json`, verified with
  `opencode plugin list`). No duplicate project plugin entry was added;
  only its skills were vendored here.
- `unslop` also exists globally at `~/.agents/skills/unslop` with a
  different (older) SKILL.md hash; the project copy above wins in this repo.
- Update route: re-clone each repo at a new commit and re-copy the same
  source paths, then bump the commit in this table.

Duplicate requests ignored: emilkowalski/skills was listed twice, installed once.
