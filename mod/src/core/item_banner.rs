//! Geometry and text of the race item overlay: the top-centre banner and the
//! seconds-left column of the reminder rows.
//!
//! Everything derives from the display size, so a resolution change is picked
//! up by the next frame. Proportions are fractions of the screen width (the
//! banner block hangs from a fraction of its height).

use std::fmt::Write;
use std::time::Duration;

/// Banner block top, as a fraction of the display height (under the compass).
const BLOCK_TOP: f32 = 0.13;
/// Backdrop band alpha where it is flat, over the page ground colour.
pub const BAND_ALPHA: f32 = 0.5;
/// How far the band fades out left and right of its flat part, as a fraction
/// of the sizing width.
const BAND_FADE: f32 = 0.12;
/// How far the flat part reaches past the block it backs, on every side,
/// likewise.
const BAND_PAD: f32 = 0.004;
/// How far the band fades out above and below its flat part, likewise.
const BAND_FEATHER: f32 = 0.010;
const ICON: f32 = 0.075;
const TITLE: f32 = 0.034;
const LINE: f32 = 0.016;
const DETAIL: f32 = 0.012;
const TITLE_GAP: f32 = 0.004;
const LINE_GAP: f32 = 0.005;
const DETAIL_GAP: f32 = 0.002;
/// Letter spacing of the title, in em.
const TITLE_TRACKING_EM: f32 = 0.08;
/// Body faces are laid out at this multiple of their pixel size per line.
const BODY_LINE_HEIGHT: f32 = 1.25;

/// Pixel sizes and vertical positions of the banner, for one display size.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BannerLayout {
    pub center_x: f32,
    pub icon_size: f32,
    pub icon_y: f32,
    pub title_px: f32,
    pub title_y: f32,
    /// Extra advance after each title glyph.
    pub title_tracking: f32,
    pub line_px: f32,
    pub line_y: f32,
    pub detail_px: f32,
    pub detail_y: f32,
    /// Offset of the 1 px dark shadow under each text and the icon.
    pub shadow: f32,
    /// Widest line or detail the banner draws, cut beyond it. Infinite for a
    /// banner with an icon, whose texts are a race item's.
    pub text_max_width: f32,
}

impl BannerLayout {
    /// Bottom of what the banner draws: its detail's, else its line's.
    pub fn bottom(&self, detail: bool) -> f32 {
        if detail {
            self.detail_y + self.detail_px
        } else {
            self.line_y + self.line_px
        }
    }
}

pub fn banner_layout(display: [f32; 2]) -> BannerLayout {
    let [dw, dh] = display;
    let icon_size = ICON * dw;
    let icon_y = BLOCK_TOP * dh;
    let title_px = TITLE * dw;
    let title_y = icon_y + icon_size + TITLE_GAP * dw;
    let line_px = LINE * dw;
    let line_y = title_y + title_px + LINE_GAP * dw;
    let detail_px = DETAIL * dw;
    let detail_y = line_y + line_px * BODY_LINE_HEIGHT + DETAIL_GAP * dw;
    BannerLayout {
        center_x: dw * 0.5,
        icon_size,
        icon_y,
        title_px,
        title_y,
        title_tracking: TITLE_TRACKING_EM * title_px,
        line_px,
        line_y,
        detail_px,
        detail_y,
        shadow: 1.0,
        text_max_width: f32::INFINITY,
    }
}

/// The banner's layout with or without its icon. A banner with no icon (the
/// relay's transient ones) hangs from the relay block's top and takes its
/// sizes and its text limit (its line names a runner, a boss or a zone), so
/// it lands where the waiting banner and the menu are; one with an icon is
/// `banner_layout`.
pub fn banner_layout_for(display: [f32; 2], has_icon: bool) -> BannerLayout {
    if has_icon {
        return banner_layout(display);
    }
    let block = relay_block_layout(display, 0);
    BannerLayout {
        center_x: block.center_x,
        icon_size: 0.0,
        icon_y: block.title_y,
        title_px: block.title_px,
        title_y: block.title_y,
        title_tracking: block.title_tracking,
        line_px: block.line_px,
        line_y: block.line_y,
        detail_px: block.detail_px,
        detail_y: block.detail_y,
        shadow: block.shadow,
        text_max_width: block.text_max_width,
    }
}

/// Menu rows are this many line heights tall.
const ROW_HEIGHT: f32 = 1.6;
/// Width of the menu, as a fraction of the sizing width.
const MENU_WIDTH: f32 = 0.328;
/// Widest text a relay block draws, as a fraction of the sizing width: the
/// limit the drawing cuts names and zones to with `truncate_to_width`.
const TEXT_MAX_WIDTH: f32 = 0.7;
/// The hold bar's height: a fraction of the display height, at least 3 px.
const BAR_HEIGHT: f32 = 0.0042;
/// Gap between the detail's line and the hold bar under it, in detail
/// heights.
const BAR_GAP: f32 = 0.8;
/// The sizing width never exceeds this many widths per height, so an
/// ultrawide keeps the proportions of a 16:9 screen of its height.
const SIZING_ASPECT: f32 = 16.0 / 9.0;

/// Pixel sizes and vertical positions of the relay block (the waiting
/// banner and the holder's menu), for one display size. It stacks as the
/// item banner does, minus the icon: the title hangs from `BLOCK_TOP`, then
/// either the line or the menu rows start at `line_y`, then the detail.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct RelayBlockLayout {
    pub center_x: f32,
    pub title_px: f32,
    pub title_y: f32,
    pub title_tracking: f32,
    pub line_px: f32,
    pub line_y: f32,
    pub detail_px: f32,
    pub detail_y: f32,
    /// Height of one menu row; row `i` starts at `line_y + i * row_height`.
    pub row_height: f32,
    pub menu_width: f32,
    /// Widest a text of the block may draw; longer is cut to it.
    pub text_max_width: f32,
    pub bar_height: f32,
    /// Top of the hold bar the waiting banner draws under its detail.
    pub bar_y: f32,
    pub shadow: f32,
}

impl RelayBlockLayout {
    /// Top of menu row `i`; `row_top(rows)` is where a line under the last
    /// row (the menu's note) starts.
    pub fn row_top(&self, i: usize) -> f32 {
        self.line_y + i as f32 * self.row_height
    }

    /// Bottom of what the waiting banner draws: its hold bar's (drawn only
    /// under a detail), else its detail's, else its line's.
    pub fn wait_bottom(&self, detail: bool, hold_bar: bool) -> f32 {
        match (detail, hold_bar) {
            (true, true) => self.bar_y + self.bar_height,
            (true, false) => self.detail_y + self.detail_px,
            (false, _) => self.line_y + self.line_px,
        }
    }
}

/// The block's layout with `rows` menu rows (0 for the waiting banner).
pub fn relay_block_layout(display: [f32; 2], rows: usize) -> RelayBlockLayout {
    let [dw, dh] = display;
    let unit = dw.min(dh * SIZING_ASPECT);
    let title_px = TITLE * unit;
    let title_y = BLOCK_TOP * dh;
    let line_px = LINE * unit;
    let line_y = title_y + title_px + LINE_GAP * unit;
    let row_height = ROW_HEIGHT * line_px;
    let body = if rows == 0 {
        line_px * BODY_LINE_HEIGHT
    } else {
        rows as f32 * row_height
    };
    let detail_px = DETAIL * unit;
    let detail_y = line_y + body + DETAIL_GAP * unit;
    RelayBlockLayout {
        center_x: dw * 0.5,
        title_px,
        title_y,
        title_tracking: TITLE_TRACKING_EM * title_px,
        line_px,
        line_y,
        detail_px,
        detail_y,
        row_height,
        menu_width: MENU_WIDTH * unit,
        text_max_width: TEXT_MAX_WIDTH * unit,
        bar_height: (BAR_HEIGHT * dh).max(3.0),
        bar_y: detail_y + detail_px * (BODY_LINE_HEIGHT + BAR_GAP),
        shadow: 1.0,
    }
}

/// Measured widths of the texts of a block, in pixels (the drawing asks
/// ImGui; the layout cannot).
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct RelayBlockWidths {
    pub title: f32,
    pub line: f32,
    pub detail: f32,
    /// The widest menu row's text, 0 without a menu.
    pub rows: f32,
}

/// The block's bounding box on screen: left, top, right, bottom. Every text
/// is clamped to `text_max_width` (what the drawing cuts it to), the menu is
/// at least `menu_width` wide, the box is centred and never leaves the
/// display.
pub fn relay_block_bounds(
    layout: &RelayBlockLayout,
    display: [f32; 2],
    rows: usize,
    widths: RelayBlockWidths,
) -> [f32; 4] {
    let clamp = |w: f32| w.clamp(0.0, layout.text_max_width);
    let mut half = clamp(widths.title)
        .max(clamp(widths.line))
        .max(clamp(widths.detail))
        .max(clamp(widths.rows))
        * 0.5;
    if rows > 0 {
        half = half.max(layout.menu_width * 0.5);
    }
    half = half.min(display[0] * 0.5);
    let bottom = layout.detail_y + layout.detail_px;
    [
        layout.center_x - half,
        layout.title_y,
        layout.center_x + half,
        bottom,
    ]
}

/// The backdrop band behind a top-centre block: flat behind the block, fading
/// out on every side. Per axis, four coordinates in screen order: where the
/// band starts to show, the flat part's two ends, where it has faded out.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct BackdropBand {
    /// Left to right.
    pub x: [f32; 4],
    /// Top to bottom.
    pub y: [f32; 4],
}

/// The band behind `block` (left, top, right, bottom, as
/// `relay_block_bounds` gives them).
pub fn backdrop_band(display: [f32; 2], block: [f32; 4]) -> BackdropBand {
    let [dw, dh] = display;
    let unit = dw.min(dh * SIZING_ASPECT);
    let pad = BAND_PAD * unit;
    let [left, top, right, bottom] = [
        block[0] - pad,
        block[1] - pad,
        block[2] + pad,
        block[3] + pad,
    ];
    let (fade, feather) = (BAND_FADE * unit, BAND_FEATHER * unit);
    BackdropBand {
        x: [left - fade, left, right, right + fade],
        y: [top - feather, top, bottom, bottom + feather],
    }
}

/// Write the time left of a reminder as whole seconds, rounded up so a row
/// never reads `0s` while it is still on screen.
pub fn write_seconds_left(buf: &mut String, left: Duration) {
    let secs = left.as_millis().div_ceil(1000);
    write!(buf, "{}s", secs).ok();
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn banner_stacks_top_to_bottom_without_overlap() {
        for display in [[1280.0, 720.0], [1920.0, 1080.0], [3840.0, 2160.0]] {
            let l = banner_layout(display);
            assert!(l.icon_y + l.icon_size <= l.title_y);
            assert!(l.title_y + l.title_px <= l.line_y);
            assert!(l.line_y + l.line_px <= l.detail_y);
        }
    }

    #[test]
    fn banner_scales_with_the_display() {
        let hd = banner_layout([1920.0, 1080.0]);
        let uhd = banner_layout([3840.0, 2160.0]);
        assert!((uhd.title_px - 2.0 * hd.title_px).abs() < 0.01);
        assert!((uhd.detail_y - 2.0 * hd.detail_y).abs() < 0.01);
        assert!((hd.center_x - 960.0).abs() < f32::EPSILON);
    }

    #[test]
    fn seconds_left_round_up() {
        let mut buf = String::new();
        for (ms, want) in [(14_200, "15s"), (100, "1s"), (3_000, "3s"), (15_000, "15s")] {
            buf.clear();
            write_seconds_left(&mut buf, Duration::from_millis(ms));
            assert_eq!(buf, want);
        }
    }

    #[test]
    fn the_relay_block_stacks_without_overlap() {
        for display in [
            [1280.0, 720.0],
            [1920.0, 1080.0],
            [2560.0, 1440.0],
            [3440.0, 1440.0],
            [3840.0, 2160.0],
        ] {
            for rows in 0..=5 {
                let l = relay_block_layout(display, rows);
                assert!(l.title_y + l.title_px <= l.line_y, "{display:?} {rows}");
                let body = if rows == 0 {
                    l.line_px
                } else {
                    rows as f32 * l.row_height
                };
                assert!(l.line_y + body <= l.detail_y, "{display:?} {rows}");
                assert_eq!(l.title_y, banner_layout(display).icon_y);
            }
        }
    }

    #[test]
    fn the_relay_block_sizes_follow_the_height_on_an_ultrawide() {
        let wide = relay_block_layout([3440.0, 1440.0], 3);
        let hd = relay_block_layout([2560.0, 1440.0], 3);
        assert_eq!(wide.title_px, hd.title_px);
        assert_eq!(wide.menu_width, hd.menu_width);
        assert_eq!(wide.center_x, 1720.0);
        // A 16:9 display sizes from its width, as the item banner does.
        let l = relay_block_layout([1920.0, 1080.0], 0);
        assert_eq!(l.title_px, banner_layout([1920.0, 1080.0]).title_px);
        assert!((l.menu_width - 0.328 * 1920.0).abs() < 0.01);
        assert!((l.bar_height - 0.0042 * 1080.0).abs() < 0.01);
        assert_eq!(relay_block_layout([320.0, 180.0], 0).bar_height, 3.0);
    }

    #[test]
    fn a_long_text_is_cut_inside_the_display() {
        for display in [
            [1280.0, 720.0],
            [1920.0, 1080.0],
            [2560.0, 1440.0],
            [3440.0, 1440.0],
            [800.0, 800.0],
        ] {
            let l = relay_block_layout(display, 4);
            let b = relay_block_bounds(
                &l,
                display,
                4,
                RelayBlockWidths {
                    title: 1e6,
                    line: 1e6,
                    detail: 1e6,
                    rows: 1e6,
                },
            );
            assert!(b[0] >= 0.0 && b[2] <= display[0], "{display:?} {b:?}");
            assert!((b[2] - b[0] - l.text_max_width).abs() < 0.01);
            assert!(b[1] >= l.title_y);
            // Narrow text still gets the menu's width.
            let b = relay_block_bounds(&l, display, 4, RelayBlockWidths::default());
            assert!((b[2] - b[0] - l.menu_width).abs() < 0.01);
            assert!(((b[0] + b[2]) * 0.5 - l.center_x).abs() < 0.01);
        }
    }

    #[test]
    fn a_banner_without_an_icon_sits_where_the_relay_block_does() {
        for display in [[1920.0, 1080.0], [1280.0, 720.0], [3440.0, 1440.0]] {
            let block = relay_block_layout(display, 0);
            let bare = banner_layout_for(display, false);
            assert_eq!(bare.title_y, block.title_y);
            assert_eq!(bare.line_y, block.line_y);
            assert_eq!(bare.detail_y, block.detail_y);
            assert_eq!(bare.title_px, block.title_px);
            // An item banner with its icon is untouched.
            assert_eq!(banner_layout_for(display, true), banner_layout(display));
        }
        // At 1080p the icon's slot is what the bare banner gives back.
        let with = banner_layout([1920.0, 1080.0]);
        let bare = banner_layout_for([1920.0, 1080.0], false);
        assert!(with.title_y - bare.title_y > 100.0);
    }

    #[test]
    fn the_blocks_own_rectangles_stack_without_overlap() {
        for display in [[1280.0, 720.0], [1920.0, 1080.0], [3440.0, 1440.0]] {
            let wait = relay_block_layout(display, 0);
            assert!(wait.bar_y > wait.detail_y + wait.detail_px);
            let menu = relay_block_layout(display, 3);
            assert_eq!(menu.row_top(0), menu.line_y);
            assert!((menu.row_top(1) - menu.row_top(0) - menu.row_height).abs() < 0.01);
            // With a note row under three rows, the detail still clears it.
            let noted = relay_block_layout(display, 4);
            assert!((noted.row_top(3) - menu.row_top(3)).abs() < 0.01);
            assert!(noted.detail_y >= noted.row_top(4));
        }
    }

    #[test]
    fn a_banner_with_no_icon_cuts_its_texts_where_the_relay_block_does() {
        for display in [[1280.0, 720.0], [1920.0, 1080.0], [3440.0, 1440.0]] {
            // It carries a runner's name and a boss's or a zone's, like the
            // waiting banner whose place and sizes it takes: the same limit
            // keeps its band inside the block's widest one.
            let bare = banner_layout_for(display, false);
            let wait = relay_block_layout(display, 0);
            assert_eq!(bare.text_max_width, wait.text_max_width);
            assert!(bare.text_max_width < display[0]);
            // A race item's texts are the catalog's: never cut.
            assert!(banner_layout_for(display, true)
                .text_max_width
                .is_infinite());
        }
    }

    /// The blocks a band backs, at their widest and narrowest.
    fn band_blocks(display: [f32; 2]) -> Vec<[f32; 4]> {
        let item = banner_layout(display);
        let wait = relay_block_layout(display, 0);
        let menu = relay_block_layout(display, 4);
        let cx = wait.center_x;
        let half = wait.text_max_width * 0.5;
        vec![
            [cx - half, item.icon_y, cx + half, item.bottom(true)],
            [cx - 40.0, item.icon_y, cx + 40.0, item.bottom(false)],
            [
                cx - half,
                wait.title_y,
                cx + half,
                wait.wait_bottom(true, true),
            ],
            [
                cx - 40.0,
                wait.title_y,
                cx + 40.0,
                wait.wait_bottom(false, false),
            ],
            relay_block_bounds(&menu, display, 4, RelayBlockWidths::default()),
        ]
    }

    #[test]
    fn the_band_is_flat_behind_its_block_and_fades_on_every_side() {
        for display in [
            [1280.0, 720.0],
            [1920.0, 1080.0],
            [3440.0, 1440.0],
            [800.0, 800.0],
        ] {
            for block in band_blocks(display) {
                let b = backdrop_band(display, block);
                assert!(
                    b.x[1] <= block[0] && b.x[2] >= block[2],
                    "{display:?} {b:?}"
                );
                assert!(
                    b.y[1] <= block[1] && b.y[2] >= block[3],
                    "{display:?} {b:?}"
                );
                assert!(b.x[0] < b.x[1] && b.x[2] < b.x[3], "{display:?} {b:?}");
                assert!(b.y[0] < b.y[1] && b.y[2] < b.y[3], "{display:?} {b:?}");
                // Centred on the block, both ways.
                let mid = (block[0] + block[2]) * 0.5;
                assert!(((b.x[0] + b.x[3]) * 0.5 - mid).abs() < 0.01);
                assert!(((b.x[1] + b.x[2]) * 0.5 - mid).abs() < 0.01);
                assert!(((b.y[1] - b.y[0]) - (b.y[3] - b.y[2])).abs() < 0.01);
            }
        }
    }

    #[test]
    fn the_band_stays_around_its_block() {
        // The top of the screen (the game's own bars) is left alone: above
        // and below, the band reaches less than a title's height past the
        // block.
        for display in [[1280.0, 720.0], [1920.0, 1080.0], [3440.0, 1440.0]] {
            let title_px = relay_block_layout(display, 0).title_px;
            for block in band_blocks(display) {
                let b = backdrop_band(display, block);
                assert!(b.y[0] > 0.0 && b.y[0] > block[1] - title_px, "{display:?}");
                assert!(b.y[3] < block[3] + title_px, "{display:?}");
            }
        }
    }

    #[test]
    fn the_band_margins_follow_the_sizing_width() {
        let around = |display: [f32; 2]| {
            let b = backdrop_band(display, [100.0, 100.0, 200.0, 150.0]);
            (b.x[1] - b.x[0], b.y[1] - b.y[0], 100.0 - b.y[1])
        };
        let hd = around([1920.0, 1080.0]);
        let uhd = around([3840.0, 2160.0]);
        assert!((uhd.0 - 2.0 * hd.0).abs() < 0.01);
        assert!((uhd.1 - 2.0 * hd.1).abs() < 0.01);
        assert!((uhd.2 - 2.0 * hd.2).abs() < 0.01);
        // An ultrawide keeps the margins of a 16:9 screen of its height.
        assert_eq!(around([3440.0, 1440.0]), around([2560.0, 1440.0]));
    }

    #[test]
    fn a_block_ends_under_the_last_thing_it_draws() {
        for display in [[1280.0, 720.0], [1920.0, 1080.0], [3440.0, 1440.0]] {
            let item = banner_layout(display);
            assert!(item.bottom(false) >= item.line_y + item.line_px);
            assert!(item.bottom(false) <= item.detail_y);
            assert!(item.bottom(true) >= item.detail_y + item.detail_px);
            let wait = relay_block_layout(display, 0);
            assert!(wait.wait_bottom(false, false) >= wait.line_y + wait.line_px);
            assert!(wait.wait_bottom(false, false) <= wait.detail_y);
            assert!(wait.wait_bottom(true, false) >= wait.detail_y + wait.detail_px);
            assert!(wait.wait_bottom(true, false) <= wait.bar_y);
            assert!(wait.wait_bottom(true, true) >= wait.bar_y + wait.bar_height);
            // No hold bar is drawn without the detail it goes under.
            assert_eq!(
                wait.wait_bottom(false, true),
                wait.wait_bottom(false, false)
            );
        }
    }
}
