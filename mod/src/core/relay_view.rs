//! Relay races: what the overlay says about the baton. Pure: strings are
//! built once per received `RelayInfo` (and once per displayed second of an
//! offline holder's countdown) and cached; the drawing only reads them.
//! Nothing is measured or drawn here.

use std::time::Duration;

use crate::core::protocol::{ParticipantStatus, RelayInfo, RelayMember, RelayRole};
use crate::core::relay_menu::{availability, MENU_AUTO_CLOSE};

/// Title of the holder's menu.
pub const MENU_TITLE: &str = "PASS THE BATON";
/// Label of the panel's relay line, before the runner's own counter.
pub const PANEL_LABEL: &str = "RELAY";
/// Replaces a hold prompt or the menu's key hints while a request the
/// server has not answered is in flight.
pub const REQUEST_TEXT: &str = "Waiting for the server";
/// Replaces the take prompt while the runner is not yet ready to take: not
/// at the Roundtable Hold with both locks asserted, or on a wrong save.
pub const NOT_READY_TEXT: &str = "Not ready yet: wait at the Roundtable Hold.";
/// Replaces the take prompt while the runner would be ready but for the
/// verdict of its save's token, still to come.
pub const CHECKING_SAVE_TEXT: &str = "Not ready yet: checking your save.";
/// Replaces the take prompt while the runner would be ready but for its
/// save's token, whose check cannot end by itself.
pub const SAVE_CHECK_FAILED_TEXT: &str = "Save check failed: reload your save.";
/// Replaces every key hint while the baton key is unbound (`relay = "none"`
/// in the config): the player is told what to do, no key is named.
pub const UNBOUND_TEXT: &str = "No baton key bound: set `relay` in the config";
/// The line under "BATON PASSED TO <RUNNER>" while the giver is on its way
/// to the Roundtable Hold, and the plain waiting banner's line while a
/// waiting runner is (`RaceMachine::relay_wait_line`).
pub const RETURNING_TEXT: &str = "Returning to the Roundtable Hold...";
/// Title of the waiting banner of a runner at or over the team's cap: the
/// baton cannot come back to them while the cap holds (it rises when a
/// member leaves the team, and the plain title comes back with it).
pub const QUOTA_TITLE: &str = "QUOTA REACHED";
/// The detail of a free baton's or an offline holder's banner for a runner
/// at the cap: no take is offered them.
pub const AT_CAP_TEXT: &str = "You are at your cap.";
/// The status line of a take request the server never answered.
pub const NO_ANSWER_TEXT: &str = "No answer to the take request";

/// The line of a take request in flight: from the holder it was aimed at, or
/// a free baton's (`None`). Built once, when the request is sent.
pub fn taking_line(holder: Option<&str>) -> String {
    match holder {
        Some(name) => format!("Taking the baton from {name}..."),
        None => "Taking the baton...".to_string(),
    }
}
/// One pulse of a pulsing line: full, down to `PULSE_MIN`, full again.
pub const PULSE_PERIOD: Duration = Duration::from_millis(1200);
/// The faintest a pulsing line gets: it never vanishes.
pub const PULSE_MIN: f32 = 0.35;
/// Stands for a name the server left empty or did not send.
const UNKNOWN_NAME: &str = "A teammate";
const UNKNOWN_HOLDER: &str = "The holder";
/// Stands for the holder on the leaderboard row of a playing team that names
/// none.
pub const FREE_HOLDER: &str = "free";

/// Color family of a block's title; the drawing maps it to the overlay's
/// colors (fog: purple, brass: gold, ember: danger, verdigris: success).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum BlockTone {
    Fog,
    Brass,
    Ember,
    Verdigris,
}

/// The permanent top-centre banner of a waiting runner.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct WaitBanner {
    pub tone: BlockTone,
    pub title: String,
    pub line: String,
    /// May be empty: the drawing then draws no detail line.
    pub detail: String,
    /// The detail is the hold prompt. The hold's bar itself is the team
    /// list's: a press opens the list over this banner.
    pub hold_bar: bool,
}

/// One teammate of the menu as it reads on screen.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MenuRow {
    pub participant_id: String,
    pub name: String,
    /// The counter ("2/5 zones") or, for one who cannot receive, the reason.
    pub right: String,
    pub available: bool,
}

/// A waiting runner's team list, opened by the baton key: who is in, where
/// the baton is and each member's count.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TeamList {
    /// The team's name in upper case.
    pub title: String,
    /// Every member still in the race, in the server's order, the runner
    /// included ("Roger (you)"). `right` is always the counter; `available`
    /// false dims a member not in game (offline, or not ready and not the
    /// holder); the runner's own row is never dimmed.
    pub rows: Vec<MenuRow>,
    /// The row highlighted as where the baton is; `None` for a free baton
    /// nobody holds.
    pub holder_id: Option<String>,
    /// Why the runner cannot take the baton however long it waits (no fresh
    /// save, at the cap), or empty.
    pub lasting_note: String,
    /// The offline holder's countdown ("The baton can be taken in 42 s"), or
    /// empty.
    pub wait_note: String,
    /// The hint while the take is offered.
    pub take_hint: String,
    /// The hint otherwise.
    pub close_hint: String,
}

/// Everything the overlay says about a relay runner's baton. The default is
/// the empty view: the renderer draws no relay line, banner or menu.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct RelayView {
    /// The runner's own counter on the panel's relay line ("you 2/5 zones").
    /// Empty when nothing relay-specific is shown, and when the team does not
    /// list the runner: the line is then not drawn.
    pub own_count: String,
    /// The key hint at the end of that line ("F8 pass", "F8 take"), or empty.
    pub baton_hint: String,
    /// A waiting runner's hint when the key would only show the team ("F8
    /// team"), or empty.
    pub list_hint: String,
    pub wait: Option<WaitBanner>,
    /// The menu's teammates, in the server's order; drawn while it is open.
    pub rows: Vec<MenuRow>,
    pub menu_hint: String,
    /// Why the menu has nobody to pick, or empty.
    pub menu_note: String,
    /// A waiting runner's team list; `None` for the holder.
    pub team: Option<TeamList>,
}

fn gone(status: ParticipantStatus) -> bool {
    matches!(
        status,
        ParticipantStatus::Finished
            | ParticipantStatus::Abandoned
            | ParticipantStatus::Disqualified
    )
}

fn name_of(member: &RelayMember) -> &str {
    if member.name.trim().is_empty() {
        UNKNOWN_NAME
    } else {
        &member.name
    }
}

fn counter(member: &RelayMember, cap: u32) -> String {
    format!("{}/{} zones", member.zones, cap)
}

/// The runner's own counter, the same whatever its role; empty when the
/// team does not list the runner.
fn own_counter(me_entry: Option<&RelayMember>, cap: u32) -> String {
    me_entry
        .map(|m| format!("you {}", counter(m, cap)))
        .unwrap_or_default()
}

/// The giver's banner from the flip until it is blocked (`PassedBanner`):
/// the recipient's name in the title, the return to the Roundtable Hold below
/// it. `pulled`: the recipient took the baton (a pull) rather than being
/// given it.
pub fn passed_banner(to_name: &str, pulled: bool) -> WaitBanner {
    let name = to_name.to_uppercase();
    WaitBanner {
        tone: BlockTone::Brass,
        title: if pulled {
            format!("{name} TOOK THE BATON")
        } else {
            format!("BATON PASSED TO {name}")
        },
        line: RETURNING_TEXT.to_string(),
        detail: String::new(),
        hold_bar: false,
    }
}

/// Opacity of a pulsing line `elapsed` after it appeared: 1 at the start of
/// every `PULSE_PERIOD`, `PULSE_MIN` halfway through, a smooth cosine in
/// between.
pub fn pulse_alpha(elapsed: Duration) -> f32 {
    let phase = (elapsed.as_secs_f32() / PULSE_PERIOD.as_secs_f32()).fract();
    let wave = 0.5 + 0.5 * (phase * std::f32::consts::TAU).cos();
    PULSE_MIN + (1.0 - PULSE_MIN) * wave
}

/// What a team's leaderboard row says of its baton: the holder's name from
/// setup to the end of play (in setup, the first runner, who will start),
/// `FREE_HOLDER` for a playing team that names none, nothing otherwise (a
/// finished or out team, a name left blank).
pub fn row_holder(status: ParticipantStatus, holder: Option<&str>) -> Option<&str> {
    let playing = status == ParticipantStatus::Playing;
    match holder.map(str::trim) {
        Some("") => None,
        Some(name) => matches!(
            status,
            ParticipantStatus::Registered | ParticipantStatus::Ready | ParticipantStatus::Playing
        )
        .then_some(name),
        None => playing.then_some(FREE_HOLDER),
    }
}

/// Build the view of a runner. `role` is the machine's `relay_role()`
/// (`Holder` while a take received runs, whatever `info.role` reads),
/// `me` the runner's participant id, `free_in` the seconds before the baton
/// can be taken, counted down locally, `key` the label of the baton key,
/// `None` when it is unbound. The team not live (setup included), the runner
/// out and an unknown role give the empty view: an unknown value is never
/// read as a decision.
pub fn build(
    info: &RelayInfo,
    role: RelayRole,
    me: &str,
    free_in: Option<u32>,
    key: Option<&str>,
) -> RelayView {
    let live = matches!(
        info.team_status,
        ParticipantStatus::Ready | ParticipantStatus::Playing
    );
    let me_entry = info.members.iter().find(|m| m.participant_id == me);
    if !live || me_entry.is_some_and(|m| gone(m.status)) {
        return RelayView::default();
    }
    match role {
        RelayRole::Holder => holder_view(info, me, me_entry, key),
        RelayRole::Waiting => waiting_view(info, me, me_entry, free_in, key),
        RelayRole::Unknown => RelayView::default(),
    }
}

fn holder_view(
    info: &RelayInfo,
    me: &str,
    me_entry: Option<&RelayMember>,
    key: Option<&str>,
) -> RelayView {
    let mut view = RelayView {
        own_count: own_counter(me_entry, info.cap),
        ..RelayView::default()
    };
    // The server still reads the runner waiting: a take is in progress or
    // its confirmation window runs, and the menu is not possible yet.
    if info.role != RelayRole::Holder {
        return view;
    }
    view.baton_hint = key.map(|key| format!("{key} pass")).unwrap_or_default();
    view.rows = info
        .members
        .iter()
        .filter(|m| m.participant_id != me && !gone(m.status))
        .map(|m| {
            let reason = availability(m, info.cap);
            MenuRow {
                participant_id: m.participant_id.clone(),
                name: name_of(m).to_string(),
                right: reason.map_or_else(|| counter(m, info.cap), |r| r.text().to_string()),
                available: reason.is_none(),
            }
        })
        .collect();
    let close = format!("closes by itself after {} s", MENU_AUTO_CLOSE.as_secs());
    if view.rows.iter().any(|r| r.available) {
        view.menu_hint = match key {
            Some(key) => format!("{key} next   hold {key} to pass   {close}"),
            None => UNBOUND_TEXT.to_string(),
        };
    } else {
        view.menu_hint = close;
        view.menu_note = if view.rows.is_empty() {
            "No teammate can take the baton"
        } else {
            "Nobody can take the baton right now"
        }
        .to_string();
    }
    view
}

/// The team list of a waiting runner (`TeamList`).
fn team_list(
    info: &RelayInfo,
    me: &str,
    me_entry: Option<&RelayMember>,
    free_in: Option<u32>,
    key: Option<&str>,
) -> TeamList {
    let holder_id = info.holder_id.as_deref();
    let rows = info
        .members
        .iter()
        .filter(|m| !gone(m.status))
        .map(|m| {
            let mine = m.participant_id == me;
            let name = name_of(m);
            let holder = holder_id == Some(m.participant_id.as_str());
            MenuRow {
                participant_id: m.participant_id.clone(),
                name: if mine {
                    format!("{name} (you)")
                } else {
                    name.to_string()
                },
                right: counter(m, info.cap),
                available: mine || (m.online && (m.ready || holder)),
            }
        })
        .collect();
    // The free baton's order of refusals: not validated, then at the cap.
    let lasting_note = match me_entry {
        Some(m) if !m.validated => "No fresh save: you cannot take the baton.",
        Some(m) if m.zones >= info.cap => AT_CAP_TEXT,
        _ => "",
    }
    .to_string();
    let offline = !info.holder_online && holder_id.is_some_and(|id| id != me);
    let wait_note = match free_in {
        Some(secs) if offline && secs > 0 => format!("The baton can be taken in {secs} s"),
        _ => String::new(),
    };
    let close_hint = format!("closes by itself after {} s", MENU_AUTO_CLOSE.as_secs());
    TeamList {
        title: info.team_name.to_uppercase(),
        rows,
        holder_id: holder_id.map(str::to_owned),
        lasting_note,
        wait_note,
        take_hint: match key {
            Some(key) => format!("hold {key} to take the baton   {close_hint}"),
            None => UNBOUND_TEXT.to_string(),
        },
        close_hint,
    }
}

fn waiting_view(
    info: &RelayInfo,
    me: &str,
    me_entry: Option<&RelayMember>,
    free_in: Option<u32>,
    key: Option<&str>,
) -> RelayView {
    let holder = info
        .holder_id
        .as_deref()
        .and_then(|id| info.members.iter().find(|m| m.participant_id == id));
    let holder_is_me = info.holder_id.as_deref() == Some(me);
    let holder_name = holder.map_or(UNKNOWN_HOLDER, name_of);
    let zone = info
        .zone_name
        .as_deref()
        .map(str::trim)
        .filter(|z| !z.is_empty());
    let boss = info
        .zone_boss
        .as_deref()
        .map(str::trim)
        .filter(|b| !b.is_empty());
    let free = free_in == Some(0);
    let capped = me_entry.is_some_and(|m| m.zones >= info.cap);
    // At the cap, in the server's order of refusals for a take (no fresh
    // save first): one flag for the free and offline banners' title and
    // detail, so the two cannot drift apart. The held baton's fog title
    // reads `capped` (no refusal order there; a member's zones only count
    // once the server has validated them).
    let quota = capped && me_entry.is_some_and(|m| m.validated);
    let mut view = RelayView {
        own_count: own_counter(me_entry, info.cap),
        baton_hint: key.map(|key| format!("{key} take")).unwrap_or_default(),
        list_hint: key.map(|key| format!("{key} team")).unwrap_or_default(),
        team: Some(team_list(info, me, me_entry, free_in, key)),
        ..RelayView::default()
    };
    if free {
        // The server's own order of refusals for a take: not validated, then
        // at the cap.
        let (detail, hold_bar) = match me_entry {
            Some(m) if !m.validated => (
                "No fresh save: you cannot take the baton.".to_string(),
                false,
            ),
            Some(_) if quota => (AT_CAP_TEXT.to_string(), false),
            // No key to hold: the prompt says so, with no bar.
            Some(_) if key.is_none() => (UNBOUND_TEXT.to_string(), false),
            Some(_) => {
                let key = key.unwrap_or_default();
                (
                    match zone {
                        Some(zone) => {
                            format!("Hold {key} to take the baton at the entrance of {zone}.")
                        }
                        None => format!("Hold {key} to take the baton."),
                    },
                    true,
                )
            }
            None => (String::new(), false),
        };
        let line = if info.holder_id.is_none() {
            "The holder left the race".to_string()
        } else if !info.holder_online && !holder_is_me {
            format!("{holder_name} has been offline for over a minute")
        } else {
            "The handoff was not completed".to_string()
        };
        // A runner at the cap cannot take it: its title says so, while the
        // tone and the line still tell the free baton. Not fog: the
        // returning line stays off this banner.
        view.wait = Some(WaitBanner {
            tone: BlockTone::Verdigris,
            title: if quota {
                QUOTA_TITLE
            } else {
                "THE BATON IS FREE"
            }
            .to_string(),
            line,
            detail,
            hold_bar,
        });
        return view;
    }
    let offline = !info.holder_online && info.holder_id.is_some() && !holder_is_me;
    view.wait = Some(if offline {
        WaitBanner {
            tone: BlockTone::Ember,
            title: format!("{} IS OFFLINE", holder_name.to_uppercase()),
            line: match free_in {
                Some(secs) => format!("The baton can be taken in {secs} s"),
                None => format!("{holder_name} is not in the game"),
            },
            // The countdown is the news of the moment; a runner at the cap
            // is not told what it would mean for them.
            detail: if quota {
                AT_CAP_TEXT.to_string()
            } else {
                format!("It goes back to {holder_name} if they return before then.")
            },
            hold_bar: false,
        }
    } else {
        let line = if holder_is_me {
            "The baton is with you".to_string()
        } else if info.holder_id.is_none() {
            "Nobody holds the baton".to_string()
        } else if let Some(boss) = boss {
            format!("{holder_name} is at {boss}")
        } else if let Some(zone) = zone {
            format!("{holder_name} is in {zone}")
        } else {
            format!("{holder_name} holds the baton")
        };
        // No detail: the panel reads the team's zone and the runner's count.
        WaitBanner {
            tone: BlockTone::Fog,
            title: if capped {
                QUOTA_TITLE
            } else {
                "WAITING FOR THE BATON"
            }
            .to_string(),
            line,
            detail: String::new(),
            hold_bar: false,
        }
    });
    view
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::core::protocol::{ParticipantStatus, RelayInfo, RelayRole};

    /// A team of five: Roger `p1` (the runner, 2 zones), Kahleeya `p2`
    /// (holder, 3), Gordychou `p3` (1), wospince `p4` (5, at the cap),
    /// Linlin_Tv `p5` (offline, not ready).
    fn info(role: &str, online: bool, free_in: Option<u32>) -> RelayInfo {
        serde_json::from_value(serde_json::json!({
            "team_id": "t1", "team_name": "Blue Team", "team_status": "playing", "cap": 5,
            "holder_id": "p2", "holder_online": online,
            "zone_name": "Leyndell, Royal Capital", "baton_free_in_s": free_in,
            "role": role, "gates_locked": false,
            "members": [
                {"participant_id": "p1", "name": "Roger", "zones": 2, "status": "playing", "online": true, "ready": true, "validated": true},
                {"participant_id": "p2", "name": "Kahleeya", "zones": 3, "status": "playing", "online": online, "ready": true, "validated": true},
                {"participant_id": "p3", "name": "Gordychou", "zones": 1, "status": "playing", "online": true, "ready": true, "validated": true},
                {"participant_id": "p4", "name": "wospince", "zones": 5, "status": "playing", "online": true, "ready": true, "validated": true},
                {"participant_id": "p5", "name": "Linlin_Tv", "zones": 0, "status": "playing", "online": false, "ready": false, "validated": true}
            ],
            "flags": {"lock_flag": 1050290500, "chapel_warp_flag": 1050290501, "warp_flag_base": 1050290510, "zone_flag_base": 1050294000, "travel_lock_flag": 1050290503, "roundtable_warp_flag": 1050290504, "token_flag_base": 1050297900, "token_bits": 24}
        }))
        .unwrap()
    }

    fn member<'a>(i: &'a mut RelayInfo, id: &str) -> &'a mut crate::core::protocol::RelayMember {
        i.members
            .iter_mut()
            .find(|m| m.participant_id == id)
            .unwrap()
    }

    fn wait_of(v: &RelayView) -> (BlockTone, &str, &str, &str, bool) {
        let w = v.wait.as_ref().unwrap();
        (w.tone, &w.title, &w.line, &w.detail, w.hold_bar)
    }

    #[test]
    fn a_waiting_runner_reads_who_holds_the_baton_and_where() {
        let v = build(
            &info("waiting", true, None),
            RelayRole::Waiting,
            "p1",
            None,
            Some("F8"),
        );
        let w = v.wait.unwrap();
        assert_eq!(
            (w.tone, w.title.as_str()),
            (BlockTone::Fog, "WAITING FOR THE BATON")
        );
        assert_eq!(w.line, "Kahleeya is in Leyndell, Royal Capital");
        assert_eq!(w.detail, "");
        // The machine shows the take hint only while the take is offered.
        assert_eq!(
            (v.own_count.as_str(), v.baton_hint.as_str()),
            ("you 2/5 zones", "F8 take")
        );
    }

    #[test]
    fn an_offline_holder_counts_down_then_frees_the_baton() {
        let w = build(
            &info("waiting", false, Some(60)),
            RelayRole::Waiting,
            "p1",
            Some(42),
            Some("F8"),
        )
        .wait
        .unwrap();
        assert_eq!(
            (w.tone, w.title.as_str()),
            (BlockTone::Ember, "KAHLEEYA IS OFFLINE")
        );
        assert_eq!(w.line, "The baton can be taken in 42 s");
        assert_eq!(
            w.detail,
            "It goes back to Kahleeya if they return before then."
        );
        let w = build(
            &info("waiting", false, Some(60)),
            RelayRole::Waiting,
            "p1",
            Some(0),
            Some("F8"),
        )
        .wait
        .unwrap();
        assert_eq!(
            (w.tone, w.title.as_str(), w.hold_bar),
            (BlockTone::Verdigris, "THE BATON IS FREE", true)
        );
        assert_eq!(w.line, "Kahleeya has been offline for over a minute");
        assert_eq!(
            w.detail,
            "Hold F8 to take the baton at the entrance of Leyndell, Royal Capital."
        );
        let capped = build(
            &info("waiting", false, Some(0)),
            RelayRole::Waiting,
            "p4",
            Some(0),
            Some("F8"),
        )
        .wait
        .unwrap();
        assert_eq!(
            (capped.tone, capped.title.as_str()),
            (BlockTone::Verdigris, QUOTA_TITLE)
        );
        assert_eq!(capped.line, "Kahleeya has been offline for over a minute");
        assert_eq!(
            (capped.detail.as_str(), capped.hold_bar),
            ("You are at your cap.", false)
        );
    }

    #[test]
    fn a_waiting_runner_at_the_cap_reads_the_quota_title() {
        let v = build(
            &info("waiting", true, None),
            RelayRole::Waiting,
            "p4",
            None,
            Some("F8"),
        );
        assert_eq!(
            wait_of(&v),
            (
                BlockTone::Fog,
                QUOTA_TITLE,
                "Kahleeya is in Leyndell, Royal Capital",
                "",
                false
            )
        );
        // Over the cap (a kill counted at the cap): the same title.
        let mut over = info("waiting", true, None);
        member(&mut over, "p4").zones = 6;
        let v = build(&over, RelayRole::Waiting, "p4", None, Some("F8"));
        assert_eq!((wait_of(&v).1, wait_of(&v).3), (QUOTA_TITLE, ""));
        // One zone under the cap: the plain title.
        let mut under = info("waiting", true, None);
        member(&mut under, "p4").zones = 4;
        let v = build(&under, RelayRole::Waiting, "p4", None, Some("F8"));
        assert_eq!(wait_of(&v).1, "WAITING FOR THE BATON");
    }

    #[test]
    fn an_offline_holder_tells_a_capped_runner_its_cap_not_the_wait() {
        let w = build(
            &info("waiting", false, Some(60)),
            RelayRole::Waiting,
            "p4",
            Some(42),
            Some("F8"),
        )
        .wait
        .unwrap();
        assert_eq!(
            (w.tone, w.title.as_str(), w.line.as_str(), w.detail.as_str()),
            (
                BlockTone::Ember,
                "KAHLEEYA IS OFFLINE",
                "The baton can be taken in 42 s",
                AT_CAP_TEXT
            )
        );
        // Under the cap, the usual detail.
        let w = build(
            &info("waiting", false, Some(60)),
            RelayRole::Waiting,
            "p1",
            Some(42),
            Some("F8"),
        )
        .wait
        .unwrap();
        assert_eq!(
            w.detail,
            "It goes back to Kahleeya if they return before then."
        );
    }

    #[test]
    fn a_cap_that_rises_gives_back_the_waiting_title() {
        // A member out: the server recomputes the cap on fewer members.
        let mut i = info("waiting", true, None);
        let title = |i: &RelayInfo| {
            build(i, RelayRole::Waiting, "p4", None, Some("F8"))
                .wait
                .unwrap()
        };
        assert_eq!(title(&i).title, QUOTA_TITLE);
        i.cap = 6;
        let w = title(&i);
        assert_eq!(w.title, "WAITING FOR THE BATON");
    }

    #[test]
    fn a_free_baton_at_the_cap_without_a_fresh_save_reads_its_own_refusal() {
        let mut i = info("waiting", false, Some(0));
        member(&mut i, "p4").validated = false;
        let w = build(&i, RelayRole::Waiting, "p4", Some(0), Some("F8"))
            .wait
            .unwrap();
        assert_eq!(
            (w.tone, w.title.as_str(), w.detail.as_str()),
            (
                BlockTone::Verdigris,
                "THE BATON IS FREE",
                "No fresh save: you cannot take the baton."
            )
        );
    }

    #[test]
    fn the_holder_gets_a_menu_and_a_key_hint() {
        let v = build(
            &info("holder", true, None),
            RelayRole::Holder,
            "p2",
            None,
            Some("F7"),
        );
        assert!(v.wait.is_none());
        assert_eq!(
            (v.own_count.as_str(), v.baton_hint.as_str()),
            ("you 3/5 zones", "F7 pass")
        );
        let rows: Vec<_> = v
            .rows
            .iter()
            .map(|r| (r.name.as_str(), r.right.as_str(), r.available))
            .collect();
        assert_eq!(
            rows,
            [
                ("Roger", "2/5 zones", true),
                ("Gordychou", "1/5 zones", true),
                ("wospince", "at the cap", false),
                ("Linlin_Tv", "not in game", false)
            ]
        );
        assert_eq!(
            v.menu_hint,
            "F7 next   hold F7 to pass   closes by itself after 5 s"
        );
    }

    #[test]
    fn a_holder_who_left_frees_the_baton_with_another_line() {
        let mut i = info("waiting", false, Some(0));
        member(&mut i, "p2").status = ParticipantStatus::Abandoned;
        i.holder_id = None;
        let v = build(&i, RelayRole::Waiting, "p1", Some(0), Some("F8"));
        let (tone, title, line, detail, bar) = wait_of(&v);
        assert_eq!(
            (tone, title, line),
            (
                BlockTone::Verdigris,
                "THE BATON IS FREE",
                "The holder left the race"
            )
        );
        assert_eq!(
            (detail, bar),
            (
                "Hold F8 to take the baton at the entrance of Leyndell, Royal Capital.",
                true
            )
        );
        assert_eq!(v.baton_hint, "F8 take");
    }

    #[test]
    fn an_unfinished_handoff_frees_the_baton() {
        let v = build(
            &info("waiting", true, Some(0)),
            RelayRole::Waiting,
            "p1",
            Some(0),
            Some("F8"),
        );
        assert_eq!(wait_of(&v).2, "The handoff was not completed");
        let mut i = info("waiting", true, Some(0));
        i.holder_id = Some("p1".to_string());
        let v = build(&i, RelayRole::Waiting, "p1", Some(0), Some("F8"));
        assert_eq!(wait_of(&v).2, "The handoff was not completed");
    }

    #[test]
    fn nothing_shows_outside_a_live_team() {
        let mut setup = info("waiting", false, Some(0));
        setup.team_status = ParticipantStatus::Registered;
        setup.holder_id = None;
        for status in [
            ParticipantStatus::Registered,
            ParticipantStatus::Finished,
            ParticipantStatus::Abandoned,
            ParticipantStatus::Disqualified,
            ParticipantStatus::Unknown,
        ] {
            setup.team_status = status;
            for role in [RelayRole::Waiting, RelayRole::Holder] {
                let v = build(&setup, role, "p1", Some(0), Some("F8"));
                assert_eq!(v, RelayView::default(), "{status:?} {role:?}");
            }
        }
        for status in [
            ParticipantStatus::Abandoned,
            ParticipantStatus::Disqualified,
        ] {
            let mut i = info("waiting", true, None);
            member(&mut i, "p1").status = status;
            assert_eq!(
                build(&i, RelayRole::Waiting, "p1", None, Some("F8")),
                RelayView::default()
            );
        }
    }

    #[test]
    fn a_take_in_progress_reads_as_the_holder() {
        let mut i = info("waiting", true, Some(0));
        i.holder_id = Some("p1".to_string());
        let v = build(&i, RelayRole::Holder, "p1", Some(0), Some("F8"));
        assert!(v.wait.is_none());
        assert_eq!(v.own_count, "you 2/5 zones");
        // The menu is not possible until the take is acknowledged.
        assert_eq!(
            (v.baton_hint.as_str(), v.rows.len(), v.menu_hint.as_str()),
            ("", 0, "")
        );
    }

    #[test]
    fn an_unknown_zone_drops_the_place() {
        let mut i = info("waiting", true, None);
        i.zone_name = None;
        let v = build(&i, RelayRole::Waiting, "p1", None, Some("F8"));
        assert_eq!(wait_of(&v).2, "Kahleeya holds the baton");
        assert_eq!(wait_of(&v).3, "");
        let mut i = info("waiting", true, Some(0));
        i.zone_name = Some("  ".to_string());
        let v = build(&i, RelayRole::Waiting, "p1", Some(0), Some("F8"));
        assert_eq!(wait_of(&v).3, "Hold F8 to take the baton.");
    }

    #[test]
    fn a_waiting_runner_reads_the_boss_the_holder_is_at() {
        let mut i = info("waiting", true, None);
        i.zone_name = Some("Altus Plateau - Lux Ruins - Demi-Human Queen Gilika".to_string());
        i.zone_boss = Some("Ralva the Great Red Bear".to_string());
        let v = build(&i, RelayRole::Waiting, "p1", None, Some("F8"));
        assert_eq!(wait_of(&v).2, "Kahleeya is at Ralva the Great Red Bear");
        // The free baton's prompt still names the place a taker restarts.
        i.baton_free_in_s = Some(0);
        let v = build(&i, RelayRole::Waiting, "p1", Some(0), Some("F8"));
        assert_eq!(
            wait_of(&v).3,
            "Hold F8 to take the baton at the entrance of \
             Altus Plateau - Lux Ruins - Demi-Human Queen Gilika."
        );
    }

    #[test]
    fn a_blank_boss_falls_back_to_the_zone() {
        let mut i = info("waiting", true, None);
        i.zone_boss = Some("  ".to_string());
        let v = build(&i, RelayRole::Waiting, "p1", None, Some("F8"));
        assert_eq!(wait_of(&v).2, "Kahleeya is in Leyndell, Royal Capital");
    }

    #[test]
    fn a_member_without_a_fresh_save_reads_its_reason() {
        let mut i = info("holder", true, None);
        member(&mut i, "p3").validated = false;
        let v = build(&i, RelayRole::Holder, "p2", None, Some("F8"));
        let row = v.rows.iter().find(|r| r.participant_id == "p3").unwrap();
        assert_eq!(
            (row.right.as_str(), row.available),
            ("no fresh save", false)
        );

        let mut i = info("waiting", true, Some(0));
        member(&mut i, "p1").validated = false;
        let v = build(&i, RelayRole::Waiting, "p1", Some(0), Some("F8"));
        let (_, _, _, detail, bar) = wait_of(&v);
        assert_eq!(
            (detail, bar),
            ("No fresh save: you cannot take the baton.", false)
        );
        assert_eq!(
            v.team.unwrap().lasting_note,
            "No fresh save: you cannot take the baton."
        );
    }

    #[test]
    fn members_who_are_out_and_the_runner_are_not_listed() {
        let mut i = info("holder", true, None);
        member(&mut i, "p3").status = ParticipantStatus::Disqualified;
        member(&mut i, "p4").status = ParticipantStatus::Finished;
        let v = build(&i, RelayRole::Holder, "p2", None, Some("F8"));
        let names: Vec<_> = v.rows.iter().map(|r| r.name.as_str()).collect();
        assert_eq!(names, ["Roger", "Linlin_Tv"]);
    }

    #[test]
    fn an_empty_menu_says_why() {
        // Nobody eligible.
        let mut i = info("holder", true, None);
        for id in ["p1", "p3", "p4"] {
            member(&mut i, id).online = false;
        }
        let v = build(&i, RelayRole::Holder, "p2", None, Some("F8"));
        assert!(v.rows.iter().all(|r| !r.available) && !v.rows.is_empty());
        assert_eq!(v.menu_note, "Nobody can take the baton right now");
        assert_eq!(v.menu_hint, "closes by itself after 5 s");
        // A team of one.
        let mut solo = info("holder", true, None);
        solo.members.retain(|m| m.participant_id == "p2");
        let v = build(&solo, RelayRole::Holder, "p2", None, Some("F8"));
        assert!(v.rows.is_empty());
        assert_eq!(v.menu_note, "No teammate can take the baton");
        assert_eq!(v.menu_hint, "closes by itself after 5 s");
        // Somebody eligible: no note.
        let v = build(
            &info("holder", true, None),
            RelayRole::Holder,
            "p2",
            None,
            Some("F8"),
        );
        assert_eq!(v.menu_note, "");
    }

    #[test]
    fn an_unknown_role_or_status_offers_nothing() {
        let v = build(
            &info("waiting", true, Some(0)),
            RelayRole::Unknown,
            "p1",
            Some(0),
            Some("F8"),
        );
        assert_eq!(v, RelayView::default());
        let mut i = info("holder", true, None);
        member(&mut i, "p3").status = ParticipantStatus::Unknown;
        let v = build(&i, RelayRole::Holder, "p2", None, Some("F8"));
        let row = v.rows.iter().find(|r| r.participant_id == "p3").unwrap();
        assert!(!row.available);
        assert_eq!(row.right, "status unknown");
    }

    #[test]
    fn a_capped_holder_reads_the_raw_count() {
        let mut i = info("holder", true, None);
        member(&mut i, "p2").zones = 6;
        i.gates_locked = true;
        let v = build(&i, RelayRole::Holder, "p2", None, Some("F8"));
        assert_eq!(v.own_count, "you 6/5 zones");
    }

    #[test]
    fn a_missing_name_never_shows_as_empty() {
        let mut i = info("waiting", true, None);
        member(&mut i, "p2").name = String::new();
        let v = build(&i, RelayRole::Waiting, "p1", None, Some("F8"));
        let (_, _, line, detail, _) = wait_of(&v);
        assert_eq!(line, "A teammate is in Leyndell, Royal Capital");
        assert_eq!(detail, "");
        i.holder_id = Some("ghost".to_string());
        i.holder_online = false;
        i.baton_free_in_s = Some(30);
        let v = build(&i, RelayRole::Waiting, "p1", Some(30), Some("F8"));
        assert_eq!(wait_of(&v).1, "THE HOLDER IS OFFLINE");
        // Holder offline with no countdown known.
        i.baton_free_in_s = None;
        let v = build(&i, RelayRole::Waiting, "p1", None, Some("F8"));
        assert_eq!(wait_of(&v).2, "The holder is not in the game");
        // Nobody named, baton not free.
        i.holder_id = None;
        let v = build(&i, RelayRole::Waiting, "p1", None, Some("F8"));
        assert_eq!(wait_of(&v).2, "Nobody holds the baton");
    }

    #[test]
    fn a_team_row_names_its_holder_from_setup_to_the_end_of_play() {
        use ParticipantStatus::*;
        assert_eq!(row_holder(Playing, Some("Kahleeya")), Some("Kahleeya"));
        // The first runner, from the countdown on.
        assert_eq!(row_holder(Ready, Some("Kahleeya")), Some("Kahleeya"));
        // A playing team that names nobody: its baton is free.
        assert_eq!(row_holder(Playing, None), Some(FREE_HOLDER));
        // In setup the row names the first runner, who will start.
        assert_eq!(row_holder(Registered, Some("Kahleeya")), Some("Kahleeya"));
        // Before the start nobody plays, and nothing is free to take.
        assert_eq!(row_holder(Ready, None), None);
        assert_eq!(row_holder(Registered, None), None);
        for status in [Finished, Abandoned, Disqualified, Unknown] {
            assert_eq!(row_holder(status, Some("Kahleeya")), None, "{status:?}");
            assert_eq!(row_holder(status, None), None, "{status:?}");
        }
        // A blank name says nothing, and is not a free baton either.
        assert_eq!(row_holder(Playing, Some("  ")), None);
    }

    #[test]
    fn the_team_list_shows_every_member_still_in_with_their_counter() {
        let view = build(
            &info("waiting", true, None),
            RelayRole::Waiting,
            "p1",
            None,
            Some("F8"),
        );
        let list = view.team.unwrap();
        assert_eq!(list.title, "BLUE TEAM");
        let rows: Vec<_> = list
            .rows
            .iter()
            .map(|r| (r.name.as_str(), r.right.as_str(), r.available))
            .collect();
        assert_eq!(
            rows,
            [
                ("Roger (you)", "2/5 zones", true),
                ("Kahleeya", "3/5 zones", true),
                ("Gordychou", "1/5 zones", true),
                ("wospince", "5/5 zones", true),
                ("Linlin_Tv", "0/5 zones", false),
            ]
        );
        assert_eq!(list.holder_id.as_deref(), Some("p2"));
        assert_eq!(
            list.take_hint,
            "hold F8 to take the baton   closes by itself after 5 s"
        );
        assert_eq!(list.close_hint, "closes by itself after 5 s");
        assert_eq!(
            (list.lasting_note.as_str(), list.wait_note.as_str()),
            ("", "")
        );
    }

    #[test]
    fn the_team_list_dims_who_is_not_in_game_but_never_the_holder_or_the_runner() {
        let mut i = info("waiting", true, None);
        // The holder's echo reads not ready while it plays; the runner's own
        // echo is not authoritative about it.
        member(&mut i, "p2").ready = false;
        member(&mut i, "p1").ready = false;
        member(&mut i, "p3").ready = false;
        let list = build(&i, RelayRole::Waiting, "p1", None, Some("F8"))
            .team
            .unwrap();
        let dimmed: Vec<_> = list
            .rows
            .iter()
            .filter(|r| !r.available)
            .map(|r| r.participant_id.as_str())
            .collect();
        assert_eq!(dimmed, ["p3", "p5"]);
        // An offline holder is dimmed like anyone offline.
        let list = build(
            &info("waiting", false, Some(30)),
            RelayRole::Waiting,
            "p1",
            Some(30),
            Some("F8"),
        )
        .team
        .unwrap();
        assert!(!list.rows[1].available);
    }

    #[test]
    fn out_members_are_left_out_of_the_team_list() {
        let mut i = info("waiting", true, None);
        member(&mut i, "p3").status = ParticipantStatus::Abandoned;
        let list = build(&i, RelayRole::Waiting, "p1", None, Some("F8"))
            .team
            .unwrap();
        let ids: Vec<_> = list
            .rows
            .iter()
            .map(|r| r.participant_id.as_str())
            .collect();
        assert_eq!(ids, ["p1", "p2", "p4", "p5"]);
    }

    #[test]
    fn the_team_list_notes_why_nothing_can_be_taken() {
        let note = |i: &RelayInfo, free_in: Option<u32>| {
            let list = build(i, RelayRole::Waiting, "p1", free_in, Some("F8"))
                .team
                .unwrap();
            (list.lasting_note, list.wait_note)
        };
        let mut i = info("waiting", true, None);
        member(&mut i, "p1").validated = false;
        member(&mut i, "p1").zones = 5;
        assert_eq!(
            note(&i, None),
            (
                "No fresh save: you cannot take the baton.".to_string(),
                String::new()
            )
        );
        member(&mut i, "p1").validated = true;
        assert_eq!(note(&i, None), (AT_CAP_TEXT.to_string(), String::new()));
        let i = info("waiting", false, Some(42));
        assert_eq!(
            note(&i, Some(42)),
            (String::new(), "The baton can be taken in 42 s".to_string())
        );
        // Free: nothing to wait for.
        let i = info("waiting", false, Some(0));
        assert_eq!(note(&i, Some(0)), (String::new(), String::new()));
    }

    #[test]
    fn a_free_baton_with_nobody_holding_it_highlights_nobody() {
        let mut i = info("waiting", false, Some(0));
        i.holder_id = None;
        let list = build(&i, RelayRole::Waiting, "p1", Some(0), Some("F8"))
            .team
            .unwrap();
        assert_eq!(list.holder_id, None);
    }

    #[test]
    fn the_holder_has_no_team_list() {
        let view = build(
            &info("holder", true, None),
            RelayRole::Holder,
            "p2",
            None,
            Some("F8"),
        );
        assert!(view.team.is_none());
        assert_eq!(view.list_hint, "");
    }

    #[test]
    fn the_waiting_hints_read_take_and_team() {
        for (online, free_in) in [(true, None), (false, Some(30)), (false, Some(0))] {
            let i = info("waiting", online, free_in);
            let view = build(&i, RelayRole::Waiting, "p1", free_in, Some("F8"));
            assert_eq!(
                (view.baton_hint.as_str(), view.list_hint.as_str()),
                ("F8 take", "F8 team")
            );
            let view = build(&i, RelayRole::Waiting, "p1", free_in, None);
            assert_eq!(
                (view.baton_hint.as_str(), view.list_hint.as_str()),
                ("", "")
            );
            assert_eq!(view.team.unwrap().take_hint, UNBOUND_TEXT);
        }
    }

    #[test]
    fn no_string_carries_a_banned_separator() {
        let mut views = Vec::new();
        for (role, online, free_in) in [
            ("waiting", true, None),
            ("waiting", false, Some(30)),
            ("waiting", false, Some(0)),
            ("waiting", true, Some(0)),
            ("holder", true, None),
        ] {
            let r = if role == "holder" {
                RelayRole::Holder
            } else {
                RelayRole::Waiting
            };
            views.push(build(
                &info(role, online, free_in),
                r,
                "p1",
                free_in,
                Some("F8"),
            ));
        }
        for v in views {
            let mut all = vec![
                v.own_count,
                v.baton_hint,
                v.menu_hint,
                v.menu_note,
                v.list_hint,
            ];
            all.extend(v.rows.into_iter().flat_map(|r| [r.name, r.right]));
            if let Some(t) = v.team {
                all.extend([
                    t.title,
                    t.lasting_note,
                    t.wait_note,
                    t.take_hint,
                    t.close_hint,
                ]);
                all.extend(t.rows.into_iter().flat_map(|r| [r.name, r.right]));
            }
            if let Some(w) = v.wait {
                all.extend([w.title, w.line, w.detail]);
            }
            for s in all {
                assert!(!s.contains('\u{2014}') && !s.contains('\u{b7}'), "{s}");
                assert!(
                    !s.contains("null") && !s.contains("None") && !s.contains("--"),
                    "{s}"
                );
            }
        }
    }

    #[test]
    fn an_unbound_key_names_no_key_and_says_what_to_do() {
        let texts = |v: &RelayView| {
            let mut all = vec![
                v.own_count.clone(),
                v.baton_hint.clone(),
                v.menu_hint.clone(),
                v.menu_note.clone(),
                v.list_hint.clone(),
            ];
            if let Some(t) = &v.team {
                all.extend([t.take_hint.clone(), t.close_hint.clone()]);
            }
            if let Some(w) = &v.wait {
                all.extend([w.title.clone(), w.line.clone(), w.detail.clone()]);
            }
            all
        };
        let free = build(
            &info("waiting", false, Some(0)),
            RelayRole::Waiting,
            "p1",
            Some(0),
            None,
        );
        let holder = build(
            &info("holder", true, None),
            RelayRole::Holder,
            "p2",
            None,
            None,
        );
        for v in [&free, &holder] {
            assert!(texts(v).iter().all(|t| !t.contains("F8")), "{:?}", texts(v));
            assert_eq!(v.baton_hint, "");
        }
        let wait = free.wait.as_ref().unwrap();
        assert_eq!(wait.detail, UNBOUND_TEXT);
        assert!(!wait.hold_bar);
        assert_eq!(holder.menu_hint, UNBOUND_TEXT);
    }

    #[test]
    fn a_rebound_key_is_named_in_every_hint() {
        let free = build(
            &info("waiting", false, Some(0)),
            RelayRole::Waiting,
            "p1",
            Some(0),
            Some("G"),
        );
        let holder = build(
            &info("holder", true, None),
            RelayRole::Holder,
            "p2",
            None,
            Some("G"),
        );
        assert_eq!(free.baton_hint, "G take");
        assert_eq!(free.list_hint, "G team");
        assert!(free
            .team
            .as_ref()
            .unwrap()
            .take_hint
            .starts_with("hold G to take"));
        assert!(free.wait.as_ref().unwrap().detail.starts_with("Hold G "));
        assert_eq!(holder.baton_hint, "G pass");
        assert!(holder.menu_hint.starts_with("G next   hold G to pass"));
        assert!(!format!("{free:?}{holder:?}").contains("F8"));
    }

    #[test]
    fn the_pulse_stays_visible_and_peaks_at_each_period() {
        let period = PULSE_PERIOD.as_secs_f32();
        assert!((pulse_alpha(Duration::ZERO) - 1.0).abs() < 1e-4);
        assert!((pulse_alpha(PULSE_PERIOD) - 1.0).abs() < 1e-4);
        assert!((pulse_alpha(PULSE_PERIOD / 2) - PULSE_MIN).abs() < 1e-4);
        for step in 0..=200 {
            let alpha = pulse_alpha(Duration::from_secs_f32(period * 2.0 * step as f32 / 200.0));
            assert!(
                (PULSE_MIN - 1e-4..=1.0 + 1e-4).contains(&alpha),
                "{step}: {alpha}"
            );
        }
    }
}
