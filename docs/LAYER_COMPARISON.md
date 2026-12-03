# Layer Comparison

Under the map of the race page (`/race/[id]`) and the daily page
(`/daily/[date]`), selecting two or more runners in the leaderboard opens a
comparison of their runs, layer by layer: a gap chart aligned on the map's
layer columns, and a detail panel for one layer. It answers "where did I
lose time against this runner, and why": a slower branch, or a slower
execution of the same zone.

The interface calls a layer a **depth**, numbered from 1 like the node
popup and the leaderboard; this doc and the code keep the graph's "layer"
(`graph_json`'s `layer`, 0-based).

## Where it shows

`MetroDagFull` renders it behind the opt-in `layerGaps` prop, which both
pages pass in the Map view only (Replay has its own timeline). It appears
wherever the full map already shows with highlights: a finished participant
while the race still runs, spectators under the map's visibility rules, and
finished races. With a single runner selected, a hint under the map invites
the viewer to select another. Overlays and cast scenes never pass the prop,
and follow mode ignores it.

Everything is derived on the client from data the full map already receives
(`graph_json`, every participant's `zone_history`, status and IGT), so the
comparison exposes nothing the map does not.

## Conventions

The computation lives in `web/src/lib/layer-gaps.ts` (pure, unit-tested).
Every DAG edge goes from layer L to layer L+1, so every runner crosses every
layer and the per-layer view is always defined.

- **Arrival** on a layer: the IGT of the runner's first history entry on a
  node of that layer. Revisits never create a second arrival (the same
  convention as the DNF ranking, see "Leaderboard Sorting" in
  `RACE_LIFECYCLE.md`).
- **Node taken**: the node the runner left the layer through, i.e. its last
  entry on that layer before arriving on the next one (the "cleared" notion
  of the zone stats in `STATS.md`). While the layer is still open, the
  latest node.
- **Time on a layer**: the next layer's arrival (the finish IGT for the last
  layer) minus this one. A detour counts on the layer where it happened.
- **Back-out**: when the node taken differs from the first node entered on
  the layer (the runner warped back and took another branch; about half the
  runners do it at least once per race). The detour runs from the layer's
  arrival to the first entry on the node taken.
- **Time through the node**: the next layer's arrival minus the first entry
  on the node taken. Equal to the time on the layer for a direct traversal;
  the post-detour part otherwise. This is what the field reference compares.
- **Deaths** of a layer: those of the entries recorded between its arrival
  and the next layer's, whatever layer their node belongs to. A death during
  a detour lands on the layer where the time was lost.
- **Holders** of a layer (relay races): who held the team's baton over the
  same window as its deaths, in play order: the holder at its arrival, then
  each new one an entry names (its `runner_id`, the holder who wrote it; a
  backtrack names nobody) or a recorded take names (`relay_takes`, on the
  entry of the zone the receiver restarts). A runner who comes back is listed
  again. A history without `runner_id` (a solo race, or one from before the
  server recorded runners) names nobody. Without take records (the relay
  beta), a swap shows where the receiver's first entry puts it: usually the
  restart zone's re-entry, on the layer where it happened. A receiver whose
  first entry is a layer's arrival crossed that layer's fog gate, so held the
  baton at the end of the layer before: the swap goes there.
- **Gap**: a runner's arrival minus the earliest arrival of the selected
  runners who reached that layer.
- **vs best**: time on the layer minus the shortest one in the selection,
  all nodes together.
- **Field reference** of a node: best, median and count of the time through
  the node of every participant of the race who left a layer through it.
  Disqualified participants are left out, so a cheat never sets the
  reference. A runner's field rank is 1 + the number of strictly faster
  samples.
- **Runner state on a layer**: done (left it), live (still on it, playing:
  time so far, no comparison), out (abandoned or disqualified on it: "DNF" or
  "DQ"), unknown (left it or finished, but the history missed when: "-").
- **Display**: gaps use the leaderboard's compact format (`+M:SS` under ten
  minutes, then `+Mm`, then `+HhMM`).
- **Inconsistent histories** (a layer first recorded after the next one, or
  missing): that layer is skipped for the runner, the line joins the
  neighbouring points, and the layer before it gets no time.
- **Rolled-back IGT** (a backup restore sets the clock back): a time that
  would come out negative is unknown ("-"), never a record, and a back-out
  whose detour would be negative is named without its duration.

## Chart

- x comes from the map's layout. A layer's entry sits on its fog gate,
  halfway between its column and the previous one; the start half a column
  before layer 0, the finish half a column after the last layer. The
  segment right under a node is therefore the time spent on that layer.
- y is linear from the top (0, the first of the selection) to the largest
  gap rounded up to a 1, 2, 5, 10, 20, 30 or 60 minute step (five intervals
  at most, one minute minimum).
- One line per selected runner in their player line color. Deaths show as
  the charter skull on the layer's segment (count beside it above one). A
  runner out of the race ends on a terminus bar; a playing runner's line
  stops at the entry of its current layer.
- On a relay race, a selected team's baton swaps show as a metro
  interchange on its line: a light disc ringed in the line's color, on each
  layer whose holders changed (`swapMarks`, from the layer's holders; a solo
  row has none). It sits on the line at the middle of the layer's segment. On
  an open layer (a playing team's current layer, an out team's last one) the
  line stops at the entry, and the ring stands just past its end, inside the
  layer's band and clear of an out team's terminus bar. Its tooltip lists
  each "Giver -> Taker" of the layer, one per line. A death skull on the
  same layer rises a few pixels, clear of the ring.
- The chart follows the map's horizontal pan and zoom. `ZoomableSvg` binds
  out its view: `zoom` and `panX`, plus how it renders layout units,
  `viewScale` (pixels per unit, measured on its own svg) and `viewOriginX`
  (where content x = 0 sits from its container's left edge, its centered
  crop included). The chart is exactly as wide as the map's container and
  places x with these, so it never copies the map's box rules (600px
  minimum, centering, crop): a phone crops the map, never the chart, whose
  y labels stay at its left edge. Column x comes from the layout itself
  (`DagLayout.layerX`). The chart does not capture the mouse wheel, so it
  never traps the page scroll: zoom on the map.

## Interactions

Hovering a column highlights it in fog, draws a fog guide on the map at the
same layer and fills the detail panel. Two pieces of state drive it in
`MetroDagFull`: the shown layer and the pinned one. The panel stays hidden
until the first hover of a comparison; after that, leaving the chart keeps
the last hovered layer on show (with its band and map guide), so it never
empties under the reader and the pointer can reach it. A click, a tap or an
arrow key pins a layer and shows it; the pointer can then explore other
columns, and leaving the chart brings the pin back. A second click or
Escape releases it and keeps it on show. Closing the comparison resets both.
With the chart focused, Left and Right move the pinned layer. Keys go
through `chartKey`; the chart calls `preventDefault` on the ones it
handles, and the leaderboard's window-wide Escape (which clears the
selection) ignores a prevented event, so releasing a pin takes one press
and clearing the selection a second. A node name in the panel opens the
map's node popup.

## Detail panel

One column per node the selection left the layer through, the fastest node
first: as many columns as nodes up to three (one or two nodes span the whole
width; a fourth, only possible on old seeds, wraps to a second row), and a
single column when the panel is narrower than 36rem.
The widths come from container queries on the panel, not the viewport: with
the chat open, the main column is far narrower than the screen. A runner row
fits on one line when its node column is at least 21rem wide, and wraps onto
two lines otherwise.

On a relay race, a line under each team row names its holders on the depth:
the holder alone, or, when the baton changed hands there, the chart's
interchange ring then the holders in play order ("Alice -> Bob"). It shows
in both modes of the switch below, and not at all when the history names
nobody.

A column's header is the node's name, a "Boss:" line listing the boss(es)
actually fought there when the seed randomizes bosses (the same rule as the
node popup: shown whenever `randomized_bosses` is set; one line, cut with an
ellipsis, the full list in its tooltip and in the popup the name opens),
then the field reference.

### Boss kill / Depth time switch

When at least one column of the shown depth is a `boss_arena` or `major_boss`
node that has a recorded kill in the field, the header carries a "Boss kill"
/ "Depth time" switch (right-aligned; the header wraps at phone width).
"Boss kill" is the default, and the choice holds across depths until the
comparison closes, which resets it. It never appears on the final boss depth:
`final_boss` nodes are not kill nodes, their kill being the run's end.

In kill mode the decision is per column, and column order never changes. A
boss column with at least one kill in the field becomes a kill column: its
time is the first kill's IGT minus the first entry on the node in the whole
history (the Boss tab of `/stats` uses the same anchor), its head
reads "kill", and its reference line "kill best X, median Y, N runners" comes
from the field's kills (not its depth times). "vs best" is against the
fastest kill among the selected runners, all kill columns of the depth
together, as depth times compare across the depth's nodes: a runner reads
what their boss cost against the quickest kill next to it. A kill is never
compared to a depth time, so a depth column keeps the selection's best
depth time as its reference. The field rank stays the kill's rank in the
field's kills on that node. A kill belongs to its node's depth:
a runner who left the boss unbeaten for a deeper depth and came back to kill
it has the detour in that time, never a time from the re-entry. A boss
column with no kill yet, and every non-boss column, stays a depth column.
Rows are sorted by kill time; a runner without a recorded kill shows `-`, a
live runner its time so far in italics,
and DNF / DQ, deaths, entry gaps and back-out notes are unchanged. "Depth
time" restores the plain panel.

## Performance

`raceStore` delivers a `player_update` about every second per playing
runner. The comparison reads the map's own narrowed copy of the
participants (`pathParticipants`, which also compares status and a
non-playing runner's IGT, i.e. a finish time), so live ticks rebuild
nothing. When it does change,
`buildTimelines` hands back each runner's previous timeline while that
runner's history array (replaced, never edited in place), status and finish
time hold, so one runner's new zone rebuilds one timeline. A relay team's
holders come with its timeline, and their names from a map kept while the
members' id/name pairs hold. The panel reads
the ticking participants only while it shows a playing runner's current
depth, for that runner's time so far. Pan and zoom move the lines through
one SVG group transform, and only reposition the death skulls, the swap
rings and axis labels.
