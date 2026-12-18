# Activity pilot (shadow measurement)

This pilot checks whether a lightweight foreground sampler improves the time
layer behind daily reviews and planner activity candidates. It does **not**
replace or write to `activity_logs`, and it does not generate planner
candidates yet. It runs beside the existing 15-minute observation and stores
raw samples under `logs/activity_pilot/` (git-ignored).

See [Activity Log 改善の方向性プラン](../activity-log/plan.md) for how the pilot
time layer fits into the overall direction.

## What is recorded

Every 10 seconds the sampler reads the frontmost application, its window title,
idle seconds, screen-lock state, and a monotonic input-event count. The active
application and window are resolved from the topmost normal on-screen window
(tiny helper windows and non-zero layers are ignored), with `NSWorkspace` only
as a fallback. This avoids stale application PIDs in a long-lived process. It
writes a row when the context changes, when idle crosses 60 seconds, or every
30 seconds as a heartbeat.

It does **not** take screenshots, run OCR, read the clipboard, or call an LLM.
Consequently the pilot data contains application names and window titles but no
screen contents. Delete `logs/activity_pilot/` to remove all pilot data.

## Commands

```bash
# Install and start the resident sampler (LaunchAgent)
make install-activity-sampler
make reload-activity-sampler

# Status and logs
make status-activity-sampler
tail -c 2000 logs/activity_pilot/sampler.log
# Startup/import errors (launchd wrapper)
tail -c 2000 /tmp/obsidian_activity_sampler.err

# One-shot smoke test (writes one row and exits)
uv run python -m obsidian_ai_hub.activity.sampler \
  --once --verbose --no-log-file --output-dir /tmp/activity_pilot_smoke

# Compare the pilot with planner records (read-only)
make activity-pilot-report
```

Stop and remove it with:

```bash
make disable-activity-sampler
rm -f ~/Library/LaunchAgents/jp.shipweb.obsidian-ai-hub.activity-sampler.plist
```

## Reading the report

`make activity-pilot-report` produces:

- daily active/passive/idle/away time, session count, longest focus block, and
  context switches per active hour;
- session length statistics (median, p90, max, and counts over 60/120 minutes);
- top applications by engaged time with their window-title missing percentage;
- coverage and boundary error against `planner_time_entries` (`manual` and
  `recurring`, `status='recorded'`) for **screen-inferable categories**;
- the same metrics for the current 15-minute `activity_logs` baseline.

Categories whose activity classification is disabled are excluded from the
main comparison. The seeded examples are sleep/naps, meals, bathing, and
grooming, because screen activity cannot infer them. They appear in a separate
reference table; low coverage there is expected. User-created categories are
also excluded when activity classification is off. The report also shows the
all-category number for continuity, but the screen-inferable comparison is the
one to judge.

The planner records are the closest available ground truth, but they are not
complete. An "undeclared" pilot session is therefore a candidate for review,
not automatically an error.

The report also includes the time-flow sections added for Activity Log
improvement:

- **アプリ・サイト別の時間**: foreground time split into active input,
  passive foreground display, idle, locked/away, and unknown. Browser windows
  map to known sites (YouTube, X) when the title makes it clear; otherwise the
  application name is used. Foreground display time is not treated as
  attention time.
- **短い切り替え・脱線**: engaged runs shorter than `--short-switch-seconds`
  (default 300s), with the previous and next app/site.
- **状態の時間帯別合計**: observation states aggregated by hour of day.
- **アプリ遷移と脱線のきっかけ候補**: frequent app/site transitions and the
  transitions that immediately precede short switches.
- **未申告時間と境界ずれ**: observed engaged time not covered by any planner
  entry, plus how far the observed activity boundaries shift from each record.
- **15分観測（activity_logs）との突き合わせ**: whether short switches had a
  nearby 15-minute observation of the same app/site, and how many existing
  screen summaries can be attached to pilot intervals (read-only, no new LLM
  calls).

## Tuning

The defaults are deliberately simple:

- `active_input`: idle under 60 seconds.
- `passive_engaged`: idle 60 seconds or more, but the app/title looks like
  reading, video, or a meeting.
- `idle_afk`: everything else.
- Samples without an application name are treated as `unknown`, not active
  input.
- Sessions merge the same app and window title within 5 minutes and require at
  least 60 seconds of engaged time.
- Intervals longer than 120 seconds are capped so a sleep or crash gap is not
  counted as work.

Adjust the thresholds from the analyzer without changing the raw data:

```bash
uv run python -m obsidian_ai_hub.activity.pilot_analysis \
  --active-idle-seconds 90 \
  --session-gap-seconds 600 \
  --format json
```

Add passive apps or window-title patterns with `--passive-app` and
`--passive-title`.

## Permissions

Window titles require macOS Screen Recording permission for the process that
runs the sampler. If `screen_capture=false` appears in `sampler.log`, grant
Screen Recording to the Python interpreter used by the LaunchAgent, then
restart it with `make restart-activity-sampler`. Application names and idle
state are still collected without that permission.
