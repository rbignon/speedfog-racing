//! Race UI - ImGui overlay for SpeedFog Racing

use std::borrow::Cow;
use std::fmt::Write;
use std::time::Duration;

use hudhook::imgui::{
    Condition, FontConfig, FontGlyphRanges, FontSource, Image, StyleColor, StyleVar, WindowFlags,
};
use hudhook::{ImguiRenderLoop, RenderContext};
use tracing::{error, info};

use crate::core::countdown::{
    countdown_frame, countdown_layout, ring_arc, GlyphLabel, COUNTDOWN_FONT_ATLAS_PX,
    DIGIT_INK_CENTER,
};
use crate::core::format::{holder_column, LeaderboardMode, LeaderboardView};
use crate::core::item_banner::{
    backdrop_band, banner_layout_for, relay_block_bounds, relay_block_layout, write_seconds_left,
    BackdropBand, RelayBlockWidths, BAND_ALPHA,
};
use crate::core::item_feed::FeedTone;
use crate::core::protocol::{ParticipantStatus, RaceStatus};
use crate::core::relay_view::{BlockTone, MenuRow, MENU_TITLE, PANEL_LABEL};
use crate::core::write_participant_right_text;
use crate::profile_span;

use super::config::OverlayAnchor;
use super::death_icon::DeathIcon;
use super::race_item_icons::RaceItemIcons;
#[cfg(debug_assertions)]
use super::tracker::FlagReadResult;
use super::tracker::{
    ExitRow, ExitsRenderCache, LeaderboardRowCache, OverlayFonts, RaceTracker, RenderBuffers,
    EMBEDDED_FONT_DISPLAY, EMBEDDED_FONT_MONO, EMBEDDED_FONT_SYMBOLS,
    LEADERBOARD_REFRESH_INTERVAL_MS, MAX_CONSECUTIVE_UPDATE_PANICS,
};
use super::websocket::ConnectionStatus;

/// Atlas pixel sizes of the banner faces (about the 1080p banner sizes).
const BANNER_TITLE_ATLAS_PX: f32 = 64.0;
const BANNER_BODY_ATLAS_PX: f32 = 32.0;
/// A relay block's title is drawn with letter spacing, which `truncate_to_width`
/// does not measure: it is cut to this share of the block's width so the
/// tracked glyphs still fit it.
const TITLE_CUT_SHARE: f32 = 0.8;
/// Stands for the seconds left on a pending ink's row (`render_item_reminders`).
const INK_PENDING_LABEL: &str = "pending";

/// What a relay team's leaderboard row draws for its names, cut on refresh
/// (`refresh_leaderboard_cache`): the team's, its holder's (empty for none)
/// and where the holders' column starts, from the name's left.
#[derive(Clone, Copy)]
struct TeamRow<'a> {
    name: &'a str,
    holder: &'a str,
    holder_offset: f32,
}

impl ImguiRenderLoop for RaceTracker {
    fn initialize<'a>(
        &'a mut self,
        ctx: &mut hudhook::imgui::Context,
        render_context: &'a mut dyn RenderContext,
    ) {
        let font_size = self.config.overlay.font_size;

        // The charter faces carry the latin ranges; the symbol ranges come
        // from Source Sans 3, merged into every face (Public Sans, Barlow
        // Condensed and Spline Sans Mono all lack ● and →).
        const LATIN_RANGES: &[u32] = &[
            0x0020, 0x00FF, // Basic Latin + Latin Supplement
            0x2000, 0x206F, // General Punctuation (…, –)
            0,
        ];
        const SYMBOL_RANGES: &[u32] = &[
            0x2500, 0x25FF, // Box Drawing + Block Elements + Geometric Shapes (●)
            0x2190, 0x21FF, // Arrows (→)
            0,
        ];

        // A failed explicit font_path used to fall back to ImGui's builtin
        // face; falling back to the embedded body keeps the overlay coherent.
        let body_data: &[u8] = match self.font_data {
            Some(ref d) => d,
            None => super::tracker::EMBEDDED_FONT,
        };

        let fonts = ctx.fonts();
        let mut add_face = |data: &[u8], size_pixels: f32| {
            fonts.add_font(&[
                FontSource::TtfData {
                    data,
                    size_pixels,
                    config: Some(FontConfig {
                        glyph_ranges: FontGlyphRanges::from_slice(LATIN_RANGES),
                        ..FontConfig::default()
                    }),
                },
                FontSource::TtfData {
                    data: EMBEDDED_FONT_SYMBOLS,
                    size_pixels,
                    config: Some(FontConfig {
                        glyph_ranges: FontGlyphRanges::from_slice(SYMBOL_RANGES),
                        ..FontConfig::default()
                    }),
                },
            ])
        };

        // The mono face runs a step smaller, like the site (data 0.8rem
        // against body 0.9375rem): at equal pixel size its tall x-height
        // reads a size bigger than the other faces. The condensed display
        // face runs a step bigger for the same reason in reverse: its
        // narrow set reads a size smaller.
        const MONO_SCALE: f32 = 0.85;
        const DISPLAY_SCALE: f32 = 1.15;
        let small_size = (font_size * MONO_SCALE).round();

        // First added face is the atlas default (body)
        let _body = add_face(body_data, font_size);
        let display = add_face(EMBEDDED_FONT_DISPLAY, (font_size * DISPLAY_SCALE).round());
        let mono = add_face(EMBEDDED_FONT_MONO, small_size);
        // Body at the mono pixel size: names inside mono rows
        let body_small = add_face(body_data, small_size);

        // The countdown face: the display face again, rasterized once at a
        // size the whole screen can carry and scaled down at draw time, since
        // its drawn size follows the display resolution rather than
        // `font_size`. Only the glyphs it ever draws are packed, and at this
        // size the rasterizer's default 3x horizontal oversampling would
        // triple the atlas footprint for no visible gain.
        const COUNTDOWN_RANGES: &[u32] = &[
            0x0021, 0x0021, // !
            0x0030, 0x0039, // digits
            0x0047, 0x0047, // G
            0x004F, 0x004F, // O
            0,
        ];
        let countdown = fonts.add_font(&[FontSource::TtfData {
            data: EMBEDDED_FONT_DISPLAY,
            size_pixels: COUNTDOWN_FONT_ATLAS_PX,
            config: Some(FontConfig {
                glyph_ranges: FontGlyphRanges::from_slice(COUNTDOWN_RANGES),
                oversample_h: 1,
                oversample_v: 1,
                ..FontConfig::default()
            }),
        }]);

        // Race item banner faces: the display and body faces again, rasterized
        // once at a size close to the 1080p banner and scaled at draw time,
        // since the banner follows the display resolution. The title is
        // uppercase by construction; the body lines are mixed case.
        const BANNER_RANGES: &[u32] = &[
            0x0020, 0x007E, // Basic Latin
            0x00A0, 0x00FF, // Latin Supplement
            0x2026, 0x2026, // … (the cut of a long name, `truncate_to_width`)
            0,
        ];
        let mut add_banner_face = |data: &[u8], size_pixels: f32| {
            fonts.add_font(&[FontSource::TtfData {
                data,
                size_pixels,
                config: Some(FontConfig {
                    glyph_ranges: FontGlyphRanges::from_slice(BANNER_RANGES),
                    oversample_h: 1,
                    oversample_v: 1,
                    ..FontConfig::default()
                }),
            }])
        };
        let banner_title = add_banner_face(EMBEDDED_FONT_DISPLAY, BANNER_TITLE_ATLAS_PX);
        let banner_body = add_banner_face(body_data, BANNER_BODY_ATLAS_PX);

        self.overlay_fonts = Some(OverlayFonts {
            body_small,
            display,
            mono,
            countdown,
            banner_title,
            banner_body,
        });

        info!(
            size = font_size,
            "Overlay fonts registered (body, display, mono, countdown)"
        );

        // Load death icon texture.
        // Wrapped in catch_unwind because render_context.load_texture() can panic
        // when the DX12 command queue isn't fully initialized yet.
        match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            DeathIcon::load(render_context)
        })) {
            Ok(Ok(icon)) => {
                info!("Loaded death icon texture");
                self.death_icon = Some(icon);
            }
            Ok(Err(e)) => {
                error!(error = %e, "Failed to load death icon");
            }
            Err(payload) => {
                error!(
                    panic = crate::panic_message(payload.as_ref()),
                    "Death icon texture load panicked (DX12 not ready?)"
                );
            }
        }

        // Race item icons, same guard as the death icon.
        match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            RaceItemIcons::load(render_context)
        })) {
            Ok(Ok(icons)) => {
                info!("Loaded race item icon textures");
                self.race_item_icons = Some(icons);
            }
            Ok(Err(e)) => {
                error!(error = %e, "Failed to load race item icons");
            }
            Err(payload) => {
                error!(
                    panic = crate::panic_message(payload.as_ref()),
                    "Race item icon load panicked (DX12 not ready?)"
                );
            }
        }
    }

    fn render(&mut self, ui: &mut hudhook::imgui::Ui) {
        if self.tracking_disabled {
            build_hidden_window(ui);
            crate::core::profile::frame_mark();
            return;
        }

        // Tracking runs first, isolated: a transient panic (e.g. a memory
        // read during a weird load) skips this frame and retries; only a
        // durably-broken loop latches everything off.
        match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| self.update(ui))) {
            Ok(()) => self.consecutive_update_panics = 0,
            Err(payload) => {
                self.consecutive_update_panics += 1;
                error!(
                    panic = crate::panic_message(payload.as_ref()),
                    consecutive = self.consecutive_update_panics,
                    "Update panicked; skipping this frame"
                );
                if self.consecutive_update_panics >= MAX_CONSECUTIVE_UPDATE_PANICS {
                    self.tracking_disabled = true;
                    error!(
                        "Update panicking persistently; tracking disabled until the game restarts"
                    );
                    // Nothing restores a running memory effect after this:
                    // the camera rows would stay as written until the game
                    // exits. Guarded like `update`, it runs outside it.
                    if std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                        self.restore_memory_defaults()
                    }))
                    .is_err()
                    {
                        error!("Memory defaults not restored (the restore panicked)");
                    }
                }
                build_hidden_window(ui);
                crate::core::profile::frame_mark();
                return;
            }
        }

        if self.overlay_panicked {
            build_hidden_window(ui);
            crate::core::profile::frame_mark();
            return;
        }

        if let Err(payload) =
            std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| self.render_frame(ui)))
        {
            self.overlay_panicked = true;
            error!(
                panic = crate::panic_message(payload.as_ref()),
                "Overlay draw panicked; overlay hidden until the game restarts (tracking continues)"
            );
            build_hidden_window(ui);
            crate::core::profile::frame_mark();
        }
    }
}

impl RaceTracker {
    fn render_frame(&mut self, ui: &hudhook::imgui::Ui) {
        profile_span!("frame");

        // Always build a window (hudhook crashes otherwise)
        if !self.show_ui {
            build_hidden_window(ui);
            crate::core::profile::frame_mark();
            return;
        }

        // Take pre-allocated buffers out of self so sub-methods can borrow
        // self immutably while mutating the buffers.
        let mut bufs = std::mem::take(&mut self.render_bufs);

        let c = &self.cached_colors;

        // Push style colors (auto-popped when tokens drop)
        let _bg_token = ui.push_style_color(StyleColor::WindowBg, c.bg);
        let _text_token = ui.push_style_color(StyleColor::Text, c.text);
        let _text_disabled_token = ui.push_style_color(StyleColor::TextDisabled, c.text_disabled);
        let _border_token = ui.push_style_color(StyleColor::Border, c.border);

        let [dw, dh] = ui.io().display_size;
        let scale = self.config.overlay.font_size / 16.0;
        let max_width = 320.0 * scale;

        // Pin the window's anchored corner via pivot so the actual
        // auto-resized edge is pinned, not an estimated width.
        let ox = self.config.overlay.position_offset_x;
        let oy = self.config.overlay.position_offset_y;
        let (pos, pivot) = match self.config.overlay.anchor {
            OverlayAnchor::TopLeft => ([ox, oy], [0.0, 0.0]),
            OverlayAnchor::TopRight => ([dw - ox, oy], [1.0, 0.0]),
            OverlayAnchor::BottomLeft => ([ox, dh - oy], [0.0, 1.0]),
            OverlayAnchor::BottomRight => ([dw - ox, dh - oy], [1.0, 1.0]),
        };

        // NO_INPUTS drops the panel out of ImGui's hit test. It carries no
        // widget, and without a title bar its whole body answered to a
        // click, which had ImGui take ActiveId and focus for the length of
        // the hold. The window could not actually be displaced (the anchor
        // above re-applies every frame) and the game always got the click
        // (hudhook forwards every message); what goes away is ImGui
        // reacting at all. Drop the flag if the panel gains a widget.
        let flags = WindowFlags::NO_TITLE_BAR
            | WindowFlags::ALWAYS_AUTO_RESIZE
            | WindowFlags::NO_SCROLLBAR
            | WindowFlags::NO_INPUTS;

        // Stays under the anchored panel, which keeps its own countdown
        // column readable: the ring and the vignette ride the background
        // draw list, and the glyph window never comes to the front.
        if self.config.overlay.fullscreen_countdown {
            self.render_countdown_overlay(ui, &mut bufs);
        }

        self.render_item_banner(ui, &mut bufs);
        self.render_relay_menu(ui, &mut bufs);
        self.render_relay_wait(ui, &mut bufs);

        {
            profile_span!("imgui_window");
            ui.window("SpeedFog Race")
                .position(pos, Condition::Always)
                .position_pivot(pivot)
                .flags(flags)
                .build(|| {
                    self.render_seed_mismatch_warning(ui);
                    self.render_wrong_save_warning(ui);
                    self.render_server_blocking_warning(ui);
                    self.render_cheat_warning(ui);
                    self.render_disqualified_notice(ui);
                    self.render_waiting_line(ui);
                    self.render_player_status(ui, max_width, &mut bufs);
                    self.render_relay_line(ui, max_width, &mut bufs);
                    self.render_race_ends_warning(ui, max_width, &mut bufs);
                    self.render_exits(ui, max_width);
                    if let (false, LeaderboardView::Shown(mode)) =
                        (self.config.server.training, self.leaderboard_view)
                    {
                        ui.separator();
                        self.render_leaderboard(ui, max_width, mode, &mut bufs);
                    }
                    self.render_item_reminders(ui, max_width, &mut bufs);
                    self.render_status_message(ui);
                    #[cfg(debug_assertions)]
                    {
                        if self.show_debug {
                            ui.separator();
                            self.render_debug(ui);
                        }
                    }
                });
        }

        // Put buffers back (preserves capacity for next frame)
        self.render_bufs = bufs;

        crate::core::profile::frame_mark();
    }

    /// Fullscreen race countdown, drawn over the character screen the players
    /// wait on: a brass ring draining to zero, the digit crossfading on every
    /// tick and a soft vignette closing in, then a `GO!` burst. The status
    /// line keeps its own countdown column, which is what remains when
    /// `overlay.fullscreen_countdown` is off.
    ///
    /// Everything is sized off the display, recomputed here every frame: a
    /// resolution change mid-session (alt-tab, borderless swap) is picked up
    /// by the next frame, and the face is scaled rather than re-rasterized.
    fn render_countdown_overlay(&self, ui: &hudhook::imgui::Ui, bufs: &mut RenderBuffers) {
        let (Some(end), Some(started)) = (
            self.machine.race_state.countdown_end,
            self.machine.race_state.race_started_at,
        ) else {
            return;
        };
        let Some(frame) =
            countdown_frame(end.saturating_duration_since(started), started.elapsed())
        else {
            return;
        };

        // Without the registered faces there is no way to size the glyphs to
        // the display, and a countdown at body size is worse than none.
        let Some(fonts) = self.overlay_fonts.as_ref() else {
            return;
        };

        profile_span!("countdown");

        let c = &self.cached_colors;
        let [dw, dh] = ui.io().display_size;
        let layout = countdown_layout([dw, dh]);
        let [cx, cy] = layout.center;

        // The ring and the vignette go on the background list: unclipped by
        // any window, and behind the anchored panel.
        let draw = ui.get_background_draw_list();

        // Four edge gradients. ImGui has no radial gradient, and at this
        // alpha the corners reading twice is what a vignette does anyway.
        if frame.vignette > 0.0 {
            let edge = [c.ground[0], c.ground[1], c.ground[2], frame.vignette];
            let clear = [c.ground[0], c.ground[1], c.ground[2], 0.0];
            let band_x = dw * 0.42;
            let band_y = dh * 0.42;
            draw.add_rect_filled_multicolor([0.0, 0.0], [dw, band_y], edge, edge, clear, clear);
            draw.add_rect_filled_multicolor([0.0, dh - band_y], [dw, dh], clear, clear, edge, edge);
            draw.add_rect_filled_multicolor([0.0, 0.0], [band_x, dh], edge, clear, clear, edge);
            draw.add_rect_filled_multicolor([dw - band_x, 0.0], [dw, dh], clear, edge, edge, clear);
        }

        let gold = c.gold;
        let ring = [gold[0], gold[1], gold[2], frame.ring_alpha];
        draw.add_circle(
            [cx, cy],
            layout.ring_radius,
            [gold[0], gold[1], gold[2], frame.ring_alpha * 0.15],
        )
        .thickness(layout.ring_thickness)
        .num_segments(layout.ring_segments as u32)
        .build();

        if let Some(arc) = ring_arc(&layout, frame.ring_fill) {
            // Two small Vecs per frame (add_polyline re-collects its points),
            // for the ten seconds a countdown lasts.
            let points: Vec<[f32; 2]> = (0..=arc.segments)
                .map(|i| {
                    let angle = arc.start_angle + arc.step * i as f32;
                    [
                        cx + layout.ring_radius * angle.cos(),
                        cy + layout.ring_radius * angle.sin(),
                    ]
                })
                .collect();
            draw.add_polyline(points, ring)
                .thickness(layout.ring_thickness)
                .build();
        }

        if let Some(wave) = frame.shockwave {
            let tint = match frame.incoming.label {
                GlyphLabel::Go => c.success,
                GlyphLabel::Digit(_) => gold,
            };
            draw.add_circle(
                [cx, cy],
                layout.ring_radius * wave.radius_factor,
                [tint[0], tint[1], tint[2], wave.alpha],
            )
            .thickness((layout.ring_thickness * wave.thickness_factor).max(1.0))
            .num_segments(layout.ring_segments as u32)
            .build();
        }

        // The glyphs need a window: only there can a face be pushed and
        // scaled to a size the atlas was not rasterized at.
        let _pad = ui.push_style_var(StyleVar::WindowPadding([0.0, 0.0]));
        let flags = WindowFlags::NO_DECORATION
            | WindowFlags::NO_INPUTS
            | WindowFlags::NO_BACKGROUND
            | WindowFlags::NO_SAVED_SETTINGS
            | WindowFlags::NO_FOCUS_ON_APPEARING
            | WindowFlags::NO_BRING_TO_FRONT_ON_FOCUS;

        ui.window("##speedfog-countdown")
            .position([0.0, 0.0], Condition::Always)
            .size([dw, dh], Condition::Always)
            .flags(flags)
            .build(|| {
                let _font = ui.push_font(fonts.countdown);
                // Outgoing first, so the incoming glyph lands on top of it.
                for glyph in frame
                    .outgoing
                    .iter()
                    .chain(std::iter::once(&frame.incoming))
                {
                    bufs.countdown_label.clear();
                    let base = match glyph.label {
                        GlyphLabel::Digit(digit) => {
                            write!(bufs.countdown_label, "{}", digit).ok();
                            gold
                        }
                        GlyphLabel::Go => {
                            bufs.countdown_label.push_str("GO!");
                            c.success
                        }
                    };
                    draw_countdown_glyph(
                        ui,
                        &bufs.countdown_label,
                        layout.center,
                        layout.digit_font_px * glyph.scale,
                        [base[0], base[1], base[2], glyph.alpha],
                    );
                }
                ui.set_window_font_scale(1.0);
            });
    }

    /// Race item banner, top-centre under the game's compass: the icon, the
    /// uppercase title, a line and a detail, over a backdrop band the width
    /// of the widest of them. Sizes come from the display every frame; the
    /// faces are scaled from their atlas size. Text goes through a
    /// full-screen click-through window, like the countdown glyphs. The line
    /// and the detail are cut to the layout's `text_max_width` (a relay
    /// banner's name a runner, a boss or a zone), the cuts cached in `bufs`.
    fn render_item_banner(&self, ui: &hudhook::imgui::Ui, bufs: &mut RenderBuffers) {
        let Some(banner) = self.machine.item_banner() else {
            return;
        };
        let Some(fonts) = self.overlay_fonts.as_ref() else {
            return;
        };
        // The holder's menu takes the band while it is open.
        if self.machine.relay_menu_visible(std::time::Instant::now()) {
            return;
        }

        // Every colour carries the banner's fade.
        let alpha = self.machine.item_banner_alpha(std::time::Instant::now());
        if alpha <= 0.0 {
            return;
        }

        profile_span!("item_banner");
        let fade = |[r, g, b, a]: [f32; 4]| [r, g, b, a * alpha];

        let c = &self.cached_colors;
        let [dw, dh] = ui.io().display_size;
        let layout = banner_layout_for([dw, dh], !banner.icon.is_empty());

        let title_color = fade(match banner.tone {
            FeedTone::Malus => c.danger,
            FeedTone::Gain => c.gold,
        });
        let shadow_color = fade([0.0, 0.0, 0.0, 0.9]);
        // A banner with no icon (the relay's) draws none.
        let icon = self
            .race_item_icons
            .as_ref()
            .filter(|_| !banner.icon.is_empty())
            .map(|icons| icons.texture(&banner.icon));

        let _pad = ui.push_style_var(StyleVar::WindowPadding([0.0, 0.0]));
        let flags = WindowFlags::NO_DECORATION
            | WindowFlags::NO_INPUTS
            | WindowFlags::NO_BACKGROUND
            | WindowFlags::NO_SAVED_SETTINGS
            | WindowFlags::NO_FOCUS_ON_APPEARING
            | WindowFlags::NO_BRING_TO_FRONT_ON_FOCUS;

        let cuts = &mut bufs.banner_cuts;
        ui.window("##speedfog-item-banner")
            .position([0.0, 0.0], Condition::Always)
            .size([dw, dh], Condition::Always)
            .flags(flags)
            .build(|| {
                // The widest thing drawn: the band is flat behind it.
                let mut width = 0.0f32;
                if let Some(texture) = icon {
                    let size = layout.icon_size;
                    width = size;
                    let x = layout.center_x - size * 0.5;
                    let d = ui.get_window_draw_list();
                    // Dark halo: the icon again, offset, tinted black.
                    for [ox, oy] in [[-1.0, 0.0], [1.0, 0.0], [0.0, 1.0]] {
                        d.add_image(
                            texture,
                            [x + ox * layout.shadow, layout.icon_y + oy * layout.shadow],
                            [
                                x + size + ox * layout.shadow,
                                layout.icon_y + size + oy * layout.shadow,
                            ],
                        )
                        .col(fade([0.0, 0.0, 0.0, 0.6]))
                        .build();
                    }
                    d.add_image(
                        texture,
                        [x, layout.icon_y],
                        [x + size, layout.icon_y + size],
                    )
                    .col(fade([1.0, 1.0, 1.0, 1.0]))
                    .build();
                }

                {
                    let _font = ui.push_font(fonts.banner_title);
                    ui.set_window_font_scale(layout.title_px / BANNER_TITLE_ATLAS_PX);
                    width = width.max(draw_tracked_centered(
                        ui,
                        &banner.title,
                        layout.center_x,
                        layout.title_y,
                        layout.title_tracking,
                        layout.shadow,
                        title_color,
                        shadow_color,
                    ));
                }
                let _font = ui.push_font(fonts.banner_body);
                ui.set_window_font_scale(layout.line_px / BANNER_BODY_ATLAS_PX);
                cuts.update(
                    CUT_LINE,
                    ui,
                    &banner.line,
                    layout.text_max_width,
                    layout.line_px,
                );
                width = width.max(cuts.width(CUT_LINE));
                draw_shadowed(
                    ui,
                    cuts.text(CUT_LINE),
                    layout.center_x - cuts.width(CUT_LINE) * 0.5,
                    layout.line_y,
                    layout.shadow,
                    fade(c.text),
                    shadow_color,
                );
                let detail = !banner.detail.is_empty();
                if detail {
                    ui.set_window_font_scale(layout.detail_px / BANNER_BODY_ATLAS_PX);
                    cuts.update(
                        CUT_DETAIL,
                        ui,
                        &banner.detail,
                        layout.text_max_width,
                        layout.detail_px,
                    );
                    width = width.max(cuts.width(CUT_DETAIL));
                    draw_shadowed(
                        ui,
                        cuts.text(CUT_DETAIL),
                        layout.center_x - cuts.width(CUT_DETAIL) * 0.5,
                        layout.detail_y,
                        layout.shadow,
                        fade(c.text_disabled),
                        shadow_color,
                    );
                }
                ui.set_window_font_scale(1.0);
                let half = width * 0.5;
                draw_backdrop_band(
                    ui,
                    &backdrop_band(
                        [dw, dh],
                        [
                            layout.center_x - half,
                            layout.icon_y,
                            layout.center_x + half,
                            layout.bottom(detail),
                        ],
                    ),
                    c.ground,
                    alpha,
                );
            });
    }

    /// The holder's baton menu, top-centre: the title in brass, one row per
    /// teammate (name left, counter or reason in mono right; the highlighted
    /// row filled and outlined in gold with the hold bar along its bottom),
    /// then the key hints. A waiting runner's team list draws in the same
    /// block: its title, one row per member with its counter, the holder's
    /// row highlighted with no bar, the hold bar in verdigris along the last
    /// row's bottom while the take is offered, then its note and hint. Every
    /// string was built on receipt (`RelayView`); the cuts to width are
    /// cached in `bufs` and redone only when a text or a size changes.
    fn render_relay_menu(&self, ui: &hudhook::imgui::Ui, bufs: &mut RenderBuffers) {
        let now = std::time::Instant::now();
        if !self.machine.relay_menu_visible(now) {
            return;
        }
        let (Some(view), Some(fonts)) = (self.machine.relay_view(), self.overlay_fonts.as_ref())
        else {
            return;
        };

        profile_span!("relay_menu");

        let c = &self.cached_colors;
        let [dw, dh] = ui.io().display_size;
        // The team list or the holder's menu: the highlighted row carries
        // the menu's hold bar; the list's goes under every row.
        let list = self
            .machine
            .relay_team_list()
            .filter(|_| self.machine.relay_list_open());
        let (title, block_rows, note_text, hint, highlight, list_bar): (
            &str,
            &[MenuRow],
            &str,
            &str,
            Option<&str>,
            bool,
        ) = match list {
            Some(list) => (
                &list.title,
                &list.rows,
                self.machine.relay_list_note(),
                self.machine.relay_list_hint(now),
                list.holder_id.as_deref(),
                self.machine.relay_list_bar(now),
            ),
            None => (
                MENU_TITLE,
                &view.rows,
                &view.menu_note,
                self.machine.relay_menu_hint(),
                self.machine.relay_menu_selected(),
                false,
            ),
        };
        let row_bar = list.is_none();
        // Under the rows, the reason there is nobody to pick takes the place
        // of the one line a team of nobody has.
        let note = !note_text.is_empty();
        let rows = block_rows.len();
        let layout = relay_block_layout([dw, dh], rows + usize::from(note && rows > 0));
        let progress = self.machine.relay_hold_progress(now).clamp(0.0, 1.0);

        let shadow_color = [0.0, 0.0, 0.0, 0.9];
        let _pad = ui.push_style_var(StyleVar::WindowPadding([0.0, 0.0]));
        let flags = WindowFlags::NO_DECORATION
            | WindowFlags::NO_INPUTS
            | WindowFlags::NO_BACKGROUND
            | WindowFlags::NO_SAVED_SETTINGS
            | WindowFlags::NO_FOCUS_ON_APPEARING
            | WindowFlags::NO_BRING_TO_FRONT_ON_FOCUS;

        let cuts = &mut bufs.relay_block_cuts;
        ui.window("##speedfog-relay-menu")
            .position([0.0, 0.0], Condition::Always)
            .size([dw, dh], Condition::Always)
            .flags(flags)
            .build(|| {
                let mono_scale = fonts_mono_scale(ui, fonts, layout.detail_px);
                let row_pad = layout.line_px * 0.5;
                let name_gap = layout.line_px;

                // First pass: cut and measure every text under the face and
                // size that draw it, then the block's box follows.
                {
                    let _font = ui.push_font(fonts.banner_title);
                    ui.set_window_font_scale(layout.title_px / BANNER_TITLE_ATLAS_PX);
                    cuts.update_tracked(
                        CUT_TITLE,
                        ui,
                        title,
                        layout.text_max_width * TITLE_CUT_SHARE,
                        layout.title_px,
                        layout.title_tracking,
                    );
                }
                let mut rows_width = 0.0f32;
                for (i, row) in block_rows.iter().enumerate() {
                    {
                        let _font = ui.push_font(fonts.mono);
                        ui.set_window_font_scale(mono_scale);
                        cuts.update(
                            CUT_ROWS + 2 * i + 1,
                            ui,
                            &row.right,
                            layout.text_max_width * 0.5,
                            layout.detail_px,
                        );
                    }
                    let right_width = cuts.width(CUT_ROWS + 2 * i + 1);
                    let _font = ui.push_font(fonts.banner_body);
                    ui.set_window_font_scale(layout.line_px / BANNER_BODY_ATLAS_PX);
                    cuts.update(
                        CUT_ROWS + 2 * i,
                        ui,
                        &row.name,
                        layout.text_max_width - right_width - name_gap - 2.0 * row_pad,
                        layout.line_px,
                    );
                    rows_width = rows_width
                        .max(cuts.width(CUT_ROWS + 2 * i) + name_gap + right_width + 2.0 * row_pad);
                }
                {
                    let _font = ui.push_font(fonts.banner_body);
                    ui.set_window_font_scale(layout.line_px / BANNER_BODY_ATLAS_PX);
                    cuts.update(
                        CUT_LINE,
                        ui,
                        note_text,
                        layout.text_max_width,
                        layout.line_px,
                    );
                    ui.set_window_font_scale(layout.detail_px / BANNER_BODY_ATLAS_PX);
                    cuts.update(
                        CUT_DETAIL,
                        ui,
                        hint,
                        layout.text_max_width,
                        layout.detail_px,
                    );
                }
                let bounds = relay_block_bounds(
                    &layout,
                    [dw, dh],
                    rows,
                    RelayBlockWidths {
                        title: cuts.width(CUT_TITLE),
                        line: cuts.width(CUT_LINE),
                        detail: cuts.width(CUT_DETAIL),
                        rows: rows_width,
                    },
                );
                // The band also backs the title's letter spacing, which the
                // rows' box leaves out.
                let title_half = cuts.tracked(CUT_TITLE).2 * 0.5;
                draw_backdrop_band(
                    ui,
                    &backdrop_band(
                        [dw, dh],
                        [
                            bounds[0].min(layout.center_x - title_half),
                            bounds[1],
                            bounds[2].max(layout.center_x + title_half),
                            bounds[3],
                        ],
                    ),
                    c.ground,
                    1.0,
                );

                // Second pass: draw.
                {
                    let _font = ui.push_font(fonts.banner_title);
                    ui.set_window_font_scale(layout.title_px / BANNER_TITLE_ATLAS_PX);
                    draw_tracked_cached(
                        ui,
                        cuts,
                        CUT_TITLE,
                        layout.center_x,
                        layout.title_y,
                        layout.shadow,
                        c.gold,
                        shadow_color,
                    );
                }
                let draw = ui.get_window_draw_list();
                let (x0, x1) = (bounds[0], bounds[2]);
                let [tr, tg, tb, _] = c.text;
                // The hold bar along the bottom of a row's box, its track then
                // its fill.
                let hold_bar = |bottom: f32, fill: [f32; 4]| {
                    draw.add_rect(
                        [x0, bottom - layout.bar_height],
                        [x1, bottom],
                        [tr, tg, tb, 0.15],
                    )
                    .filled(true)
                    .build();
                    draw.add_rect(
                        [x0, bottom - layout.bar_height],
                        [x0 + (x1 - x0) * progress, bottom],
                        fill,
                    )
                    .filled(true)
                    .build();
                };
                for (i, row) in block_rows.iter().enumerate() {
                    let top = layout.row_top(i);
                    let bottom = top + layout.row_height;
                    let is_selected = highlight == Some(row.participant_id.as_str());
                    if is_selected {
                        let [r, g, b, _] = c.gold;
                        draw.add_rect([x0, top], [x1, bottom], [r, g, b, 0.18])
                            .filled(true)
                            .build();
                        draw.add_rect([x0, top], [x1, bottom], [r, g, b, 0.6])
                            .build();
                    }
                    if is_selected && row_bar {
                        hold_bar(bottom, c.gold);
                    }
                    let color = if row.available {
                        c.text
                    } else {
                        c.text_disabled
                    };
                    {
                        let _font = ui.push_font(fonts.banner_body);
                        ui.set_window_font_scale(layout.line_px / BANNER_BODY_ATLAS_PX);
                        let y = top + (layout.row_height - ui.text_line_height()) * 0.5;
                        draw_shadowed(
                            ui,
                            cuts.text(CUT_ROWS + 2 * i),
                            x0 + row_pad,
                            y,
                            layout.shadow,
                            color,
                            shadow_color,
                        );
                    }
                    let _font = ui.push_font(fonts.mono);
                    ui.set_window_font_scale(mono_scale);
                    let y = top + (layout.row_height - ui.text_line_height()) * 0.5;
                    draw_shadowed(
                        ui,
                        cuts.text(CUT_ROWS + 2 * i + 1),
                        x1 - row_pad - cuts.width(CUT_ROWS + 2 * i + 1),
                        y,
                        layout.shadow,
                        color,
                        shadow_color,
                    );
                }
                if list_bar && rows > 0 {
                    hold_bar(layout.row_top(rows), c.success);
                }
                let _font = ui.push_font(fonts.banner_body);
                if note {
                    ui.set_window_font_scale(layout.line_px / BANNER_BODY_ATLAS_PX);
                    let y = layout.row_top(rows);
                    draw_shadowed(
                        ui,
                        cuts.text(CUT_LINE),
                        layout.center_x - cuts.width(CUT_LINE) * 0.5,
                        y,
                        layout.shadow,
                        c.text_disabled,
                        shadow_color,
                    );
                }
                ui.set_window_font_scale(layout.detail_px / BANNER_BODY_ATLAS_PX);
                draw_shadowed(
                    ui,
                    cuts.text(CUT_DETAIL),
                    layout.center_x - cuts.width(CUT_DETAIL) * 0.5,
                    layout.detail_y,
                    layout.shadow,
                    c.text_disabled,
                    shadow_color,
                );
                ui.set_window_font_scale(1.0);
            });
    }

    /// The waiting runner's banner, top-centre for as long as it waits (the
    /// giver's "BATON PASSED" first): the title in its tone (fog, brass,
    /// ember or verdigris), a line (pulsing on "BATON PASSED" and while the
    /// runner returns to the Roundtable Hold) and a detail. The hold prompt's
    /// bar is the team list's, which the press opens over this banner. Same
    /// caching as the menu.
    fn render_relay_wait(&self, ui: &hudhook::imgui::Ui, bufs: &mut RenderBuffers) {
        let now = std::time::Instant::now();
        if !self.machine.relay_wait_visible(now) {
            return;
        }
        let (Some(wait), Some(fonts)) = (
            self.machine.relay_wait_banner(),
            self.overlay_fonts.as_ref(),
        ) else {
            return;
        };

        profile_span!("relay_wait");

        let c = &self.cached_colors;
        let [dw, dh] = ui.io().display_size;
        let layout = relay_block_layout([dw, dh], 0);
        let line = self.machine.relay_wait_line();
        let detail = self.machine.relay_wait_detail();
        let title_color = match wait.tone {
            BlockTone::Fog => c.purple,
            BlockTone::Brass => c.gold,
            BlockTone::Ember => c.danger,
            BlockTone::Verdigris => c.success,
        };
        // The line pulses on the giver's "BATON PASSED" banner and on the
        // return to the Roundtable Hold (1.0 otherwise).
        let line_alpha = self.machine.relay_wait_line_alpha(now);
        let [r, g, b, a] = c.text;
        let line_color = [r, g, b, a * line_alpha];

        let shadow_color = [0.0, 0.0, 0.0, 0.9];
        let line_shadow = [0.0, 0.0, 0.0, 0.9 * line_alpha];
        let _pad = ui.push_style_var(StyleVar::WindowPadding([0.0, 0.0]));
        let flags = WindowFlags::NO_DECORATION
            | WindowFlags::NO_INPUTS
            | WindowFlags::NO_BACKGROUND
            | WindowFlags::NO_SAVED_SETTINGS
            | WindowFlags::NO_FOCUS_ON_APPEARING
            | WindowFlags::NO_BRING_TO_FRONT_ON_FOCUS;

        let cuts = &mut bufs.relay_block_cuts;
        ui.window("##speedfog-relay-wait")
            .position([0.0, 0.0], Condition::Always)
            .size([dw, dh], Condition::Always)
            .flags(flags)
            .build(|| {
                {
                    let _font = ui.push_font(fonts.banner_title);
                    ui.set_window_font_scale(layout.title_px / BANNER_TITLE_ATLAS_PX);
                    cuts.update_tracked(
                        CUT_TITLE,
                        ui,
                        &wait.title,
                        layout.text_max_width * TITLE_CUT_SHARE,
                        layout.title_px,
                        layout.title_tracking,
                    );
                    draw_tracked_cached(
                        ui,
                        cuts,
                        CUT_TITLE,
                        layout.center_x,
                        layout.title_y,
                        layout.shadow,
                        title_color,
                        shadow_color,
                    );
                }
                let _font = ui.push_font(fonts.banner_body);
                ui.set_window_font_scale(layout.line_px / BANNER_BODY_ATLAS_PX);
                cuts.update(CUT_LINE, ui, line, layout.text_max_width, layout.line_px);
                draw_shadowed(
                    ui,
                    cuts.text(CUT_LINE),
                    layout.center_x - cuts.width(CUT_LINE) * 0.5,
                    layout.line_y,
                    layout.shadow,
                    line_color,
                    line_shadow,
                );
                ui.set_window_font_scale(layout.detail_px / BANNER_BODY_ATLAS_PX);
                // The widest thing drawn: the band is flat behind it.
                let mut width = cuts.tracked(CUT_TITLE).2.max(cuts.width(CUT_LINE));
                let has_detail = !detail.is_empty();
                if has_detail {
                    cuts.update(
                        CUT_DETAIL,
                        ui,
                        detail,
                        layout.text_max_width,
                        layout.detail_px,
                    );
                    width = width.max(cuts.width(CUT_DETAIL));
                    draw_shadowed(
                        ui,
                        cuts.text(CUT_DETAIL),
                        layout.center_x - cuts.width(CUT_DETAIL) * 0.5,
                        layout.detail_y,
                        layout.shadow,
                        c.text_disabled,
                        shadow_color,
                    );
                }
                ui.set_window_font_scale(1.0);
                let half = width * 0.5;
                draw_backdrop_band(
                    ui,
                    &backdrop_band(
                        [dw, dh],
                        [
                            layout.center_x - half,
                            layout.title_y,
                            layout.center_x + half,
                            layout.wait_bottom(has_detail),
                        ],
                    ),
                    c.ground,
                    1.0,
                );
            });
    }

    /// The panel's relay line: its label in fog, the runner's own counter,
    /// and the key hint right aligned, all on the mono face. Nothing while
    /// the view is empty (setup, a runner out, a team over).
    fn render_relay_line(&self, ui: &hudhook::imgui::Ui, max_width: f32, bufs: &mut RenderBuffers) {
        let Some(view) = self
            .machine
            .relay_view()
            .filter(|view| !view.own_count.is_empty())
        else {
            return;
        };

        profile_span!("relay_line");

        let c = &self.cached_colors;
        let hint = self.machine.relay_baton_hint(std::time::Instant::now());
        let _mono = self.overlay_fonts.as_ref().map(|f| ui.push_font(f.mono));
        let gap = ui.calc_text_size(" ")[0];
        let cuts = &mut bufs.relay_line_cuts;
        let px = ui.text_line_height();
        cuts.update(LINE_LABEL, ui, PANEL_LABEL, max_width, px);
        cuts.update(LINE_HINT, ui, hint, max_width * 0.4, px);
        // The counter gets what the label and the hint leave.
        let count_max = max_width - cuts.width(LINE_LABEL) - cuts.width(LINE_HINT) - 3.0 * gap;
        cuts.update(LINE_COUNT, ui, &view.own_count, count_max.max(0.0), px);

        ui.text_colored(c.purple, cuts.text(LINE_LABEL));
        ui.same_line_with_spacing(0.0, gap);
        ui.text(cuts.text(LINE_COUNT));
        if !hint.is_empty() {
            ui.same_line_with_pos(max_width - cuts.width(LINE_HINT));
            ui.text_colored(c.text_disabled, cuts.text(LINE_HINT));
        }
    }

    /// Race item rows of the panel: the item held (icon and gold name, no
    /// countdown), then the timed rows: icon, text (danger for an effect
    /// received, gold for the sender's own) and the seconds left, right
    /// aligned (`pending` for an ink waiting for its zone). Texts were built
    /// on receipt; only the seconds are written here, into a reused buffer.
    fn render_item_reminders(
        &self,
        ui: &hudhook::imgui::Ui,
        max_width: f32,
        bufs: &mut RenderBuffers,
    ) {
        let now = std::time::Instant::now();
        let held = self.machine.item_held();
        let mut reminders = self.machine.item_reminders(now).peekable();
        if held.is_none() && reminders.peek().is_none() {
            return;
        }

        profile_span!("item_reminders");

        let _small = self
            .overlay_fonts
            .as_ref()
            .map(|f| ui.push_font(f.body_small));
        let c = &self.cached_colors;
        let icon_size = ui.text_line_height();
        ui.separator();
        if let Some(held) = held {
            let mut used = 0.0;
            if let Some(icons) = self.race_item_icons.as_ref() {
                Image::new(icons.texture(&held.icon), [icon_size, icon_size]).build(ui);
                ui.same_line_with_spacing(0.0, 4.0);
                used = icon_size + 4.0;
            }
            let text = truncate_to_width(ui, &held.text, max_width - used);
            ui.text_colored(c.gold, &text);
        }
        for (reminder, left) in reminders {
            let mut used = 0.0;
            if let Some(icons) = self.race_item_icons.as_ref() {
                Image::new(icons.texture(&reminder.icon), [icon_size, icon_size]).build(ui);
                ui.same_line_with_spacing(0.0, 4.0);
                used = icon_size + 4.0;
            }
            let color = match reminder.tone {
                FeedTone::Malus => c.danger,
                FeedTone::Gain => c.gold,
            };
            bufs.reminder_secs.clear();
            match left {
                Some(left) => write_seconds_left(&mut bufs.reminder_secs, left),
                // An ink waiting for its zone has no time left yet: the row
                // says so, unlike the held item's.
                None => bufs.reminder_secs.push_str(INK_PENDING_LABEL),
            }
            let secs_width = ui.calc_text_size(&bufs.reminder_secs)[0];
            let text = truncate_to_width(ui, &reminder.text, max_width - used - secs_width - 8.0);
            ui.text_colored(color, &text);
            ui.same_line_with_pos(max_width - secs_width);
            ui.text_colored(c.text, &bufs.reminder_secs);
        }
    }

    /// Write the IGT display string into a buffer.
    fn write_igt(&self, buf: &mut String) {
        if self.am_i_finished() {
            if let Some(me) = self.my_participant().filter(|p| p.igt_ms > 0) {
                write_time_u32(buf, me.igt_ms as u32);
            } else {
                buf.push_str("--:--:--");
            }
        } else if self.machine.am_i_abandoned() {
            // Abandoned: the server froze this participant's IGT when the
            // abandon landed; the live memory value keeps ticking and no
            // longer counts for the race.
            if let Some(me) = self.my_participant().filter(|p| p.igt_ms > 0) {
                write_time_u32(buf, me.igt_ms as u32);
            } else {
                buf.push_str("--:--:--");
            }
        } else if self.machine.relay_panel_is_team() {
            // A runner waiting for the baton: its own game's time is not the
            // team's, which the server's row carries.
            if let Some(me) = self.my_participant().filter(|p| p.igt_ms > 0) {
                write_time_u32(buf, me.igt_ms as u32);
            } else {
                buf.push_str("--:--:--");
            }
        } else if let Some(frozen) = self.machine.frozen_igt_ms {
            write_time_u32(buf, frozen);
        } else if !self.is_race_running() {
            buf.push_str("--:--:--");
        } else if let Some(igt_ms) = self.read_igt() {
            write_time_u32(buf, igt_ms);
        } else {
            buf.push_str("--:--:--");
        }
    }

    /// Danger banner shown when the config's seed_id doesn't match the server's
    /// seed_id. This means the player has an outdated seed pack after a re-roll.
    fn render_seed_mismatch_warning(&self, ui: &hudhook::imgui::Ui) {
        let _small = self
            .overlay_fonts
            .as_ref()
            .map(|f| ui.push_font(f.body_small));
        if self.machine.seed_mismatch {
            let danger = self.cached_colors.danger;
            ui.text_colored(danger, "SEED OUTDATED");
            ui.text_colored(danger, "Re-download your seed pack");
        }
    }

    /// Danger banner shown while the machine detected a wrong save file
    /// (impossible IGT forward jump, or a relay token that is not the
    /// runner's). Cleared automatically when the race save is reloaded.
    fn render_wrong_save_warning(&self, ui: &hudhook::imgui::Ui) {
        let _small = self
            .overlay_fonts
            .as_ref()
            .map(|f| ui.push_font(f.body_small));
        if self.machine.wrong_save || self.machine.relay_wrong_token {
            let danger = self.cached_colors.danger;
            ui.text_colored(danger, "WRONG SAVE LOADED");
            ui.text_colored(danger, "Reload your race save");
        }
    }

    /// Danger banner for a fresh coded blocking condition from the server
    /// (wrong save detected server-side, fresh save required). Drops by
    /// itself ~3s after the server stops re-sending it.
    fn render_server_blocking_warning(&self, ui: &hudhook::imgui::Ui) {
        let _small = self
            .overlay_fonts
            .as_ref()
            .map(|f| ui.push_font(f.body_small));
        if let Some(message) = self.get_blocking_condition_message() {
            let danger = self.cached_colors.danger;
            ui.text_colored(danger, message);
        }
    }

    /// Danger notice once the race staff disqualified the local player. The
    /// reason stays on the race page: WebSocket data is public.
    fn render_disqualified_notice(&self, ui: &hudhook::imgui::Ui) {
        let _small = self
            .overlay_fonts
            .as_ref()
            .map(|f| ui.push_font(f.body_small));
        if self.machine.am_i_disqualified() {
            let danger = self.cached_colors.danger;
            ui.text_colored(danger, "DISQUALIFIED");
            ui.text_colored(danger, "See the race page");
        }
    }

    /// Danger banner while a watched game debug flag is on during the race.
    /// Deliberately generic: it never names what was detected.
    fn render_cheat_warning(&self, ui: &hudhook::imgui::Ui) {
        let _small = self
            .overlay_fonts
            .as_ref()
            .map(|f| ui.push_font(f.body_small));
        if self.cheat_warning_active() {
            let danger = self.cached_colors.danger;
            ui.text_colored(danger, "CHEAT TOOL DETECTED");
            ui.text_colored(danger, "Reported to the admins");
        }
    }

    /// Calm amber waiting line (race not started, countdown desync,
    /// inactive solo session).
    fn render_waiting_line(&self, ui: &hudhook::imgui::Ui) {
        let _small = self
            .overlay_fonts
            .as_ref()
            .map(|f| ui.push_font(f.body_small));
        if let Some(message) = self.get_waiting_line_message() {
            ui.text_colored(self.cached_colors.gold, message);
        }
    }

    /// Amber countdown shown right-aligned when a running race has less than
    /// 30 minutes remaining: the local runner's in-game time left before the
    /// race's IGT cutoff when it has one, otherwise the wall-clock time left
    /// before race_ends_at.
    fn render_race_ends_warning(
        &self,
        ui: &hudhook::imgui::Ui,
        max_width: f32,
        bufs: &mut RenderBuffers,
    ) {
        let Some(race_info) = self.race_info() else {
            return;
        };
        if race_info.status != RaceStatus::Running {
            return;
        }
        let remaining_seconds = if race_info.igt_cutoff_ms.is_some() {
            match self
                .read_igt()
                .and_then(|igt| self.machine.igt_cutoff_seconds_left(igt))
            {
                Some(secs) => secs,
                None => return,
            }
        } else if let Some(ends_at_dt) = race_info.race_ends_at_dt {
            ends_at_dt
                .signed_duration_since(chrono::Utc::now())
                .num_seconds()
        } else {
            return;
        };
        if remaining_seconds > 0 && remaining_seconds < 1800 {
            // The text only changes once per second; reformat then.
            if bufs.banner_secs != Some(remaining_seconds) {
                bufs.banner_secs = Some(remaining_seconds);
                bufs.banner_text.clear();
                let mins = remaining_seconds / 60;
                let secs = remaining_seconds % 60;
                write!(bufs.banner_text, "{}:{:02} left", mins, secs).ok();
            }
            // Countdown is data: mono, like the other right columns
            let _mono = self.overlay_fonts.as_ref().map(|f| ui.push_font(f.mono));
            let text_width = ui.calc_text_size(&bufs.banner_text)[0];
            let y = ui.cursor_pos()[1];
            ui.set_cursor_pos([max_width - text_width, y]);
            ui.text_colored(self.cached_colors.gold, &bufs.banner_text);
        }
    }

    /// 3-line player status:
    /// Line 1: `● RaceName               HH:MM:SS` (name dimmed, right side highlighted)
    ///         Right side shows: WAITING (setup, gold), countdown/GO! (start, gold/emerald),
    ///         IGT (running, purple), frozen IGT in danger-dark if abandoned, or finished IGT (emerald).
    /// Line 2: `  ZoneName                    X/Y` (X/Y gold while playing, emerald on finish)
    /// Line 3: `  tier X, normally Y   DEATHLESS [☠]N` (tier gold; DEATHLESS tag (gold) appears
    ///         during running deathless race and flips to red DEAD once local player died)
    fn render_player_status(
        &self,
        ui: &hudhook::imgui::Ui,
        max_width: f32,
        bufs: &mut RenderBuffers,
    ) {
        let buf_right = &mut bufs.buf_right;
        let buf_left = &mut bufs.buf_left;
        buf_right.clear();
        buf_left.clear();

        let c = &self.cached_colors;
        let fonts = self.overlay_fonts.as_ref();
        let purple = c.purple;
        let gold = c.gold;
        let success = c.success;

        // --- Line 1: connection dot + race name (left), local IGT highlighted (right) ---
        let dot_color = if self.machine.permanent_error.is_some() {
            c.danger
        } else {
            match self.ws_status() {
                ConnectionStatus::Connected => success,
                ConnectionStatus::Connecting | ConnectionStatus::Reconnecting => gold,
                _ => c.danger,
            }
        };

        // Right side of line 1: state banner during setup/countdown/go, IGT otherwise.
        let race_status = self.race_info().map(|r| r.status);
        let i_abandoned = self.machine.am_i_abandoned();

        let right_color = match race_status {
            Some(RaceStatus::Setup) => {
                buf_right.push_str("WAITING");
                gold
            }
            Some(RaceStatus::Running) => {
                if i_abandoned {
                    // Frozen server IGT (write_igt picks the source), in the
                    // same red used once the race is finished.
                    self.write_igt(buf_right);
                    c.danger_dark
                } else {
                    // The fullscreen countdown's own tick rule, so the two
                    // can never show different digits on the same frame.
                    let countdown_secs = self
                        .machine
                        .race_state
                        .race_started_at
                        .zip(self.machine.race_state.countdown_end)
                        .and_then(|(started, end)| {
                            countdown_frame(
                                end.saturating_duration_since(started),
                                started.elapsed(),
                            )
                        })
                        .and_then(|frame| match frame.incoming.label {
                            GlyphLabel::Digit(digit) => Some(digit),
                            GlyphLabel::Go => None,
                        });
                    if let Some(secs) = countdown_secs {
                        write!(buf_right, "{}", secs).ok();
                        gold
                    } else if let Some(go_start) = self
                        .machine
                        .race_state
                        .countdown_end
                        .or(self.machine.race_state.race_started_at)
                    {
                        if go_start.elapsed() < Duration::from_secs(3) {
                            buf_right.push_str("GO!");
                            success
                        } else {
                            self.write_igt(buf_right);
                            purple
                        }
                    } else {
                        self.write_igt(buf_right);
                        purple
                    }
                }
            }
            Some(RaceStatus::Finished) => {
                self.write_igt(buf_right);
                if i_abandoned {
                    c.danger_dark
                } else {
                    success
                }
            }
            _ => {
                self.write_igt(buf_right);
                purple
            }
        };
        // The right column is data (mono); measure it under the font that
        // draws it so the right-alignment holds.
        let igt_width = {
            let _mono = fonts.map(|f| ui.push_font(f.mono));
            ui.calc_text_size(&buf_right)[0]
        };

        // ImGui top-aligns mixed-size text on a line: on the two title
        // lines the smaller mono column drops by the ascent difference so
        // it sits on the display face's baseline.
        let mono_drop = fonts
            .map(|f| {
                let atlas = ui.fonts();
                let da = atlas.get_font(f.display).map(|x| x.ascent).unwrap_or(0.0);
                let ma = atlas.get_font(f.mono).map(|x| x.ascent).unwrap_or(0.0);
                (da - ma).max(0.0)
            })
            .unwrap_or(0.0);

        let gap = ui.calc_text_size(" ")[0];
        {
            // Dot and race name share the display box so they share a
            // baseline (the dot glyph comes from the symbols face merged
            // into display at the same size)
            let _display = fonts.map(|f| ui.push_font(f.display));
            let dot_str = "\u{25CF} "; // "● "
            let dot_width = ui.calc_text_size(dot_str)[0];
            let name_max = max_width - igt_width - gap - dot_width;

            ui.text_colored(dot_color, dot_str);
            ui.same_line_with_spacing(0.0, 0.0);

            if let Some(race) = self.race_info() {
                buf_left.push_str(&race.name);
            } else {
                buf_left.push_str("Connecting...");
            }
            let truncated = truncate_to_width(ui, &buf_left, name_max);
            ui.text_colored(self.cached_colors.text_disabled, &truncated);
        }

        ui.same_line_with_pos(max_width - igt_width);
        {
            let _mono = fonts.map(|f| ui.push_font(f.mono));
            let p = ui.cursor_pos();
            ui.set_cursor_pos([p[0], p[1] + mono_drop]);
            ui.text_colored(right_color, &buf_right);
        }

        // --- Line 2: zone name (left), progress X/Y (right; X status-colored, /Y default) ---
        buf_right.clear();
        buf_left.clear();

        let me = self.my_participant();
        let total_layers = self.seed_info().map(|s| s.total_layers).unwrap_or(0);
        let zone = self.current_zone_info();
        let frozen_layer = self.machine.pre_reveal_layer;

        // Show layer progress only while actively playing or finished; otherwise
        // show the participant status so pre-launch states (registered/ready)
        // stay visible once the race leaves setup.
        let my_status = me
            .map(|p| p.status)
            .unwrap_or(ParticipantStatus::Registered);

        let right_color = if my_status == ParticipantStatus::Playing
            || my_status == ParticipantStatus::Finished
        {
            let layer = frozen_layer
                .or_else(|| me.map(|p| p.current_layer))
                .unwrap_or(0);
            let display_layer = (layer + 1).min(total_layers);
            write!(buf_right, "{}/{}", display_layer, total_layers).ok();
            if my_status == ParticipantStatus::Finished {
                success
            } else {
                gold
            }
        } else {
            buf_right.push_str(my_status.as_str());
            if my_status == ParticipantStatus::Ready {
                gold
            } else {
                c.text_disabled
            }
        };
        let right_width = {
            let _mono = fonts.map(|f| ui.push_font(f.mono));
            ui.calc_text_size(&buf_right)[0]
        };

        if self.machine.relay_panel_is_team() {
            // A waiting runner is not in the world its team plays: the zone
            // is the one the server names.
            buf_left.push_str(self.machine.relay_zone_name().unwrap_or(""));
        } else if let Some(z) = zone {
            buf_left.push_str(&z.display_name);
        }
        let zone_max = max_width - right_width - gap;
        {
            // The zone is the overlay's operative title: display face,
            // flush left with the tier line and the exits below (the race
            // name above stays the dimmed context line)
            let _display = fonts.map(|f| ui.push_font(f.display));
            let zone_truncated = truncate_to_width(ui, &buf_left, zone_max);
            ui.text(&zone_truncated);
        }

        ui.same_line_with_pos(max_width - right_width);
        {
            let _mono = fonts.map(|f| ui.push_font(f.mono));
            let p = ui.cursor_pos();
            ui.set_cursor_pos([p[0], p[1] + mono_drop]);
            ui.text_colored(right_color, &buf_right);
        }

        // --- Line 3: tier info (left), deathless tag + death icon + count (right) ---
        buf_right.clear();
        buf_left.clear();

        let deaths = self
            .machine
            .relay_panel_deaths()
            .unwrap_or_else(|| self.read_deaths().unwrap_or(0));
        write!(buf_right, "{}", deaths).ok();
        // The icon reads like a glyph of the mono count next to it:
        // digit-ish height, feet on the text baseline.
        let (icon_size, icon_dy) = {
            let _mono = fonts.map(|f| ui.push_font(f.mono));
            let size = (ui.text_line_height() * 0.8).round();
            let ascent = fonts
                .and_then(|f| ui.fonts().get_font(f.mono).map(|x| x.ascent))
                .unwrap_or_else(|| ui.text_line_height());
            // The skull path's jaw ends at 22 of its 24-unit box, so the
            // VISUAL bottom sits 2/24 above the image edge; drop that much
            // further so the jaw, not the empty margin, meets the baseline.
            (size, (ascent - size * 22.0 / 24.0).max(0.0))
        };
        let icon_gap = 2.0;

        // Deathless tag, left of the death counter: "DEATHLESS" while the
        // rule is in force, flipped to a red "DEAD" once the local player
        // has died (local banner latch, or server-confirmed elimination
        // after a mod restart).
        let deathless_tag: Option<(&str, [f32; 4])> = match self.race_info() {
            Some(r) if r.status == RaceStatus::Running && r.deathless => {
                let dead = self.machine.deathless_banner_shown
                    || self.my_participant().is_some_and(|p| {
                        p.status == ParticipantStatus::Abandoned && p.death_count > 0
                    });
                if dead {
                    Some(("DEAD", c.danger))
                } else {
                    Some(("DEATHLESS", gold))
                }
            }
            _ => None,
        };
        let (tag_width, count_width) = {
            let _mono = fonts.map(|f| ui.push_font(f.mono));
            (
                deathless_tag
                    .map(|(t, _)| ui.calc_text_size(t)[0] + gap)
                    .unwrap_or(0.0),
                ui.calc_text_size(&buf_right)[0],
            )
        };

        let right_total = tag_width
            + if self.death_icon.is_some() {
                icon_size + icon_gap + count_width
            } else {
                count_width
            };

        let current_layer = frozen_layer
            .or_else(|| me.map(|p| p.current_layer))
            .unwrap_or(0);
        if let Some(z) = zone {
            if let Some(t) = z.tier {
                if let Some(ot) = z.original_tier.filter(|&ot| ot != t) {
                    write!(buf_left, "tier {}, normally {}", t, ot).ok();
                } else {
                    write!(buf_left, "tier {}", t).ok();
                }
                // Show current layer when backtracking (zone layer < max layer reached)
                if let Some(zl) = z.layer {
                    if zl < current_layer {
                        write!(buf_left, ", depth {}/{}", zl + 1, total_layers).ok();
                    }
                }
            }
        } else if frozen_layer.is_none() {
            // Only fall back to current_layer_tier when NOT waiting for reveal,
            // otherwise this would show the new zone's tier before its name.
            if let Some(tier) = me.and_then(|p| p.current_layer_tier) {
                write!(buf_left, "tier {}", tier).ok();
            }
        }
        let has_tier = zone.is_some_and(|z| z.tier.is_some())
            || me.is_some_and(|p| p.current_layer_tier.is_some());
        let tier_color = if has_tier { gold } else { c.text };

        let tier_max = max_width - right_total - gap;
        {
            // Tier and depth are data: mono like the right columns
            let _mono = fonts.map(|f| ui.push_font(f.mono));
            let tier_truncated = truncate_to_width(ui, &buf_left, tier_max);
            ui.text_colored(tier_color, &tier_truncated);
        }

        ui.same_line_with_pos(max_width - right_total);
        let _mono = fonts.map(|f| ui.push_font(f.mono));
        if let Some((text, color)) = deathless_tag {
            ui.text_colored(color, text);
            ui.same_line_with_spacing(0.0, gap);
        }
        if let Some(ref icon) = self.death_icon {
            // Nudge the icon down onto the baseline, then bring the count
            // back to the line top (same_line inherits the nudged y).
            let p = ui.cursor_pos();
            ui.set_cursor_pos([p[0], p[1] + icon_dy]);
            Image::new(icon.texture_id(), [icon_size, icon_size]).build(ui);
            ui.same_line_with_spacing(0.0, icon_gap);
            let q = ui.cursor_pos();
            ui.set_cursor_pos([q[0], p[1]]);
        }
        ui.text_colored(self.cached_colors.text, &buf_right);
    }

    /// Render exit list from zone_update:
    /// ```text
    /// → Ruin-Strewn Precipice          (discovered, highlighted)
    ///   Stranded Graveyard first door   (description, dimmed)
    /// → ???                             (undiscovered)
    ///   Soldier of Godrick front        (description, dimmed)
    /// ```
    fn render_exits(&mut self, ui: &hudhook::imgui::Ui, max_width: f32) {
        // Exits run at the row scale, like the leaderboard names; the push
        // covers the cache build so the pre-truncated lines are measured
        // under the font that draws them.
        let _small = self
            .overlay_fonts
            .as_ref()
            .map(|f| ui.push_font(f.body_small));
        let zone = match self.machine.race_state.current_zone.as_ref() {
            Some(z) if !z.exits.is_empty() => z,
            _ => return,
        };

        // Rebuild the pre-rendered lines only when the zone (or width) changed;
        // rendering below is then allocation-free.
        let ink = self.machine.ink_active(std::time::Instant::now());
        if self.exits_cache.version != self.machine.zone_version
            || self.exits_cache.max_width != max_width
            || self.exits_cache.ink != ink
        {
            let indent = "  ";
            let rows: Vec<ExitRow> = zone
                .exits
                .iter()
                .map(|exit| ExitRow {
                    // Ink hides every destination and its location line.
                    dest: if exit.discovered && !ink {
                        truncate_to_width(ui, &format!("\u{2192} {}", exit.to_name), max_width)
                            .into_owned()
                    } else {
                        "\u{2192} ???".to_string()
                    },
                    discovered: exit.discovered && !ink,
                    lines: if ink {
                        Vec::new()
                    } else {
                        wrap_text(ui, indent, &exit.text, max_width)
                    },
                })
                .collect();
            self.exits_cache = ExitsRenderCache {
                version: self.machine.zone_version,
                max_width,
                ink,
                rows,
            };
        }

        let c = &self.cached_colors;
        for row in &self.exits_cache.rows {
            if row.discovered {
                ui.text_colored(c.success, &row.dest);
            } else {
                ui.text_colored(c.text, &row.dest);
            }
            for line in &row.lines {
                ui.text_disabled(line);
            }
        }
    }

    /// Render a single leaderboard row with optional gap column.
    /// `{rank}. {name}   [+/-gap]   {progress_or_time}`
    ///
    /// Accepts pre-computed `right_text` and `gap_text` (built by the caller into
    /// reusable buffers), plus a `left_buf` for internal name formatting. A
    /// relay team's row draws the names of `team` instead of the row's own.
    fn render_participant_row(
        &self,
        ui: &hudhook::imgui::Ui,
        p: &crate::core::protocol::ParticipantInfo,
        rank: usize,
        max_width: f32,
        spacing: f32,
        is_self: bool,
        gap_col_width: f32,
        right_col_width: f32,
        right_text: &str,
        gap_text: Option<&str>,
        computed_gap_ms: Option<i32>,
        left_buf: &mut String,
        name_color: Option<&crate::dll::tracker::ResolvedNameColor>,
        team: Option<TeamRow>,
    ) {
        let name = p
            .twitch_display_name
            .as_deref()
            .unwrap_or(&p.twitch_username);

        let c = &self.cached_colors;
        let base_color = match p.status {
            ParticipantStatus::Finished => c.success,
            ParticipantStatus::Playing => c.text,
            ParticipantStatus::Ready => c.gold,
            _ => c.text_disabled,
        };
        // Local player keeps the charter purple unless abandoned; abandoned
        // stays greyed so the row reads as inactive even when it's mine.
        let color = if is_self && !p.status.is_out() {
            c.purple
        } else {
            base_color
        };

        // Local player gets a translucent purple fill across the row. Drawn
        // before the text so subsequent ui.text_colored calls render on top.
        if is_self && !p.status.is_out() {
            let dl = ui.get_window_draw_list();
            let [sx, sy] = ui.cursor_screen_pos();
            let row_h = ui.text_line_height_with_spacing();
            // Extend the fill 4px to the left so it hugs the window's content
            // padding instead of starting flush with the rank number.
            const PAD: f32 = 4.0;
            dl.add_rect([sx - PAD, sy], [sx + max_width, sy + row_h], c.purple_bg)
                .filled(true)
                .build();
        }

        // Layout: [name]  [gap right-aligned in gap_col]  [right right-aligned]
        let right_x = max_width - right_col_width;
        let gap_x = if gap_col_width > 0.0 {
            right_x - spacing - gap_col_width
        } else {
            right_x
        };

        // Left: mono rank prefix (the column alignment the timing board is
        // for), body-face name (names are identity, not data).
        left_buf.clear();
        write!(left_buf, "{:2}. ", rank).ok();
        let left_max = gap_x - spacing;
        let prefix_width = ui.calc_text_size(&left_buf)[0];
        ui.text_colored(color, &*left_buf);
        ui.same_line_with_spacing(0.0, 0.0);
        {
            let _body = self
                .overlay_fonts
                .as_ref()
                .map(|f| ui.push_font(f.body_small));
            let name_max = (left_max - prefix_width).max(0.0);
            let name_x = ui.cursor_pos()[0];
            let truncated = match team {
                Some(team) => Cow::Borrowed(team.name),
                None => truncate_to_width(ui, name, name_max),
            };
            let name_part: &str = truncated.as_ref();
            match name_color {
                Some(crate::dll::tracker::ResolvedNameColor::Solid(c)) => {
                    ui.text_colored(*c, name_part);
                }
                Some(crate::dll::tracker::ResolvedNameColor::Gradient(c0, c1)) => {
                    let char_count = name_part.chars().count();
                    if char_count <= 1 {
                        ui.text_colored(*c0, name_part);
                    } else {
                        profile_span!("render_name_gradient");
                        let n = char_count as f32;
                        let mut buf = [0u8; 4];
                        for (i, ch) in name_part.chars().enumerate() {
                            if i > 0 {
                                ui.same_line_with_spacing(0.0, 0.0);
                            }
                            let t = i as f32 / (n - 1.0);
                            let lerped = [
                                c0[0] + (c1[0] - c0[0]) * t,
                                c0[1] + (c1[1] - c0[1]) * t,
                                c0[2] + (c1[2] - c0[2]) * t,
                                c0[3] + (c1[3] - c0[3]) * t,
                            ];
                            let s = ch.encode_utf8(&mut buf);
                            ui.text_colored(lerped, s);
                        }
                    }
                }
                None => {
                    ui.text_colored(color, name_part);
                }
            }
            if let Some(team) = team.filter(|team| !team.holder.is_empty()) {
                ui.same_line_with_pos(name_x + team.holder_offset);
                ui.text_colored(c.text_disabled, team.holder);
            }
        }

        // Gap (right-aligned within gap column, color-coded)
        if let Some(gt) = gap_text {
            let gap_color = match computed_gap_ms {
                Some(ms) if ms < 0 => c.success,
                Some(ms) if ms > 0 => c.danger,
                _ => color,
            };
            let gt_width = ui.calc_text_size(gt)[0];
            ui.same_line_with_pos(gap_x + gap_col_width - gt_width);
            ui.text_colored(gap_color, gt);
        }

        // Right (right-aligned)
        let rt_width = ui.calc_text_size(right_text)[0];
        ui.same_line_with_pos(max_width - rt_width);
        ui.text_colored(color, right_text);
    }

    /// Leaderboard with color-coded status, gap timing, and right-aligned values.
    /// Gaps are computed client-side using leader_splits. The local player uses
    /// real-time game memory IGT; other players use the server's latest snapshot.
    /// Always shows the local player: past the rows the top block holds, a `…`
    /// separator leads to their own rows (see `compute_leaderboard_layout`),
    /// and the centered `mode` measures every gap between them and the row's
    /// runner (see `gap_from_player`).
    fn render_leaderboard(
        &mut self,
        ui: &hudhook::imgui::Ui,
        max_width: f32,
        mode: LeaderboardMode,
        bufs: &mut RenderBuffers,
    ) {
        profile_span!("render_leaderboard");
        // Timing board: the whole block rides the mono face, names included,
        // so the cached column measurements always match the draw font.
        let _mono = self.overlay_fonts.as_ref().map(|f| ui.push_font(f.mono));
        if self.participants().is_empty() {
            ui.text_disabled("No participants");
            return;
        }

        let buf_left = &mut bufs.buf_left;
        let buf_footer = &mut bufs.buf_footer;
        self.refresh_leaderboard_cache(ui, max_width, mode);
        let participants = self.participants();
        let cache = &self.leaderboard_cache;

        let mut emit_row =
            |idx: usize, rank: usize, is_self: bool, p: &crate::core::protocol::ParticipantInfo| {
                let row = &cache.rows[idx];
                self.render_participant_row(
                    ui,
                    p,
                    rank,
                    max_width,
                    cache.spacing,
                    is_self,
                    cache.max_gap_width,
                    cache.max_right_width,
                    &row.right_text,
                    row.gap_text.as_deref(),
                    row.computed_gap_ms,
                    buf_left,
                    row.name_color.as_ref(),
                    cache.holder_offset.map(|holder_offset| TeamRow {
                        name: &row.team_text,
                        holder: &row.holder_text,
                        holder_offset,
                    }),
                );
            };

        // Render top rows
        for (i, p) in participants.iter().take(cache.top_count).enumerate() {
            emit_row(i, i + 1, cache.my_index == Some(i), p);
        }

        // Separator + the local player's rows
        if let Some(window) = &cache.window {
            ui.text_disabled("  \u{2026}");
            for (i, p) in participants
                .iter()
                .enumerate()
                .take(window.end)
                .skip(window.start)
            {
                emit_row(i, i + 1, cache.my_index == Some(i), p);
            }
        }

        // "+ N more" footer
        if cache.footer_more > 0 {
            buf_footer.clear();
            write!(buf_footer, "  + {} more", cache.footer_more).ok();
            ui.text_disabled(buf_footer);
        }
    }

    fn refresh_leaderboard_cache(
        &mut self,
        ui: &hudhook::imgui::Ui,
        max_width: f32,
        mode: LeaderboardMode,
    ) {
        let local_igt_bucket = self
            .read_igt()
            .map(|igt| igt / LEADERBOARD_REFRESH_INTERVAL_MS);
        let should_refresh = self.leaderboard_cache.version != self.machine.leaderboard_version
            || self.leaderboard_cache.local_igt_bucket != local_igt_bucket
            || (self.leaderboard_cache.max_width - max_width).abs() > f32::EPSILON
            || self.leaderboard_cache.mode != mode;
        if !should_refresh {
            return;
        }
        profile_span!("refresh_leaderboard_cache");

        let total_layers = self.seed_info().map(|s| s.total_layers).unwrap_or(0);
        let race_finished = self
            .race_info()
            .is_some_and(|r| r.status == RaceStatus::Finished);
        let race_deathless = self.race_info().map(|r| r.deathless).unwrap_or(false);
        let spacing = ui.calc_text_size(" ")[0];
        // Access fields directly (not through &self methods) so the borrow
        // checker can see they are disjoint from leaderboard_cache.
        let participants = &self.machine.race_state.participants;
        let leader_splits = self.machine.race_state.leader_splits.as_ref();
        let local_igt = self.read_igt().map(|v| v as i32);

        // The local player's live IGT while racing, the server's otherwise (a
        // finisher's is final, while the game's keeps ticking).
        let gap_igt = |p: &crate::core::protocol::ParticipantInfo| {
            if self
                .machine
                .gap_uses_local_igt(&p.id, p.status, race_finished)
            {
                local_igt.unwrap_or(p.igt_ms)
            } else {
                p.igt_ms
            }
        };
        let leader_igt_ms = participants
            .first()
            .filter(|p| {
                p.status == ParticipantStatus::Playing || p.status == ParticipantStatus::Finished
            })
            .map(gap_igt)
            .unwrap_or(0);
        let has_leader = leader_splits.is_some_and(|s| !s.is_empty())
            || participants
                .first()
                .is_some_and(|p| p.status == ParticipantStatus::Finished);
        let leader_finished = participants
            .first()
            .is_some_and(|p| p.status == ParticipantStatus::Finished);

        let my_index = self.machine.my_participant_index;
        // Gap to the leader, the leader itself having none, nor a DNF, even
        // once the race is over and the server's gap_ms would give it one.
        let leader_gap = |i: usize, p: &crate::core::protocol::ParticipantInfo| {
            if !has_leader || p.status == ParticipantStatus::Abandoned {
                None
            } else if p.status == ParticipantStatus::Finished || race_finished {
                p.gap_ms
            } else {
                leader_splits.and_then(|splits| {
                    crate::core::compute_gap(
                        gap_igt(p),
                        p.current_layer,
                        p.layer_entry_igt,
                        splits,
                        i == 0,
                        p.status,
                        leader_igt_ms,
                        leader_finished,
                    )
                })
            }
        };
        let my_row = my_index.zip(my_index.and_then(|m| participants.get(m)));
        let centered = mode == LeaderboardMode::Centered
            && crate::core::centers_on_player(
                my_index,
                my_row.and_then(|(m, p)| leader_gap(m, p)),
                my_row.is_some_and(|(_, p)| p.layer_entry_igts.is_some()),
                has_leader,
            );
        let me = my_row
            .filter(|_| centered)
            .map(|(m, p)| (m, crate::core::GapRunner::new(p, gap_igt(p))));

        let cache = &mut self.leaderboard_cache;
        cache.rows.clear();
        cache.max_gap_width = 0.0;
        cache.max_right_width = 0.0;

        profile_span!("leaderboard_rows");
        for (i, p) in participants.iter().enumerate() {
            let computed_gap_ms = match &me {
                Some((m, me)) => crate::core::gap_from_player(
                    &crate::core::GapRunner::new(p, gap_igt(p)),
                    i,
                    me,
                    *m,
                ),
                None => leader_gap(i, p),
            };

            let mut row = LeaderboardRowCache::default();
            write_participant_right_text(
                &mut row.right_text,
                p.status,
                p.current_layer,
                total_layers,
                p.igt_ms,
                race_deathless,
                p.death_count,
            );
            cache.max_right_width = cache
                .max_right_width
                .max(ui.calc_text_size(&row.right_text)[0]);

            if let Some(gap_ms) = computed_gap_ms {
                let mut gap_text = String::with_capacity(16);
                crate::core::format_gap_into(&mut gap_text, gap_ms);
                cache.max_gap_width = cache.max_gap_width.max(ui.calc_text_size(&gap_text)[0]);
                row.gap_text = Some(gap_text);
            }
            row.computed_gap_ms = computed_gap_ms;
            row.name_color = p.name_template.as_ref().and_then(|nt| {
                if let Some((a, b)) = nt.gradient.as_ref() {
                    Some(crate::dll::tracker::ResolvedNameColor::Gradient(
                        crate::core::parse_hex_color(a, 1.0),
                        crate::core::parse_hex_color(b, 1.0),
                    ))
                } else if let Some(c) = nt.color.as_ref() {
                    Some(crate::dll::tracker::ResolvedNameColor::Solid(
                        crate::core::parse_hex_color(c, 1.0),
                    ))
                } else {
                    None
                }
            });
            cache.rows.push(row);
        }

        cache.my_index = my_index;
        let layout = crate::core::compute_leaderboard_layout(participants.len(), my_index, mode);

        // Relay: the holders line up in a column after the widest team name
        // of the rows shown, and both names are cut here, not per frame.
        cache.holder_offset = None;
        let holders = || {
            participants
                .iter()
                .enumerate()
                .filter(|(i, _)| layout.shows(*i))
                .map(|(i, p)| {
                    let name = p
                        .twitch_display_name
                        .as_deref()
                        .unwrap_or(&p.twitch_username);
                    (i, name, self.machine.leaderboard_holder(p))
                })
        };
        if holders().any(|(_, _, holder)| holder.is_some()) {
            profile_span!("leaderboard_holders");
            // What `render_participant_row` leaves the name: the row minus
            // the rank prefix (as wide for every rank under 100 on the mono
            // face), the gap and the right columns.
            let right_x = max_width - cache.max_right_width;
            let gap_x = if cache.max_gap_width > 0.0 {
                right_x - spacing - cache.max_gap_width
            } else {
                right_x
            };
            let area = gap_x - spacing - ui.calc_text_size(" 1. ")[0];
            let _body = self
                .overlay_fonts
                .as_ref()
                .map(|f| ui.push_font(f.body_small));
            let (mut widest_team, mut widest_holder) = (0.0f32, 0.0f32);
            for (_, name, holder) in holders() {
                widest_team = widest_team.max(ui.calc_text_size(name)[0]);
                if let Some(holder) = holder {
                    widest_holder = widest_holder.max(ui.calc_text_size(holder)[0]);
                }
            }
            let column = holder_column(area, widest_team, widest_holder, 2.0 * spacing);
            for (i, name, holder) in holders() {
                let row = &mut cache.rows[i];
                row.team_text
                    .push_str(&truncate_to_width(ui, name, column.team_max));
                if let Some(holder) = holder {
                    row.holder_text
                        .push_str(&truncate_to_width(ui, holder, column.holder_max));
                }
            }
            cache.holder_offset = Some(column.offset);
        }

        cache.top_count = layout.top_count;
        cache.window = layout.window;
        cache.footer_more = layout.footer_more;
        cache.mode = mode;
        cache.version = self.machine.leaderboard_version;
        cache.local_igt_bucket = local_igt_bucket;
        cache.max_width = max_width;
        cache.spacing = spacing;
    }

    /// Status message: persistent danger banner for permanent errors,
    /// temporary gold banner otherwise.
    fn render_status_message(&self, ui: &hudhook::imgui::Ui) {
        let _small = self
            .overlay_fonts
            .as_ref()
            .map(|f| ui.push_font(f.body_small));
        let c = &self.cached_colors;
        // Permanent errors are always visible
        if let Some(ref err) = self.machine.permanent_error {
            ui.separator();
            ui.text_colored(c.danger, err);
            return;
        }
        // Update-available notice (transient, low-key)
        if let Some(notice) = self.get_update_notice() {
            ui.separator();
            ui.text_colored(c.gold, notice);
        }
        // Temporary status messages (auto-dismiss)
        if let Some(status) = self.get_status() {
            ui.separator();
            ui.text_colored(c.gold, status);
        }
    }

    #[cfg(debug_assertions)]
    fn render_debug(&self, ui: &hudhook::imgui::Ui) {
        // Raw data dump: mono throughout
        let _mono = self.overlay_fonts.as_ref().map(|f| ui.push_font(f.mono));
        let c = &self.cached_colors;
        ui.text_colored(c.gold, "Debug");

        let debug = self.debug_info();

        // Zones: show each participant's current_zone
        ui.text_disabled("Zones:");
        let participants = self.participants();
        if participants.is_empty() {
            ui.text("  \u{2013}");
        } else {
            for p in participants {
                let name = p
                    .twitch_display_name
                    .as_deref()
                    .unwrap_or(&p.twitch_username);
                let zone = p.current_zone.as_deref().unwrap_or("\u{2013}");
                ui.text(format!("  {}: {}", name, zone));
            }
        }

        // Flag reader diagnostics
        ui.text_disabled("Flag reader:");
        ui.same_line();
        let status_color = if debug.flag_reader_ok {
            c.success
        } else {
            c.danger
        };
        ui.text_colored(status_color, &debug.flag_reader_status);

        // Vanilla flag sanity check (category 0 should always exist)
        let (sanity_color, sanity_label) = match &debug.vanilla_sanity {
            FlagReadResult::Set => (c.success, "true"),
            FlagReadResult::NotSet => (c.text, "false"),
            FlagReadResult::Unreadable => (c.danger, "None"),
        };
        ui.text("  vanilla 6:");
        ui.same_line();
        ui.text_colored(sanity_color, sanity_label);

        // Raw loading byte (engine flags 2200-2207, GameState::read_loading_byte)
        ui.text("  loading byte:");
        ui.same_line();
        match debug.loading_byte {
            Some(b) => {
                let color = if b == 0 { c.text } else { c.gold };
                ui.text_colored(color, format!("{:#010b}", b));
            }
            None => ui.text_colored(c.danger, "None"),
        }

        // Direct screen signal + blackscreen fade (CSMenuManImp), the
        // freeze/reveal inputs. n/a = unmapped build.
        ui.text("  screen in game:");
        ui.same_line();
        match debug.screen_in_game {
            Some(b) => ui.text_colored(
                if b { c.text } else { c.gold },
                if b { "true" } else { "false" },
            ),
            None => ui.text_colored(c.danger, "n/a"),
        }
        ui.text("  blackscreen:");
        ui.same_line();
        match debug.blackscreen {
            Some(b) => ui.text_colored(
                if b { c.gold } else { c.text },
                if b { "true" } else { "false" },
            ),
            None => ui.text_colored(c.danger, "n/a"),
        }

        // Return-to-title Lua bit (debug telemetry only; not the quit-out
        // detector). None = AOB unresolved or pointer chain null.
        ui.text("  return-title bit:");
        ui.same_line();
        match debug.quit_out_bit {
            Some(b) => {
                let color = if b { c.gold } else { c.text };
                ui.text_colored(color, if b { "true" } else { "false" });
            }
            None => ui.text_colored(c.text, "n/a"),
        }

        if !debug.sample_reads.is_empty() {
            for (flag_id, result) in &debug.sample_reads {
                let (color, label) = match result {
                    FlagReadResult::Set => (c.success, "true"),
                    FlagReadResult::NotSet => (c.text, "false"),
                    FlagReadResult::Unreadable => (c.danger, "None"),
                };
                ui.text(format!("  {}:", flag_id));
                ui.same_line();
                ui.text_colored(color, label);
            }
        }

        // Last sent message
        ui.text_disabled("Sent:");
        ui.same_line();
        ui.text(debug.last_sent.as_deref().unwrap_or("\u{2013}"));

        // Last received message
        ui.text_disabled("Recv:");
        ui.same_line();
        ui.text(debug.last_received.as_deref().unwrap_or("\u{2013}"));
    }
}

/// Draw one countdown glyph centered on `center` at `font_px`, haloed.
///
/// The caller pushes the countdown face first; the size comes from the window
/// font scale, since the atlas holds that face at a single size.
fn draw_countdown_glyph(
    ui: &hudhook::imgui::Ui,
    label: &str,
    center: [f32; 2],
    font_px: f32,
    color: [f32; 4],
) {
    ui.set_window_font_scale(font_px / COUNTDOWN_FONT_ATLAS_PX);
    // Horizontally the advance box is the right box to center on; vertically
    // it is not, since its empty descender would push the digits above the
    // ring they sit in.
    let width = ui.calc_text_size(label)[0];
    let origin = [
        center[0] - width * 0.5,
        center[1] - font_px * DIGIT_INK_CENTER,
    ];

    // Faux glow: the glyph ringed around itself at low alpha. ImGui offers no
    // blur, and eight offsets read as a halo at this size.
    let glow = [color[0], color[1], color[2], color[3] * 0.16];
    let radius = font_px * 0.04;
    for i in 0..8 {
        let angle = std::f32::consts::TAU * i as f32 / 8.0;
        ui.set_cursor_screen_pos([
            origin[0] + radius * angle.cos(),
            origin[1] + radius * angle.sin(),
        ]);
        ui.text_colored(glow, label);
    }

    ui.set_cursor_screen_pos(origin);
    ui.text_colored(color, label);
}

/// Slots of the relay block's cut texts (`CutCache`): the title, the line
/// (the waiting banner's, or the menu's note), the detail, then a name and a
/// counter per menu row.
const CUT_TITLE: usize = 0;
const CUT_LINE: usize = 1;
const CUT_DETAIL: usize = 2;
const CUT_ROWS: usize = 3;
/// Slots of the panel's relay line.
const LINE_LABEL: usize = 0;
const LINE_COUNT: usize = 1;
const LINE_HINT: usize = 2;

/// A text cut to a width by `truncate_to_width`, and its measured width,
/// kept between frames: a name from the server is cut (a linear scan and an
/// allocation) only when the text, the width limit or the pixel size it was
/// measured at changes, and a frame in between compares strings and copies a
/// float.
#[derive(Default)]
pub(crate) struct CutText {
    source: String,
    cut: String,
    limit: f32,
    px: f32,
    width: f32,
    /// Letter spacing the text was laid out with, 0 for none.
    tracking: f32,
    /// Left edge of each glyph from the text's start, and the whole width,
    /// when the text is tracked.
    offsets: Vec<f32>,
    tracked_width: f32,
    was_cut: bool,
    valid: bool,
}

/// The cut texts of one block, by slot. The caller measures under the face
/// and the font scale that draw the text.
#[derive(Default)]
pub(crate) struct CutCache {
    slots: Vec<CutText>,
}

impl CutCache {
    /// Bring slot `i` up to date for `text` cut to `limit` pixels at `px`.
    fn update(&mut self, i: usize, ui: &hudhook::imgui::Ui, text: &str, limit: f32, px: f32) {
        self.refresh(i, ui, text, limit, px, 0.0);
    }

    /// `update` for a text drawn with `tracking` pixels after every glyph:
    /// the glyphs' offsets are kept with the cut, so a steady frame measures
    /// nothing.
    fn update_tracked(
        &mut self,
        i: usize,
        ui: &hudhook::imgui::Ui,
        text: &str,
        limit: f32,
        px: f32,
        tracking: f32,
    ) {
        self.refresh(i, ui, text, limit, px, tracking);
    }

    fn refresh(
        &mut self,
        i: usize,
        ui: &hudhook::imgui::Ui,
        text: &str,
        limit: f32,
        px: f32,
        tracking: f32,
    ) {
        if self.slots.len() <= i {
            self.slots.resize_with(i + 1, CutText::default);
        }
        let slot = &mut self.slots[i];
        if slot.valid
            && slot.limit == limit
            && slot.px == px
            && slot.tracking == tracking
            && slot.source == text
        {
            return;
        }
        slot.source.clear();
        slot.source.push_str(text);
        let cut = truncate_to_width(ui, text, limit);
        // Not `Cow::Owned`: under the ellipsis' own width the cut is the
        // borrowed ellipsis alone.
        slot.was_cut = cut != text;
        slot.cut.clear();
        slot.cut.push_str(&cut);
        slot.width = ui.calc_text_size(&cut)[0];
        slot.offsets.clear();
        slot.tracked_width = 0.0;
        if tracking > 0.0 {
            let mut utf8 = [0u8; 4];
            let mut x = 0.0;
            for ch in cut.chars() {
                slot.offsets.push(x);
                x += ui.calc_text_size(ch.encode_utf8(&mut utf8))[0] + tracking;
            }
            // The last glyph carries no trailing space.
            slot.tracked_width = (x - tracking).max(0.0);
        }
        slot.limit = limit;
        slot.px = px;
        slot.tracking = tracking;
        slot.valid = true;
    }

    /// The glyph offsets and width of a tracked slot (see `update_tracked`).
    fn tracked(&self, i: usize) -> (&str, &[f32], f32) {
        match self.slots.get(i) {
            Some(slot) => (self.text(i), &slot.offsets, slot.tracked_width),
            None => ("", &[], 0.0),
        }
    }

    /// The text of slot `i` as it draws (empty before its first update).
    fn text(&self, i: usize) -> &str {
        match self.slots.get(i) {
            Some(slot) if slot.was_cut => &slot.cut,
            Some(slot) => &slot.source,
            None => "",
        }
    }

    fn width(&self, i: usize) -> f32 {
        self.slots.get(i).map_or(0.0, |slot| slot.width)
    }
}

/// The window font scale that draws the mono face at `px` pixels.
fn fonts_mono_scale(ui: &hudhook::imgui::Ui, fonts: &OverlayFonts, px: f32) -> f32 {
    ui.fonts()
        .get_font(fonts.mono)
        .map_or(1.0, |font| px / font.font_size.max(1.0))
}

/// Draw `text` with its left edge at `x`, a dark copy offset by `shadow`
/// under it. The caller pushed the face and set the window font scale.
fn draw_shadowed(
    ui: &hudhook::imgui::Ui,
    text: &str,
    x: f32,
    y: f32,
    shadow: f32,
    color: [f32; 4],
    shadow_color: [f32; 4],
) {
    ui.set_cursor_screen_pos([x + shadow, y + shadow]);
    ui.text_colored(shadow_color, text);
    ui.set_cursor_screen_pos([x, y]);
    ui.text_colored(color, text);
}

/// Draw the backdrop band of a top-centre block on the background draw list,
/// under every window: `ground` at `BAND_ALPHA` times `alpha` behind the
/// block, faded to nothing on every side.
fn draw_backdrop_band(ui: &hudhook::imgui::Ui, band: &BackdropBand, ground: [f32; 4], alpha: f32) {
    let [r, g, b, _] = ground;
    let core = [r, g, b, BAND_ALPHA * alpha];
    let clear = [r, g, b, 0.0];
    let [x0, x1, x2, x3] = band.x;
    let [y0, y1, y2, y3] = band.y;
    let draw = ui.get_background_draw_list();
    // Colours go upper left, upper right, bottom right, bottom left.
    draw.add_rect_filled_multicolor([x1, y1], [x2, y2], core, core, core, core);
    draw.add_rect_filled_multicolor([x0, y1], [x1, y2], clear, core, core, clear);
    draw.add_rect_filled_multicolor([x2, y1], [x3, y2], core, clear, clear, core);
    draw.add_rect_filled_multicolor([x1, y0], [x2, y1], clear, clear, core, core);
    draw.add_rect_filled_multicolor([x1, y2], [x2, y3], core, core, clear, clear);
    // A corner is given from its outer point to its inner one: ImGui splits
    // a rectangle along the diagonal between the two points it is given, so
    // the four corners fade alike.
    for (outer_x, inner_x) in [(x0, x1), (x3, x2)] {
        for (outer_y, inner_y) in [(y0, y1), (y3, y2)] {
            draw.add_rect_filled_multicolor(
                [outer_x, outer_y],
                [inner_x, inner_y],
                clear,
                clear,
                core,
                clear,
            );
        }
    }
}

/// A tracked text of `CutCache` slot `i`, its middle at `center_x`, with a
/// dark copy offset by `shadow`: the glyphs' places were measured when the
/// slot was updated, so nothing is measured here. Same result as
/// `draw_tracked_centered`.
#[allow(clippy::too_many_arguments)]
fn draw_tracked_cached(
    ui: &hudhook::imgui::Ui,
    cuts: &CutCache,
    i: usize,
    center_x: f32,
    y: f32,
    shadow: f32,
    color: [f32; 4],
    shadow_color: [f32; 4],
) {
    let (text, offsets, total) = cuts.tracked(i);
    let x0 = center_x - total * 0.5;
    let mut utf8 = [0u8; 4];
    for (ch, offset) in text.chars().zip(offsets) {
        let glyph = ch.encode_utf8(&mut utf8);
        let x = x0 + offset;
        ui.set_cursor_screen_pos([x + shadow, y + shadow]);
        ui.text_colored(shadow_color, &*glyph);
        ui.set_cursor_screen_pos([x, y]);
        ui.text_colored(color, &*glyph);
    }
}

/// Like `draw_centered` with `tracking` pixels added after every glyph
/// (ImGui has no letter spacing, so each glyph is placed on its own). Only
/// for the banner title, a handful of glyphs shown for a few seconds.
#[allow(clippy::too_many_arguments)]
fn draw_tracked_centered(
    ui: &hudhook::imgui::Ui,
    text: &str,
    center_x: f32,
    y: f32,
    tracking: f32,
    shadow: f32,
    color: [f32; 4],
    shadow_color: [f32; 4],
) -> f32 {
    let mut utf8 = [0u8; 4];
    let mut total = 0.0;
    for ch in text.chars() {
        total += ui.calc_text_size(ch.encode_utf8(&mut utf8))[0] + tracking;
    }
    // The last glyph carries no trailing space.
    let width = (total - tracking).max(0.0);
    let mut x = center_x - width * 0.5;
    for ch in text.chars() {
        let glyph = ch.encode_utf8(&mut utf8);
        ui.set_cursor_screen_pos([x + shadow, y + shadow]);
        ui.text_colored(shadow_color, &*glyph);
        ui.set_cursor_screen_pos([x, y]);
        ui.text_colored(color, &*glyph);
        x += ui.calc_text_size(&*glyph)[0] + tracking;
    }
    width
}

/// Write a time value (unsigned ms) as HH:MM:SS into a buffer.
fn write_time_u32(buf: &mut String, ms: u32) {
    let secs = ms / 1000;
    let mins = secs / 60;
    let hours = mins / 60;
    write!(buf, "{:02}:{:02}:{:02}", hours, mins % 60, secs % 60).ok();
}

/// Word-wrap `text` into lines that fit within `max_width`, prepending `indent` to each line.
fn wrap_text(ui: &hudhook::imgui::Ui, indent: &str, text: &str, max_width: f32) -> Vec<String> {
    let full = format!("{}{}", indent, text);
    if ui.calc_text_size(&full)[0] <= max_width {
        return vec![full];
    }

    let mut lines = Vec::new();
    let mut current_line = indent.to_string();
    for word in text.split_whitespace() {
        let candidate = if current_line.len() == indent.len() {
            format!("{}{}", current_line, word)
        } else {
            format!("{} {}", current_line, word)
        };

        if ui.calc_text_size(&candidate)[0] <= max_width {
            current_line = candidate;
        } else if current_line.len() == indent.len() {
            // Single word exceeds max_width, truncate it
            let truncated = truncate_to_width(ui, &candidate, max_width);
            lines.push(truncated.into_owned());
        } else {
            lines.push(current_line);
            current_line = format!("{}{}", indent, word);
        }
    }
    if current_line.len() > indent.len() {
        lines.push(current_line);
    }

    lines
}

/// hudhook requires at least one ImGui window per frame; this builds an
/// invisible placeholder.
fn build_hidden_window(ui: &hudhook::imgui::Ui) {
    ui.window("##hidden")
        .position([-100.0, -100.0], Condition::Always)
        .size([1.0, 1.0], Condition::Always)
        .no_decoration()
        .build(|| {});
}

/// Truncate text to fit within `max_width` pixels, adding "\u{2026}" if needed.
///
/// Returns `Cow::Borrowed` when the text fits (zero allocations in the common case).
/// When truncation is needed, does a linear forward scan and one allocation for the result.
fn truncate_to_width<'a>(ui: &hudhook::imgui::Ui, text: &'a str, max_width: f32) -> Cow<'a, str> {
    if ui.calc_text_size(text)[0] <= max_width {
        return Cow::Borrowed(text);
    }

    let ellipsis = "\u{2026}"; // …
    let ellipsis_width = ui.calc_text_size(ellipsis)[0];
    let target_width = max_width - ellipsis_width;
    if target_width <= 0.0 {
        return Cow::Borrowed(ellipsis);
    }

    // Linear forward scan: find the longest byte prefix that fits
    let mut last_fit = 0;
    for (byte_pos, _) in text.char_indices().skip(1) {
        if ui.calc_text_size(&text[..byte_pos])[0] > target_width {
            break;
        }
        last_fit = byte_pos;
    }

    Cow::Owned(format!("{}{}", &text[..last_fit], ellipsis))
}
