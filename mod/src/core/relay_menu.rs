//! Relay races: the baton key. One key does everything: the holder's press
//! opens a menu of the teammates, a tap moves the highlight, a hold of
//! `HOLD_TO_CONFIRM` confirms it; a waiting runner's press opens the team
//! list, a hold of the same length takes the baton, a tap closes the list.
//! Pure: the shell feeds the key's state every frame and the machine
//! (`RaceMachine::maintain_relay_key`) decides what a key event is worth.
//! Nothing is drawn here.

use std::time::{Duration, Instant};

use crate::core::protocol::{ParticipantStatus, RelayInfo, RelayMember};

/// How long the key is held to confirm a handoff or a take.
pub const HOLD_TO_CONFIRM: Duration = Duration::from_secs(1);
/// The open menu closes by itself this long after the last press or release
/// while the key is up.
pub const MENU_AUTO_CLOSE: Duration = Duration::from_secs(5);

/// The baton key's level for one frame, `(down, cancel)`, from what the shell
/// reads. `down`: the key is held where its press counts. `cancel`: the press
/// in progress is cut short this frame, so it neither taps nor confirms. A key
/// down where it is not heard (the game is not the foreground window, or the
/// overlay is hidden and nothing shows what the key would do) never counts,
/// not even once it is heard again: `stale` keeps the level down until the
/// key comes up. `heard` is asked only while the key reads down.
pub fn key_level(raw_down: bool, heard: impl FnOnce() -> bool, stale: &mut bool) -> (bool, bool) {
    if !raw_down {
        *stale = false;
        return (false, false);
    }
    if *stale {
        return (false, false);
    }
    if !heard() {
        *stale = true;
        return (false, true);
    }
    (true, false)
}

/// What a frame of a waiting runner's team list produced.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ListEvent {
    None,
    /// A press opened the list.
    Opened,
    /// A hold of `HOLD_TO_CONFIRM` takes the baton; the list stays open.
    Take,
    /// A tap or the auto-close closed the list.
    Closed,
}

/// A waiting runner's team list: its state only, the view owns the rows.
/// A press opens it; a hold of `HOLD_TO_CONFIRM` takes the baton when the
/// take is offered for the whole hold; a tap on the open list closes it.
#[derive(Debug, Default)]
pub struct TeamListTimer {
    open: bool,
    /// The press in progress started at.
    pressed_at: Option<Instant>,
    /// The press in progress can no longer take: the take was not offered
    /// when it began or stopped being offered during it, or it took.
    spent: bool,
    /// The press in progress opened the list: its release is no tap.
    opening: bool,
    /// The key was down when the list became impossible or was closed under
    /// it: ignored until released.
    blocked: bool,
    last_input: Option<Instant>,
}

impl TeamListTimer {
    /// Feed the key's state, whether the take is `offered` this frame, and
    /// whether the list is `keep_open` (a request in flight: no auto-close).
    /// A press on the closed list opens it, and a press held
    /// `HOLD_TO_CONFIRM` while offered from its start gives `Take` once,
    /// the opening press included. A release before `HOLD_TO_CONFIRM` of a
    /// press that did not open the list is a tap and closes it, offered or
    /// not. With the key up it closes `MENU_AUTO_CLOSE` after the last press
    /// or release.
    pub fn update(
        &mut self,
        down: bool,
        offered: bool,
        keep_open: bool,
        now: Instant,
    ) -> ListEvent {
        if self.blocked {
            if down {
                return ListEvent::None;
            }
            self.blocked = false;
        }
        match (down, self.pressed_at) {
            (true, None) => {
                self.pressed_at = Some(now);
                self.spent = !offered;
                self.last_input = Some(now);
                self.opening = !self.open;
                if !self.open {
                    self.open = true;
                    return ListEvent::Opened;
                }
            }
            (true, Some(since)) => {
                if !self.spent {
                    if !offered {
                        self.spent = true;
                    } else if now.saturating_duration_since(since) >= HOLD_TO_CONFIRM {
                        self.spent = true;
                        return ListEvent::Take;
                    }
                }
            }
            (false, Some(since)) => {
                self.pressed_at = None;
                self.last_input = Some(now);
                let opening = std::mem::take(&mut self.opening);
                let tap = now.saturating_duration_since(since) < HOLD_TO_CONFIRM;
                if self.open && tap && !opening {
                    self.close();
                    return ListEvent::Closed;
                }
            }
            (false, None) => {
                if self.open
                    && !keep_open
                    && self
                        .last_input
                        .is_some_and(|at| now.saturating_duration_since(at) >= MENU_AUTO_CLOSE)
                {
                    self.close();
                    return ListEvent::Closed;
                }
            }
        }
        ListEvent::None
    }

    pub fn is_open(&self) -> bool {
        self.open
    }

    /// When the press in progress began; `None` with no press counted.
    pub fn pressed_at(&self) -> Option<Instant> {
        self.pressed_at
    }

    /// How far the taking hold is, 0 to 1: 0 unless the press in progress
    /// can still take.
    pub fn progress(&self, now: Instant) -> f32 {
        match self.pressed_at {
            Some(since) if self.open && !self.spent => {
                (now.saturating_duration_since(since).as_secs_f32() / HOLD_TO_CONFIRM.as_secs_f32())
                    .min(1.0)
            }
            _ => 0.0,
        }
    }

    /// Close the list. A press in progress is ignored until released: a
    /// key still held never reopens what was just closed under it.
    pub fn close(&mut self) {
        let held = self.pressed_at.is_some();
        *self = Self::default();
        self.blocked = held;
    }

    /// The list is not possible now: close it, and when the key is `down`
    /// ignore that press until it is released.
    pub fn suspend(&mut self, down: bool) {
        self.close();
        self.blocked = down;
    }

    /// The press in progress is dropped as if it never was: no tap, no
    /// take, and the auto-close keeps counting from the last real input.
    /// For a key the shell cut short (the game lost the focus).
    pub fn cancel_press(&mut self) {
        self.pressed_at = None;
        self.spent = false;
        self.opening = false;
    }
}

/// What a frame of the menu produced.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MenuEvent {
    None,
    /// The menu just opened on the first teammate.
    Opened,
    /// A tap moved the highlight on.
    Next,
    /// A hold confirmed the highlighted teammate (index among the eligible);
    /// the menu closed.
    Confirmed(usize),
    /// The menu closed by itself.
    Closed,
}

/// The holder's menu: its state only, the machine owns the list.
#[derive(Debug, Default)]
pub struct HandoffMenu {
    open: bool,
    selected: usize,
    /// The press in progress started at.
    pressed_at: Option<Instant>,
    /// The press in progress can no longer tap or confirm (it opened the
    /// menu, or what it pointed at is gone).
    spent: bool,
    /// The key was down when the menu became impossible or after a confirm:
    /// ignored until released.
    blocked: bool,
    last_input: Option<Instant>,
}

impl HandoffMenu {
    /// Feed the key's state and the number of teammates that can receive.
    /// A press on a closed menu opens it on index 0 and is spent: it neither
    /// advances nor confirms. A release before `HOLD_TO_CONFIRM` is a tap
    /// (next, wrapping); a hold confirms once and closes; with nobody
    /// eligible nothing is ever confirmed. A press already down when the
    /// menu was not possible does not open it.
    pub fn update(&mut self, down: bool, eligible: usize, now: Instant) -> MenuEvent {
        if self.blocked {
            if down {
                return MenuEvent::None;
            }
            self.blocked = false;
        }
        if self.selected >= eligible {
            self.selected = 0;
        }
        if !self.open {
            if down && self.pressed_at.is_none() {
                self.open = true;
                self.selected = 0;
                self.pressed_at = Some(now);
                self.spent = true;
                self.last_input = Some(now);
                return MenuEvent::Opened;
            }
            if !down {
                self.pressed_at = None;
            }
            return MenuEvent::None;
        }
        match (down, self.pressed_at) {
            (true, None) => {
                self.pressed_at = Some(now);
                // A press that began with nobody highlighted never confirms
                // someone who became eligible during it.
                self.spent = eligible == 0;
                self.last_input = Some(now);
            }
            (true, Some(since)) => {
                if !self.spent && now.saturating_duration_since(since) >= HOLD_TO_CONFIRM {
                    self.spent = true;
                    if eligible > 0 {
                        let index = self.selected;
                        self.close();
                        self.blocked = true;
                        return MenuEvent::Confirmed(index);
                    }
                }
            }
            (false, Some(since)) => {
                self.pressed_at = None;
                self.last_input = Some(now);
                let tap = now.saturating_duration_since(since) < HOLD_TO_CONFIRM;
                if !self.spent && tap && eligible > 0 {
                    self.selected = (self.selected + 1) % eligible;
                    return MenuEvent::Next;
                }
            }
            (false, None) => {
                if self
                    .last_input
                    .is_some_and(|at| now.saturating_duration_since(at) >= MENU_AUTO_CLOSE)
                {
                    self.close();
                    return MenuEvent::Closed;
                }
            }
        }
        MenuEvent::None
    }

    pub fn is_open(&self) -> bool {
        self.open
    }

    /// Index of the highlighted teammate among the eligible.
    pub fn selected(&self) -> usize {
        self.selected
    }

    pub fn select(&mut self, index: usize) {
        self.selected = index;
    }

    /// The press in progress is dropped as if it never was: no tap, no
    /// confirm, and the auto-close keeps counting from the last real input.
    /// For a key the shell cut short (the game lost the focus) rather than
    /// saw released.
    pub fn cancel_press(&mut self) {
        self.pressed_at = None;
        self.spent = false;
    }

    /// The press in progress, if any, can no longer tap or confirm: it was
    /// aimed at a highlight that is gone.
    pub fn spend_press(&mut self) {
        self.spent = true;
    }

    /// How far the confirming hold is, 0 to 1.
    pub fn progress(&self, now: Instant) -> f32 {
        match self.pressed_at {
            Some(since) if self.open && !self.spent => {
                (now.saturating_duration_since(since).as_secs_f32() / HOLD_TO_CONFIRM.as_secs_f32())
                    .min(1.0)
            }
            _ => 0.0,
        }
    }

    pub fn close(&mut self) {
        self.open = false;
        self.selected = 0;
        self.pressed_at = None;
        self.spent = false;
        self.last_input = None;
    }

    /// The menu is not possible now: close it, and when the key is `down`
    /// ignore that press until it is released.
    pub fn suspend(&mut self, down: bool) {
        self.close();
        self.blocked = down;
    }
}

/// Why a teammate cannot receive the baton, as the server judges it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Unavailable {
    /// Finished, abandoned or disqualified.
    Out,
    /// A status this mod does not know: nothing is offered on it.
    Unknown,
    NotInGame,
    /// Not validated: it may simply not have reported yet, so the row never
    /// says its save was refused.
    NoFreshSave,
    AtCap,
}

impl Unavailable {
    pub fn text(self) -> &'static str {
        match self {
            Unavailable::Out => "out of the race",
            Unavailable::Unknown => "status unknown",
            Unavailable::NotInGame => "not in game",
            Unavailable::NoFreshSave => "no fresh save",
            Unavailable::AtCap => "at the cap",
        }
    }
}

/// Why `member` cannot receive the baton, in the order of the server's
/// `receive_refusal` for a handoff target: out, then not online or not
/// ready, then not validated, then at the cap. It reads the server's echo.
pub fn availability(member: &RelayMember, cap: u32) -> Option<Unavailable> {
    match member.status {
        ParticipantStatus::Finished
        | ParticipantStatus::Abandoned
        | ParticipantStatus::Disqualified => return Some(Unavailable::Out),
        ParticipantStatus::Unknown => return Some(Unavailable::Unknown),
        ParticipantStatus::Registered | ParticipantStatus::Ready | ParticipantStatus::Playing => {}
    }
    if !member.online || !member.ready {
        Some(Unavailable::NotInGame)
    } else if !member.validated {
        Some(Unavailable::NoFreshSave)
    } else if member.zones >= cap {
        Some(Unavailable::AtCap)
    } else {
        None
    }
}

/// One teammate of the menu, its strings built once per `RelayInfo`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MenuRow {
    pub participant_id: String,
    pub name: String,
    /// The counter as the server gives it: "2/5 zones".
    pub counter: String,
    /// `None`: the teammate can receive.
    pub unavailable: Option<Unavailable>,
}

/// The menu's rows: every member but the runner (`me`), in `members` order.
pub fn build_rows(relay: &RelayInfo, me: Option<&str>) -> Vec<MenuRow> {
    relay
        .members
        .iter()
        .filter(|member| Some(member.participant_id.as_str()) != me)
        .map(|member| MenuRow {
            participant_id: member.participant_id.clone(),
            name: member.name.clone(),
            counter: format!("{}/{} zones", member.zones, relay.cap),
            unavailable: availability(member, relay.cap),
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_key_held_where_it_is_heard_reads_down() {
        let mut stale = false;
        assert_eq!(key_level(true, || true, &mut stale), (true, false));
        assert_eq!(key_level(false, || true, &mut stale), (false, false));
    }

    #[test]
    fn a_key_up_never_asks_whether_it_is_heard() {
        let mut stale = false;
        let level = key_level(false, || panic!("asked with the key up"), &mut stale);
        assert_eq!(level, (false, false));
    }

    #[test]
    fn a_press_begun_unheard_never_counts_until_the_key_comes_up() {
        // The overlay is hidden (or the game lost the focus): nothing shows
        // what the key would do.
        let mut stale = false;
        assert_eq!(key_level(true, || false, &mut stale), (false, true));
        // Still down, and heard again: the same press, still nothing, and
        // cancelled once only.
        assert_eq!(key_level(true, || true, &mut stale), (false, false));
        assert_eq!(key_level(false, || true, &mut stale), (false, false));
        assert_eq!(key_level(true, || true, &mut stale), (true, false));
    }

    #[test]
    fn a_press_that_stops_being_heard_is_cancelled() {
        let mut stale = false;
        assert_eq!(key_level(true, || true, &mut stale), (true, false));
        assert_eq!(key_level(true, || false, &mut stale), (false, true));
    }

    fn ms(v: u64) -> Duration {
        Duration::from_millis(v)
    }

    fn member(online: bool, ready: bool, validated: bool, zones: u32) -> RelayMember {
        RelayMember {
            participant_id: "p2".to_string(),
            name: "Kahleeya".to_string(),
            zones,
            status: ParticipantStatus::Playing,
            online,
            ready,
            validated,
        }
    }

    #[test]
    fn a_tap_moves_on_and_a_one_second_hold_confirms() {
        let t0 = Instant::now();
        let mut menu = HandoffMenu::default();
        assert_eq!(menu.update(true, 2, t0), MenuEvent::Opened);
        assert_eq!(menu.update(true, 2, t0 + ms(1500)), MenuEvent::None); // the opening press never confirms
        assert_eq!(menu.update(false, 2, t0 + ms(1600)), MenuEvent::None); // nor advances
        menu.update(true, 2, t0 + ms(2000));
        assert_eq!(menu.update(false, 2, t0 + ms(2200)), MenuEvent::Next);
        assert_eq!(menu.selected(), 1);
        menu.update(true, 2, t0 + ms(3000));
        assert_eq!(menu.update(true, 2, t0 + ms(3999)), MenuEvent::None);
        assert_eq!(menu.update(true, 2, t0 + ms(4000)), MenuEvent::Confirmed(1));
        assert!(!menu.is_open());
    }

    #[test]
    fn closes_by_itself_five_seconds_after_the_last_input() {
        let t0 = Instant::now();
        let mut menu = HandoffMenu::default();
        menu.update(true, 2, t0);
        menu.update(false, 2, t0 + ms(100));
        assert_eq!(menu.update(false, 2, t0 + ms(5099)), MenuEvent::None);
        assert_eq!(menu.update(false, 2, t0 + ms(5100)), MenuEvent::Closed);
    }

    /// Feeds a list `(down, offered, keep_open)` from `from` to `to`
    /// every 100 ms, the events and when.
    fn feed(
        list: &mut TeamListTimer,
        t0: Instant,
        from: u64,
        to: u64,
        down: bool,
        offered: bool,
    ) -> Vec<(u64, ListEvent)> {
        (from..=to)
            .step_by(100)
            .map(|at| (at, list.update(down, offered, false, t0 + ms(at))))
            .filter(|(_, e)| *e != ListEvent::None)
            .collect()
    }

    #[test]
    fn a_press_opens_the_list_and_its_release_keeps_it_open() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        assert_eq!(
            feed(&mut list, t0, 0, 200, true, false),
            [(0, ListEvent::Opened)]
        );
        assert_eq!(
            list.update(false, false, false, t0 + ms(300)),
            ListEvent::None
        );
        assert!(list.is_open());
    }

    #[test]
    fn a_tap_on_the_open_list_closes_it() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        list.update(true, true, false, t0);
        list.update(false, true, false, t0 + ms(100));
        assert!(feed(&mut list, t0, 1_000, 1_900, true, true).is_empty());
        assert_eq!(
            list.update(false, true, false, t0 + ms(1_950)),
            ListEvent::Closed
        );
        assert!(!list.is_open());
        // Nothing offered: a tap still closes it.
        list.update(true, false, false, t0 + ms(3_000));
        list.update(false, false, false, t0 + ms(3_100));
        list.update(true, false, false, t0 + ms(3_500));
        assert_eq!(
            list.update(false, false, false, t0 + ms(3_600)),
            ListEvent::Closed
        );
    }

    #[test]
    fn the_list_closes_by_itself_after_5_s_unless_kept_open() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        list.update(true, false, false, t0);
        list.update(false, false, false, t0 + ms(100));
        assert_eq!(
            list.update(false, false, false, t0 + ms(5_099)),
            ListEvent::None
        );
        assert_eq!(
            list.update(false, false, false, t0 + ms(5_100)),
            ListEvent::Closed
        );
        assert!(!list.is_open());
        // Kept open (a request in flight), then closed once it no longer is.
        list.update(true, false, false, t0 + ms(6_000));
        list.update(false, false, false, t0 + ms(6_100));
        assert_eq!(
            list.update(false, false, true, t0 + ms(11_100)),
            ListEvent::None
        );
        assert_eq!(
            list.update(false, false, true, t0 + ms(20_000)),
            ListEvent::None
        );
        assert!(list.is_open(), "kept open");
        assert_eq!(
            list.update(false, false, false, t0 + ms(20_100)),
            ListEvent::Closed
        );
    }

    #[test]
    fn holding_the_opening_press_1_s_takes_when_offered() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        assert_eq!(
            feed(&mut list, t0, 0, 2_000, true, true),
            [(0, ListEvent::Opened), (1_000, ListEvent::Take)]
        );
        assert!((list.progress(t0 + ms(2_000)) - 0.0).abs() < 0.01, "spent");
        // The release of a hold that took keeps the list open.
        assert_eq!(
            list.update(false, true, false, t0 + ms(2_100)),
            ListEvent::None
        );
        assert!(list.is_open());
    }

    #[test]
    fn a_later_press_held_1_s_takes() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        list.update(true, false, false, t0);
        list.update(false, false, false, t0 + ms(100));
        list.update(true, true, false, t0 + ms(1_000));
        assert!((list.progress(t0 + ms(1_500)) - 0.5).abs() < 0.01);
        assert_eq!(
            feed(&mut list, t0, 1_100, 2_500, true, true),
            [(2_000, ListEvent::Take)]
        );
        assert_eq!(
            list.update(false, true, false, t0 + ms(2_600)),
            ListEvent::None
        );
        assert!(list.is_open());
    }

    #[test]
    fn a_press_begun_while_nothing_was_offered_never_takes() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        list.update(true, false, false, t0);
        // Offered from 500 on: the press began before.
        assert!(feed(&mut list, t0, 500, 3_000, true, true).is_empty());
        assert_eq!(list.progress(t0 + ms(3_000)), 0.0);
        list.update(false, true, false, t0 + ms(3_100));
        // The next press does.
        assert_eq!(
            feed(&mut list, t0, 3_200, 4_200, true, true),
            [(4_200, ListEvent::Take)]
        );
    }

    #[test]
    fn a_press_whose_offer_goes_is_spent() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        list.update(true, true, false, t0);
        list.update(true, false, false, t0 + ms(500));
        // Back on, too late: the press is spent.
        assert!(feed(&mut list, t0, 600, 2_000, true, true).is_empty());
        assert_eq!(list.progress(t0 + ms(2_000)), 0.0);
        assert_eq!(
            list.update(false, true, false, t0 + ms(2_100)),
            ListEvent::None
        );
        assert!(list.is_open());
    }

    #[test]
    fn a_cancelled_press_neither_takes_nor_taps() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        list.update(true, true, false, t0);
        list.update(false, true, false, t0 + ms(100));
        list.update(true, true, false, t0 + ms(1_000));
        list.cancel_press();
        assert_eq!(
            list.update(false, true, false, t0 + ms(1_100)),
            ListEvent::None
        );
        assert!(list.is_open(), "no tap");
        list.update(true, true, false, t0 + ms(1_200));
        list.cancel_press();
        assert!(feed(&mut list, t0, 1_300, 1_300, false, true).is_empty());
        assert!(list.is_open());
    }

    #[test]
    fn suspend_ignores_a_press_already_down() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        list.suspend(true);
        assert!(feed(&mut list, t0, 0, 3_000, true, true).is_empty());
        assert!(!list.is_open());
        list.update(false, true, false, t0 + ms(3_100));
        assert_eq!(
            list.update(true, true, false, t0 + ms(3_200)),
            ListEvent::Opened
        );
    }

    #[test]
    fn a_list_closed_under_a_held_key_stays_closed_until_it_is_released() {
        let t0 = Instant::now();
        let mut list = TeamListTimer::default();
        list.update(true, true, false, t0);
        list.close();
        assert!(feed(&mut list, t0, 100, 2_000, true, true).is_empty());
        assert!(!list.is_open());
        list.update(false, true, false, t0 + ms(2_100));
        assert_eq!(
            list.update(true, true, false, t0 + ms(2_200)),
            ListEvent::Opened
        );
    }

    #[test]
    fn a_press_held_from_before_never_opens_the_menu() {
        let t0 = Instant::now();
        let mut menu = HandoffMenu::default();
        menu.suspend(true);
        assert_eq!(menu.update(true, 2, t0), MenuEvent::None);
        assert_eq!(menu.update(true, 2, t0 + ms(3000)), MenuEvent::None);
        assert!(!menu.is_open());
        menu.update(false, 2, t0 + ms(3100));
        assert_eq!(menu.update(true, 2, t0 + ms(3200)), MenuEvent::Opened);
    }

    #[test]
    fn os_key_repeat_is_one_press_not_taps() {
        let t0 = Instant::now();
        let mut menu = HandoffMenu::default();
        menu.update(true, 3, t0);
        menu.update(false, 3, t0 + ms(50));
        menu.update(true, 3, t0 + ms(100));
        // Repeated downs every 30 ms for 500 ms, then the release: one tap.
        for step in 1..=16 {
            assert_eq!(
                menu.update(true, 3, t0 + ms(100 + step * 30)),
                MenuEvent::None
            );
        }
        assert_eq!(menu.update(false, 3, t0 + ms(700)), MenuEvent::Next);
        assert_eq!(menu.selected(), 1);
    }

    #[test]
    fn a_hold_confirms_once_and_the_held_key_does_not_reopen_the_menu() {
        let t0 = Instant::now();
        let mut menu = HandoffMenu::default();
        menu.update(true, 1, t0);
        menu.update(false, 1, t0 + ms(100));
        menu.update(true, 1, t0 + ms(200));
        assert_eq!(menu.update(true, 1, t0 + ms(1200)), MenuEvent::Confirmed(0));
        assert_eq!(menu.update(true, 1, t0 + ms(1300)), MenuEvent::None);
        assert_eq!(menu.update(true, 1, t0 + ms(2500)), MenuEvent::None);
        assert!(!menu.is_open());
        assert_eq!(menu.update(false, 1, t0 + ms(2600)), MenuEvent::None);
        assert_eq!(menu.update(true, 1, t0 + ms(2700)), MenuEvent::Opened);
    }

    #[test]
    fn a_menu_without_an_eligible_teammate_confirms_nothing() {
        let t0 = Instant::now();
        let mut menu = HandoffMenu::default();
        assert_eq!(menu.update(true, 0, t0), MenuEvent::Opened);
        menu.update(false, 0, t0 + ms(100));
        menu.update(true, 0, t0 + ms(200));
        assert_eq!(menu.update(true, 0, t0 + ms(2200)), MenuEvent::None);
        assert_eq!(menu.update(false, 0, t0 + ms(2300)), MenuEvent::None);
        assert!(menu.is_open());
        assert_eq!(menu.update(false, 0, t0 + ms(7299)), MenuEvent::None);
        assert_eq!(menu.update(false, 0, t0 + ms(7300)), MenuEvent::Closed);
    }

    #[test]
    fn the_selection_wraps() {
        let t0 = Instant::now();
        let mut menu = HandoffMenu::default();
        menu.update(true, 2, t0);
        menu.update(false, 2, t0 + ms(50));
        for (i, at) in [1000u64, 2000].into_iter().enumerate() {
            menu.update(true, 2, t0 + ms(at));
            assert_eq!(menu.update(false, 2, t0 + ms(at + 100)), MenuEvent::Next);
            assert_eq!(menu.selected(), (i + 1) % 2);
        }
    }

    #[test]
    fn a_press_spent_by_a_vanished_highlight_confirms_nothing() {
        let t0 = Instant::now();
        let mut menu = HandoffMenu::default();
        menu.update(true, 2, t0);
        menu.update(false, 2, t0 + ms(50));
        menu.update(true, 2, t0 + ms(100));
        menu.spend_press();
        assert_eq!(menu.update(true, 2, t0 + ms(1500)), MenuEvent::None);
        assert_eq!(menu.update(false, 2, t0 + ms(1600)), MenuEvent::None);
        assert_eq!(menu.selected(), 0);
    }

    #[test]
    fn availability_orders_its_reasons() {
        assert_eq!(
            availability(&member(false, true, true, 5), 5),
            Some(Unavailable::NotInGame)
        );
        assert_eq!(
            availability(&member(true, false, false, 0), 5),
            Some(Unavailable::NotInGame)
        );
        assert_eq!(
            availability(&member(true, true, false, 5), 5),
            Some(Unavailable::NoFreshSave)
        );
        assert_eq!(
            availability(&member(true, true, true, 5), 5),
            Some(Unavailable::AtCap)
        );
        assert_eq!(availability(&member(true, true, true, 4), 5), None);
    }

    #[test]
    fn an_out_or_unknown_member_is_never_offered() {
        for status in [
            ParticipantStatus::Finished,
            ParticipantStatus::Abandoned,
            ParticipantStatus::Disqualified,
        ] {
            let mut m = member(true, true, true, 0);
            m.status = status;
            assert_eq!(availability(&m, 5), Some(Unavailable::Out));
        }
        let mut m = member(true, true, true, 0);
        m.status = ParticipantStatus::Unknown;
        assert_eq!(availability(&m, 5), Some(Unavailable::Unknown));
    }

    #[test]
    fn a_press_begun_with_nobody_eligible_is_spent() {
        let t0 = Instant::now();
        let mut menu = HandoffMenu::default();
        menu.update(true, 0, t0);
        menu.update(false, 0, t0 + ms(100));
        menu.update(true, 0, t0 + ms(200));
        // Someone turns up during the press.
        assert_eq!(menu.update(true, 1, t0 + ms(1500)), MenuEvent::None);
        assert_eq!(menu.update(false, 1, t0 + ms(1600)), MenuEvent::None);
    }
}
