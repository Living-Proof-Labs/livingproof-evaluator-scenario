# Report view

Each evaluated trial can emit both structured step metadata and a top-down
`path-map.svg` illustration beside its result file, paired with a self-contained
HTML view hosted by Living Proof Labs capability reports.

## What the scenario report view renders

When `livingproof-reporter` displays a scenario result inside its sandboxed
`livingproof-view/1` frame, the scenario view reads the result payload and the
accompanying `path-map.svg` file and renders:

1. **Overall scenario summary card** with `Passed`, `Missed`, or `Inconclusive`
   verdict badge, a met/missed/unverified step count tally, and the trial identifier.
2. **Recorded findings** when scenario checks fail or pre-check gates refuse grading
   (for example, when the robot does not fit the scenario bounds or the recorded world
   checksum cannot be verified).
3. **Top-down path map (`path-map.svg`)** drawn directly over the scenario world
   geometry:
   - World floors, walls (highlighted in the failure colour when touched), entrance,
     and exit line.
   - Dashed lateral-limit boundary lines along the nominal route polyline (and any
     required through-places such as a corner region).
   - Robot floor-plane trajectory with two-second tick marks (`2s`, `4s`, …).
   - A green checkmark at the exit when all checks pass, or numbered markers (`1`, `2`, …)
     at the timestamped trajectory points of missed checks together with a stop or
     departure callout (`Crossed exit`, `Left via …`, `Time limit`, `Ended early`, or
     `Simulation broke`).
   - Accessible `<title>` and `<desc>` elements naming start/end coordinates, duration,
     stop reason, and every missed check with its marker number and time.
4. **Per-step check cards** showing each step's plain `title`, one-line `description`,
   verdict badge, evaluator summary sentence, measured/limit/margin/time details,
   and a matching numbered badge pill (`1`, `2`, …) linking missed checks directly to
   their markers on the map.
5. **Footer** naming the scenario evaluator package version and linking to this manual
   via the reporter `open` message.

## Package wiring and security boundaries

- **Entry point**: `pyproject.toml` exposes `livingproof-scenario = "livingproof_evaluator_scenario"`
  under `[project.entry-points."livingproof.evaluator_views"]`.
- **Static assets**: `src/livingproof_evaluator_scenario/view/` ships `index.html`,
  `view.css`, and `view.js` with no external dependencies, no network access
  (`connect-src 'none'`), no `.svg` assets inside `view/`, and no `innerHTML` or
  inline HTML `style` attributes.
- **Colour theme compatibility**: `path-map.svg` paints strictly with the nine
  reporter colour variables (`--bg`, `--surface`, `--text`, `--muted`, `--border`,
  `--link`, `--pass`, `--fail`, `--inconclusive`) and hex fallbacks so light and dark
  themes switch without rebuilding the SVG; `view.css` adds `--font` with system-UI
  fallbacks.
- **Output naming**: Single-trial runs write `path-map.svg`; multi-trial runs write
  `<trial_id>-path-map.svg` beside each trial JSON and cite its SHA-256 digest in
  `inputs` under `"role": "evaluator-output"`. Ungraded early refusals and trials with
  no position trajectory emit no map file.

## Notes on the `livingproof-view/1` interface

Integrating against `livingproof-reporter` highlighted four small host-contract details
worth noting alongside downstream adoption work:

1. **Every child-to-parent message needs `protocol`**: The reporter host filters every
   incoming view message (`ready`, `read`, `rendered`, `resize`, `open`, `error`) on
   `data.protocol === "livingproof-view/1"`. Omitting `protocol` on `read` or
   `rendered` causes the host to drop the message silently and time out into the
   fallback table.
2. **Theme token keys omit `--` and use `theme.scheme`**: The reporter sends
   `theme.scheme` (`"light"` or `"dark"`) and `theme.tokens` keys without leading
   dashes (for example `"surface"` rather than `"--surface"`), so views normalize both
   forms when writing `:root` custom properties.
3. **Verbatim Content-Security-Policy element match**: `collect_views` checks for the
   exact single-line `<meta http-equiv="Content-Security-Policy" content="...">` string
   from `livingproof_reporter.views.CSP_META` before the first `<script>` tag (wrapping
   across lines or using a trailing `/>` is rejected).
4. **Evaluator output `title` and `description` on `msg.files`**: Current reporter
   `viewFiles` forwards `{path, url, role, mediaType, sha256}` without the artifact's
   `title` or `description`, so the scenario view prefers `svgFile.description` /
   `svgFile.title` when provided and falls back to the sanitized SVG's own `<title>`
   and `<desc>` text.
