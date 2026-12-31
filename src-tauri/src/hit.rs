//! Decides when the overlay catches the mouse and when clicks pass through it.
//! No OS calls here, so the rules can be tested on their own.

use serde::Deserialize;

/// An interactive area, in the web page's CSS pixels.
#[derive(Debug, Clone, Copy, Deserialize)]
pub struct Region {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl Region {
    fn contains(&self, x: f64, y: f64) -> bool {
        x >= self.x && x < self.x + self.w && y >= self.y && y < self.y + self.h
    }
}

/// Where the window sits, in physical screen pixels.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Geometry {
    pub x: f64,
    pub y: f64,
    pub scale: f64,
}

impl Default for Geometry {
    fn default() -> Self {
        Self { x: 0.0, y: 0.0, scale: 1.0 }
    }
}

#[derive(Debug, Default)]
pub struct HitMap {
    pub geometry: Geometry,
    pub regions: Vec<Region>,
    /// A hand is carrying something, so the whole window stays interactive.
    pub captured: bool,
}

impl HitMap {
    fn covers(&self, screen_x: f64, screen_y: f64) -> bool {
        let x = (screen_x - self.geometry.x) / self.geometry.scale;
        let y = (screen_y - self.geometry.y) / self.geometry.scale;
        self.regions.iter().any(|r| r.contains(x, y))
    }

    /// Whether the window should catch the mouse now. `cursor` is None when
    /// Windows will not report it, such as on the lock screen.
    pub fn interactive(&self, current: bool, cursor: Option<(f64, f64)>, button_down: bool) -> bool {
        if button_down {
            // Never switch mid-press. Dragging a file across a panel must not land
            // on the HUD, and dragging a panel fast must not drop it.
            return current;
        }
        self.captured || cursor.is_some_and(|(x, y)| self.covers(x, y))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn map(scale: f64) -> HitMap {
        HitMap {
            geometry: Geometry { x: 0.0, y: 0.0, scale },
            regions: vec![Region { x: 100.0, y: 50.0, w: 200.0, h: 100.0 }],
            captured: false,
        }
    }

    #[test]
    fn clicks_pass_through_outside_regions() {
        let m = map(1.0);
        assert!(m.interactive(false, Some((150.0, 80.0)), false));
        assert!(!m.interactive(true, Some((99.0, 80.0)), false));
        assert!(!m.interactive(true, Some((300.0, 80.0)), false));
    }

    #[test]
    fn regions_follow_display_scaling() {
        let m = map(1.25); // The panel covers physical x 125..375.
        assert!(!m.interactive(false, Some((110.0, 80.0)), false));
        assert!(m.interactive(false, Some((370.0, 80.0)), false));
    }

    #[test]
    fn regions_follow_the_window_origin() {
        let mut m = map(1.0);
        m.geometry.x = 1920.0;
        assert!(m.interactive(false, Some((2070.0, 80.0)), false));
        assert!(!m.interactive(false, Some((150.0, 80.0)), false));
    }

    #[test]
    fn state_is_frozen_while_a_button_is_down() {
        let m = map(1.0);
        assert!(!m.interactive(false, Some((150.0, 80.0)), true));
        assert!(m.interactive(true, Some((900.0, 800.0)), true));
    }

    #[test]
    fn a_hand_grab_holds_the_whole_window() {
        let mut m = map(1.0);
        m.captured = true;
        assert!(m.interactive(false, Some((900.0, 800.0)), false));
    }

    #[test]
    fn an_unknown_cursor_is_never_over_the_hud() {
        assert!(!map(1.0).interactive(true, None, false));
    }
}
