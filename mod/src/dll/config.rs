//! Configuration for SpeedFog Racing mod
//!
//! Loads settings from speedfog_racing.toml next to the DLL.

use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use tracing::info;
use windows::Win32::Foundation::{HINSTANCE, HMODULE};
use windows::Win32::System::LibraryLoader::GetModuleFileNameW;

use super::hotkey::{deserialize_optional_hotkey, serialize_optional_hotkey, Hotkey};
use crate::core::format::LeaderboardMode;
use crate::core::key_names::KeyCode;

/// Server connection settings
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ServerSettings {
    /// WebSocket server URL (e.g., "wss://speedfog-racing.example.com")
    pub url: String,
    /// Participant's mod token (unique per player per race)
    pub mod_token: String,
    /// Race ID (UUID)
    pub race_id: String,
    /// Training mode: hides leaderboard, uses /ws/training/ endpoint
    #[serde(default)]
    pub training: bool,
    /// Seed ID from seed pack, used to detect stale packs after seed re-roll
    #[serde(default)]
    pub seed_id: String,
}

impl Default for ServerSettings {
    fn default() -> Self {
        Self {
            url: String::new(),
            mod_token: String::new(),
            race_id: String::new(),
            training: false,
            seed_id: String::new(),
        }
    }
}

/// Screen corner the overlay window is anchored to.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum OverlayAnchor {
    TopLeft,
    TopRight,
    BottomLeft,
    BottomRight,
}

fn default_anchor() -> OverlayAnchor {
    OverlayAnchor::TopRight
}

/// Overlay display settings
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OverlaySettings {
    /// Enable overlay
    #[serde(default = "default_enabled")]
    pub enabled: bool,

    /// Path to TTF font file (overrides the body face only; the display and
    /// mono faces stay embedded).
    ///   - Empty "" (default): uses the embedded Public Sans font shipped with the mod.
    ///   - Filename only "arial.ttf": looks in C:\Windows\Fonts\ then DLL directory.
    ///   - Relative path "fonts/custom.ttf": relative to DLL directory.
    ///   - Absolute path "C:\Fonts\MyFont.ttf": uses the specified file.
    #[serde(default)]
    pub font_path: String,

    /// Font size in pixels (20.0 recommended for 1080p, 40.0 for 4K)
    #[serde(default = "default_font_size")]
    pub font_size: f32,

    /// Background color as hex "#RRGGBB"
    #[serde(default = "default_background_color")]
    pub background_color: String,

    /// Background opacity (0.0 = fully transparent, 1.0 = fully opaque)
    #[serde(default = "default_background_opacity")]
    pub background_opacity: f32,

    /// Main text color as hex "#RRGGBB"
    #[serde(default = "default_text_color")]
    pub text_color: String,

    /// Secondary/disabled text color as hex "#RRGGBB"
    #[serde(default = "default_text_disabled_color")]
    pub text_disabled_color: String,

    /// Show window border
    #[serde(default)]
    pub show_border: bool,

    /// Border color as hex "#RRGGBB" (only used if show_border = true)
    #[serde(default = "default_border_color")]
    pub border_color: String,

    /// Screen corner the overlay is anchored to:
    /// "top-left", "top-right", "bottom-left" or "bottom-right".
    #[serde(default = "default_anchor")]
    pub anchor: OverlayAnchor,

    /// Horizontal margin from the anchored corner in pixels.
    #[serde(default = "default_position_offset_x")]
    pub position_offset_x: f32,

    /// Vertical margin from the anchored corner in pixels.
    #[serde(default = "default_position_offset_y")]
    pub position_offset_y: f32,

    /// Draw the race countdown across the whole screen (digits, ring and a
    /// soft vignette) on top of the status line's own countdown.
    #[serde(default = "default_fullscreen_countdown")]
    pub fullscreen_countdown: bool,

    /// Leaderboard layout the overlay starts on: "centered" (top 3, then the
    /// player between the three runners ahead and behind, gaps relative to
    /// the player) or "top" (top 10, gaps relative to the leader). The
    /// leaderboard hotkey cycles from it.
    #[serde(default)]
    pub leaderboard_mode: LeaderboardMode,
}

fn default_enabled() -> bool {
    true
}
// The server-generated config writes font_size (falling back to this value),
// background_color, background_opacity, text_color, text_disabled_color and
// border_color with these same defaults. Keep in sync with
// server/speedfog_racing/services/seed_pack_service.py.
fn default_font_size() -> f32 {
    20.0
}
fn default_background_color() -> String {
    "#0F1923".to_string()
}
fn default_background_opacity() -> f32 {
    0.55
}
fn default_text_color() -> String {
    "#E8E6E1".to_string()
}
fn default_text_disabled_color() -> String {
    // The charter's secondary grey, not its disabled grey: the overlay sits
    // on live gameplay at partial opacity, one contrast step above the site
    "#96A0AD".to_string()
}
fn default_border_color() -> String {
    "#253550".to_string()
}
fn default_position_offset_x() -> f32 {
    20.0
}
fn default_position_offset_y() -> f32 {
    20.0
}
fn default_fullscreen_countdown() -> bool {
    true
}

impl Default for OverlaySettings {
    fn default() -> Self {
        Self {
            enabled: default_enabled(),
            font_path: String::new(),
            font_size: default_font_size(),
            background_color: default_background_color(),
            background_opacity: default_background_opacity(),
            text_color: default_text_color(),
            text_disabled_color: default_text_disabled_color(),
            show_border: false,
            border_color: default_border_color(),
            anchor: default_anchor(),
            position_offset_x: default_position_offset_x(),
            position_offset_y: default_position_offset_y(),
            fullscreen_countdown: default_fullscreen_countdown(),
            leaderboard_mode: LeaderboardMode::default(),
        }
    }
}

/// Keybindings
///
/// Each key can be set to a key name (e.g. "f9") or "none" to disable.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct KeyBindings {
    /// Toggle UI visibility (default: F9, "none" to disable)
    #[serde(
        default = "default_toggle_ui",
        deserialize_with = "deserialize_optional_hotkey",
        serialize_with = "serialize_optional_hotkey"
    )]
    pub toggle_ui: Option<Hotkey>,
    /// Toggle debug overlay section (default: none). Debug builds only: a
    /// release build ignores the key, as it has no debug overlay.
    #[cfg(debug_assertions)]
    #[serde(
        default = "default_toggle_debug",
        deserialize_with = "deserialize_optional_hotkey",
        serialize_with = "serialize_optional_hotkey"
    )]
    pub toggle_debug: Option<Hotkey>,
    /// Cycle the leaderboard: starting layout, hidden, the other layout
    /// (default: F10, "none" to disable)
    #[serde(
        default = "default_toggle_leaderboard",
        deserialize_with = "deserialize_optional_hotkey",
        serialize_with = "serialize_optional_hotkey"
    )]
    pub toggle_leaderboard: Option<Hotkey>,
    /// The baton key of a relay race: the holder's menu and a waiting
    /// runner's take; inert on any other race (default: F8, "none" to
    /// disable)
    #[serde(
        default = "default_relay",
        deserialize_with = "deserialize_optional_hotkey",
        serialize_with = "serialize_optional_hotkey"
    )]
    pub relay: Option<Hotkey>,
}

fn default_toggle_ui() -> Option<Hotkey> {
    Some(Hotkey::default()) // F9
}

#[cfg(debug_assertions)]
fn default_toggle_debug() -> Option<Hotkey> {
    None
}

fn default_toggle_leaderboard() -> Option<Hotkey> {
    Some(Hotkey { key: KeyCode::F10 })
}

fn default_relay() -> Option<Hotkey> {
    Some(Hotkey { key: KeyCode::F8 })
}

impl Default for KeyBindings {
    fn default() -> Self {
        Self {
            toggle_ui: default_toggle_ui(),
            #[cfg(debug_assertions)]
            toggle_debug: default_toggle_debug(),
            toggle_leaderboard: default_toggle_leaderboard(),
            relay: default_relay(),
        }
    }
}

/// Relay race settings: the player's profile settings, written by the server
/// into each generated config. Inert on any other race.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RelaySettings {
    /// While waiting at the Roundtable Hold, hear the boss music of the fight
    /// the team's holder is in (default: on, also when the key or the table
    /// is missing)
    #[serde(default = "default_enabled")]
    pub boss_music: bool,
}

impl Default for RelaySettings {
    fn default() -> Self {
        Self {
            boss_music: default_enabled(),
        }
    }
}

/// Main config structure
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct RaceConfig {
    #[serde(default)]
    pub server: ServerSettings,
    #[serde(default)]
    pub overlay: OverlaySettings,
    #[serde(default)]
    pub keybindings: KeyBindings,
    #[serde(default)]
    pub relay: RelaySettings,
}

impl RaceConfig {
    pub const CONFIG_FILENAME: &'static str = "speedfog_racing.toml";

    /// Get DLL directory path
    pub fn get_dll_directory(hmodule: HINSTANCE) -> Option<PathBuf> {
        let mut buffer = [0u16; 260];
        let len = unsafe { GetModuleFileNameW(Some(HMODULE(hmodule.0)), &mut buffer) } as usize;
        if len == 0 || len >= buffer.len() {
            return None;
        }
        let dll_path = String::from_utf16_lossy(&buffer[..len]);
        PathBuf::from(dll_path).parent().map(|p| p.to_path_buf())
    }

    /// Load config from file next to DLL
    pub fn load(hmodule: HINSTANCE) -> Result<Self, String> {
        let dir = Self::get_dll_directory(hmodule).ok_or("Could not get DLL directory")?;
        let config_path = dir.join(Self::CONFIG_FILENAME);

        if !config_path.exists() {
            return Err(format!("Config file not found: {}", config_path.display()));
        }

        let contents = fs::read_to_string(&config_path)
            .map_err(|e| format!("Failed to read config: {}", e))?;

        let config: RaceConfig =
            toml::from_str(&contents).map_err(|e| format!("Failed to parse config: {}", e))?;

        info!(path = %config_path.display(), "Loaded race config");
        Ok(config)
    }

    /// Check if config is valid for racing
    pub fn is_valid(&self) -> bool {
        !self.server.url.is_empty()
            && !self.server.mod_token.is_empty()
            && !self.server.race_id.is_empty()
    }
}
