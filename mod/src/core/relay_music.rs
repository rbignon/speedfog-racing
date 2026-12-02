//! The two rules of the relay boss music that are not about the race itself:
//! which flag writes a frame owes (`Held::step`) and how a fight phase is
//! counted from flag reads (`phase`). A flag is held up by raising it: a
//! change is written at once and the raise is repeated every `REASSERT`,
//! because a rest at a grace clears the flags without any loading screen.
//! Fixed slots only: nothing here allocates, so it is safe to call once per
//! game frame. Pure: nothing here reads the game or logs.

use std::time::{Duration, Instant};

/// A wanted flag is raised again this long after its last raise.
pub const REASSERT: Duration = Duration::from_secs(1);
/// The flags stay wanted this long after the connection drops.
pub const LINK_GRACE: Duration = Duration::from_secs(10);

/// Up to three flags to hold up, in the server's order. 0 is an empty slot.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct FlagSet([u32; 3]);

impl FlagSet {
    /// The first three non-zero values of `flags`, in order.
    pub fn from_wire(flags: &[u32]) -> Self {
        let mut slots = [0; 3];
        let mut n = 0;
        for &flag in flags.iter().filter(|&&f| f != 0) {
            if n == slots.len() {
                break;
            }
            slots[n] = flag;
            n += 1;
        }
        Self(slots)
    }

    pub fn is_empty(&self) -> bool {
        self.0[0] == 0
    }

    pub fn contains(&self, flag: u32) -> bool {
        flag != 0 && self.0.contains(&flag)
    }

    /// The non-empty slots.
    pub fn iter(&self) -> impl Iterator<Item = u32> + '_ {
        self.0.iter().copied().filter(|&f| f != 0)
    }
}

/// The holder's two flags to read, the first two non-zero values of `flags`.
/// 0 is none.
pub fn watch_from_wire(flags: &[u32]) -> [u32; 2] {
    let mut watch = [0; 2];
    let mut n = 0;
    for &flag in flags.iter().filter(|&&f| f != 0) {
        if n == watch.len() {
            break;
        }
        watch[n] = flag;
        n += 1;
    }
    watch
}

/// How many watch flags read raised, counted from the first: the count stops
/// at the first flag that is not raised, unnamed (0) or unreadable (`None`).
pub fn phase(watch: [u32; 2], reads: [Option<bool>; 2]) -> u8 {
    let mut count = 0;
    for (flag, read) in watch.iter().zip(reads) {
        if *flag == 0 || read != Some(true) {
            break;
        }
        count += 1;
    }
    count
}

/// What one frame writes.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Writes {
    pub lower: FlagSet,
    pub raise: FlagSet,
}

/// The flags this mod raised in the current loaded stretch.
#[derive(Debug, Default)]
pub struct Held {
    raised: FlagSet,
    last_raise: Option<Instant>,
}

impl Held {
    /// The writes owed this frame to hold `wanted` up. `lower` is every raised
    /// flag `wanted` does not hold; `raise` is all of `wanted` when it differs
    /// from what is raised, or when `REASSERT` has passed since the last
    /// raise, and empty otherwise. Afterwards `raised()` is `wanted`.
    pub fn step(&mut self, wanted: FlagSet, now: Instant) -> Writes {
        let mut lower = FlagSet::default();
        let mut n = 0;
        for flag in self.raised.iter().filter(|&f| !wanted.contains(f)) {
            lower.0[n] = flag;
            n += 1;
        }
        let due = wanted != self.raised
            || self
                .last_raise
                .is_none_or(|at| now.saturating_duration_since(at) >= REASSERT);
        let raise = if due && !wanted.is_empty() {
            self.last_raise = Some(now);
            wanted
        } else {
            FlagSet::default()
        };
        self.raised = wanted;
        Writes { lower, raise }
    }

    /// A loading exit: the game cleared the flags, so nothing is lowered.
    pub fn forget(&mut self) {
        self.raised = FlagSet::default();
        self.last_raise = None;
    }

    pub fn raised(&self) -> FlagSet {
        self.raised
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const M: u32 = 100;
    const M2: u32 = 101;
    const H1: u32 = 200;

    fn set(flags: &[u32]) -> FlagSet {
        FlagSet::from_wire(flags)
    }

    #[test]
    fn from_wire_keeps_the_first_three_non_zero_flags_in_order() {
        let flags = set(&[0, 5, 6, 7, 8]);
        assert_eq!(flags.iter().collect::<Vec<_>>(), vec![5, 6, 7]);
        assert_eq!(watch_from_wire(&[0, 5, 6, 7]), [5, 6]);
    }

    #[test]
    fn nothing_wanted_and_nothing_raised_writes_nothing() {
        let mut held = Held::default();
        assert_eq!(held.step(set(&[]), Instant::now()), Writes::default());
    }

    #[test]
    fn a_wanted_set_is_raised_at_once_then_again_every_second() {
        let mut held = Held::default();
        let t0 = Instant::now();
        let ms = Duration::from_millis;
        assert_eq!(held.step(set(&[M]), t0).raise, set(&[M]));
        assert_eq!(held.step(set(&[M]), t0 + ms(500)), Writes::default());
        assert_eq!(held.step(set(&[M]), t0 + ms(1000)).raise, set(&[M]));
        assert_eq!(held.step(set(&[M]), t0 + ms(1100)), Writes::default());
    }

    #[test]
    fn a_flag_no_longer_wanted_is_lowered_and_the_others_raised_again() {
        let mut held = Held::default();
        let t0 = Instant::now();
        held.step(set(&[M, H1]), t0);
        let w = held.step(set(&[M]), t0 + Duration::from_millis(10));
        assert_eq!(w.lower, set(&[H1]));
        assert_eq!(w.raise, set(&[M]));
    }

    #[test]
    fn another_theme_lowers_the_old_flag_and_raises_the_new_one() {
        let mut held = Held::default();
        let t0 = Instant::now();
        held.step(set(&[M]), t0);
        let w = held.step(set(&[M2]), t0 + Duration::from_millis(10));
        assert_eq!(w.lower, set(&[M]));
        assert_eq!(w.raise, set(&[M2]));
    }

    #[test]
    fn nothing_wanted_any_more_lowers_everything_once() {
        let mut held = Held::default();
        let t0 = Instant::now();
        held.step(set(&[M, H1]), t0);
        let w = held.step(set(&[]), t0 + Duration::from_millis(10));
        assert_eq!(w.lower, set(&[M, H1]));
        assert!(w.raise.is_empty());
        assert_eq!(
            held.step(set(&[]), t0 + Duration::from_secs(5)),
            Writes::default()
        );
    }

    #[test]
    fn forget_drops_the_flags_without_a_write() {
        let mut held = Held::default();
        let t0 = Instant::now();
        held.step(set(&[M]), t0);
        held.forget();
        assert!(held.raised().is_empty());
        let w = held.step(set(&[M]), t0 + Duration::from_millis(10));
        assert_eq!(w.raise, set(&[M]));
        assert!(w.lower.is_empty());

        held.forget();
        let w = held.step(set(&[]), t0 + Duration::from_millis(20));
        assert_eq!(w, Writes::default());
    }

    #[test]
    fn the_phase_counts_raised_flags_from_the_first() {
        let (t, f) = (Some(true), Some(false));
        assert_eq!(phase([5, 6], [t, t]), 2);
        assert_eq!(phase([5, 6], [t, f]), 1);
        assert_eq!(phase([5, 6], [f, t]), 0);
        assert_eq!(phase([5, 6], [None, t]), 0);
        assert_eq!(phase([5, 6], [t, None]), 1);
        assert_eq!(phase([5, 0], [t, t]), 1);
        assert_eq!(phase([0, 0], [t, t]), 0);
    }
}
