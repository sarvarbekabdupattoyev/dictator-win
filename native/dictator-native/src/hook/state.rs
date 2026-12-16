//! What the hook callbacks decide, without Windows: a port of `KeyboardHook._keyboard_proc`, `_decide_swallow`,
//! `_mouse_proc_fn`, `_reset_tracking` and `drop_stale_modifiers` (`dictation/win/hook.py`).
//!
//! The [`Tracker`] lives on the hook thread and is only touched there (callbacks and jobs run on that thread), so
//! it needs no lock. Every type here is `Copy` and allocation-free: a callback must stay well under a millisecond.

use serde::Deserialize;
use serde_json::{Value, json};

use super::binding::{Binding, ModifierSet, generic_to_left, modifier_slot, vk};
use crate::input::{AGENT_MARKER, VOICE_MARKER};

/// `RawInput.kind`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Flags,
    Key,
    Mouse,
    TapDisabled,
    Foreground,
}

impl Kind {
    pub fn name(self) -> &'static str {
        match self {
            Self::Flags => "flags",
            Self::Key => "key",
            Self::Mouse => "mouse",
            Self::TapDisabled => "tapDisabled",
            Self::Foreground => "foreground",
        }
    }
}

/// `RawInput.detail`, without allocating in the callback.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Detail {
    None,
    /// The health check found the hook dropped by Windows and installed it again.
    Reinstalled,
    /// `WM_WTSSESSION_CHANGE` with this `wParam` (lock, unlock, console or remote switch).
    SessionChange(u32),
    /// The helper had to drop hook events (Python stopped reading): what Python saw may have holes.
    Dropped,
}

/// One `hook.input` event: the fields of Python's `RawInput` (kind, at, flags, code, down, detail).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Raw {
    pub kind: Kind,
    /// Nanoseconds on Python's `perf_counter_ns` clock ([`crate::clock::now_ns`]).
    pub at: u64,
    pub flags: u32,
    /// The virtual-key code (`key`) or the window handle (`foreground`).
    pub code: u64,
    pub down: bool,
    pub detail: Detail,
}

impl Raw {
    pub fn new(kind: Kind, at: u64) -> Self {
        Self {
            kind,
            at,
            flags: 0,
            code: 0,
            down: false,
            detail: Detail::None,
        }
    }

    pub fn flags(at: u64, flags: u32) -> Self {
        Self {
            flags,
            ..Self::new(Kind::Flags, at)
        }
    }

    pub fn key(at: u64, flags: u32, code: u32, down: bool) -> Self {
        Self {
            flags,
            code: u64::from(code),
            down,
            ..Self::new(Kind::Key, at)
        }
    }

    pub fn tap_disabled(at: u64, detail: Detail) -> Self {
        Self {
            detail,
            ..Self::new(Kind::TapDisabled, at)
        }
    }

    pub fn foreground(at: u64, hwnd: u64) -> Self {
        Self {
            code: hwnd,
            ..Self::new(Kind::Foreground, at)
        }
    }

    /// The `hook.input` event data (built on the forwarder thread, never in a callback).
    pub fn to_json(&self) -> Value {
        let mut data = json!({
            "kind": self.kind.name(),
            "at": self.at,
            "flags": self.flags,
            "code": self.code,
            "down": self.down,
        });
        let detail = match self.detail {
            Detail::None => None,
            Detail::Reinstalled => Some("hook re-installed".to_owned()),
            Detail::SessionChange(code) => Some(format!("session change {code}")),
            Detail::Dropped => Some("hook events dropped".to_owned()),
        };
        if let Some(detail) = detail {
            data["detail"] = json!(detail);
        }
        data
    }
}

/// `SwallowPolicy`, as `hook.set_policy` sends it. Recording a shortcut (the settings page's recorder) only needs
/// `passthrough` here: routing the events to the recorder is Python's job.
#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Policy {
    #[serde(default)]
    pub binding: Option<Binding>,
    #[serde(default)]
    pub cancel: Option<Binding>,
    /// A toggled recording is running: the cancel key is ours.
    #[serde(default)]
    pub cancel_active: bool,
    /// The shortcut recorder is open: everything passes.
    #[serde(default)]
    pub passthrough: bool,
}

/// One low-level keyboard event, as the callback read it from `KBDLLHOOKSTRUCT` + `wParam`.
#[derive(Clone, Copy, Debug)]
pub struct KeyInput {
    pub vk: u32,
    pub scan: u32,
    /// `WM_KEYDOWN` or `WM_SYSKEYDOWN`.
    pub down: bool,
    pub extra: usize,
}

/// What a callback does with one event.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Step {
    /// Return 1 (the key never reaches anyone else) instead of calling the next hook.
    pub swallow: bool,
    /// Count it in `window.input_revision` (the user typed or clicked: no dictation joining).
    pub bump_revision: bool,
    pub event: Option<Raw>,
}

/// A set of virtual-key codes 0..=255 (`_swallowed`). Codes above 255 are never members.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
struct VkSet([u64; 4]);

impl VkSet {
    fn slot(code: u32) -> Option<(usize, u64)> {
        let code = usize::try_from(code).ok().filter(|&c| c < 256)?;
        Some((code / 64, 1u64 << (code % 64)))
    }

    fn contains(&self, code: u32) -> bool {
        Self::slot(code).is_some_and(|(word, bit)| self.0[word] & bit != 0)
    }

    fn insert(&mut self, code: u32) {
        if let Some((word, bit)) = Self::slot(code) {
            self.0[word] |= bit;
        }
    }

    fn remove(&mut self, code: u32) {
        if let Some((word, bit)) = Self::slot(code) {
            self.0[word] &= !bit;
        }
    }

    fn clear(&mut self) {
        self.0 = [0; 4];
    }
}

/// Modifier tracking and the swallow memo of one hook.
#[derive(Clone, Debug, Default)]
pub struct Tracker {
    down: ModifierSet,
    /// When each modifier slot went down (for the settle time of `drop_stale`).
    down_at: [u64; 8],
    /// Keys whose down was swallowed: their repeats and their up are swallowed too.
    swallowed: VkSet,
}

impl Tracker {
    /// The modifier bitset of the held modifiers.
    pub fn flags(&self) -> u32 {
        self.down.flags()
    }

    /// `_keyboard_proc` for an `HC_ACTION` event.
    pub fn key(&mut self, policy: &Policy, input: KeyInput, now: u64) -> Step {
        let pass = Step::default();
        if input.extra == VOICE_MARKER {
            return pass; // ours: pass, never feed back
        }
        if input.extra == AGENT_MARKER {
            // The desktop-control tools typing: not the user's shortcut, but the text changed.
            return Step {
                bump_revision: input.down,
                ..pass
            };
        }
        if input.vk == vk::LCONTROL && input.scan & 0x200 != 0 {
            return pass; // AltGr's fake LCtrl
        }
        let code = generic_to_left(input.vk);
        if let Some(slot) = modifier_slot(code) {
            let before = self.down.flags();
            if input.down {
                if !self.down.contains(slot) {
                    self.down_at[slot] = now;
                }
                self.down.insert(slot);
            } else {
                self.down.remove(slot);
            }
            let flags = self.down.flags();
            // Modifier auto-repeat changes nothing and sends nothing. Modifiers are never swallowed.
            let event = (flags != before).then(|| Raw::flags(now, flags));
            return Step { event, ..pass };
        }
        let flags = self.down.flags();
        let swallow = self.decide_swallow(policy, code, input.down, flags);
        Step {
            swallow,
            bump_revision: !swallow && input.down,
            event: Some(Raw::key(now, flags, code, input.down)),
        }
    }

    /// `_decide_swallow`.
    fn decide_swallow(&mut self, policy: &Policy, code: u32, down: bool, flags: u32) -> bool {
        if policy.passthrough {
            return false;
        }
        if !down {
            let was = self.swallowed.contains(code);
            self.swallowed.remove(code);
            return was;
        }
        if self.swallowed.contains(code) {
            return true; // auto-repeat of a swallowed press
        }
        let mut take = policy
            .binding
            .is_some_and(|b| b.key == Some(code) && b.exact_modifiers(flags));
        if !take && policy.cancel_active {
            take = policy.cancel.is_some_and(|c| c.matches_key_press(code, flags));
        }
        if take {
            self.swallowed.insert(code);
        }
        take
    }

    /// `_mouse_proc_fn` for an `HC_ACTION` event (`button_down`: L/R/M/X button down).
    pub fn mouse(extra: usize, button_down: bool, now: u64) -> Step {
        if !button_down || extra == VOICE_MARKER {
            return Step::default();
        }
        if extra == AGENT_MARKER {
            // The desktop-control tools clicking: input, but no gesture input.
            return Step {
                bump_revision: true,
                ..Step::default()
            };
        }
        Step {
            bump_revision: true,
            event: Some(Raw::new(Kind::Mouse, now)),
            ..Step::default()
        }
    }

    /// `_reset_tracking`: forget held modifiers and swallowed keys (key-ups lost across the secure desktop).
    pub fn reset(&mut self) {
        self.down = ModifierSet::default();
        self.swallowed.clear();
    }

    /// `drop_stale_modifiers`: forget tracked modifiers that are physically up and were tracked for at least
    /// `settle_ns` (the async key state is updated only after the hook chain ran). Returns the new flags if changed.
    pub fn drop_stale(&mut self, now: u64, settle_ns: u64, physically_down: impl Fn(u32) -> bool) -> Option<u32> {
        let mut changed = false;
        for (slot, &(code, _, _)) in super::binding::MODIFIER_KEYS.iter().enumerate() {
            if self.down.contains(slot) && now.saturating_sub(self.down_at[slot]) >= settle_ns && !physically_down(code)
            {
                self.down.remove(slot);
                self.swallowed.remove(code);
                changed = true;
            }
        }
        changed.then(|| self.down.flags())
    }
}

#[cfg(test)]
mod tests {
    use super::super::binding::flags as f;
    use super::*;
    use serde_json::json;

    const A: u32 = 0x41;
    const F24: u32 = vk::F24;

    fn key(code: u32, down: bool) -> KeyInput {
        KeyInput {
            vk: code,
            scan: 0,
            down,
            extra: 0,
        }
    }

    fn policy(value: serde_json::Value) -> Policy {
        serde_json::from_value(value).unwrap()
    }

    fn press(t: &mut Tracker, p: &Policy, code: u32, down: bool) -> Step {
        t.key(p, key(code, down), 7)
    }

    #[test]
    fn modifiers_send_flags_once_per_change_and_never_swallow() {
        let (mut t, p) = (Tracker::default(), Policy::default());
        let s = press(&mut t, &p, vk::LCONTROL, true);
        assert_eq!(s.event, Some(Raw::flags(7, f::CONTROL | f::LEFT_CONTROL)));
        assert!(!s.swallow && !s.bump_revision);
        assert_eq!(press(&mut t, &p, vk::LCONTROL, true).event, None); // auto-repeat
        let s = press(&mut t, &p, vk::RWIN, true);
        assert_eq!(
            s.event.unwrap().flags,
            f::CONTROL | f::LEFT_CONTROL | f::WIN | f::RIGHT_WIN
        );
        press(&mut t, &p, vk::LCONTROL, false);
        assert_eq!(press(&mut t, &p, vk::RWIN, false).event, Some(Raw::flags(7, 0)));
        assert_eq!(t.flags(), 0);
    }

    #[test]
    fn generic_modifier_codes_count_as_the_left_key() {
        let (mut t, p) = (Tracker::default(), Policy::default());
        press(&mut t, &p, vk::SHIFT, true);
        assert_eq!(t.flags(), f::SHIFT | f::LEFT_SHIFT);
        press(&mut t, &p, vk::LSHIFT, false);
        assert_eq!(t.flags(), 0);
    }

    #[test]
    fn altgr_fake_left_control_is_ignored() {
        let (mut t, p) = (Tracker::default(), Policy::default());
        let fake = KeyInput {
            vk: vk::LCONTROL,
            scan: 0x21D,
            down: true,
            extra: 0,
        };
        assert_eq!(t.key(&p, fake, 1), Step::default());
        assert_eq!(t.flags(), 0);
        let s = press(&mut t, &p, vk::RMENU, true);
        assert_eq!(s.event.unwrap().flags, f::ALT | f::RIGHT_ALT);
    }

    #[test]
    fn plain_keys_pass_with_the_held_flags_and_bump_the_revision_on_down() {
        let (mut t, p) = (Tracker::default(), Policy::default());
        press(&mut t, &p, vk::LSHIFT, true);
        let s = press(&mut t, &p, A, true);
        assert_eq!(
            s,
            Step {
                swallow: false,
                bump_revision: true,
                event: Some(Raw::key(7, f::SHIFT | f::LEFT_SHIFT, A, true))
            }
        );
        let up = press(&mut t, &p, A, false);
        assert!(!up.swallow && !up.bump_revision && up.event.is_some());
    }

    #[test]
    fn the_binding_key_is_swallowed_with_its_repeats_and_its_up() {
        let (mut t, p) = (Tracker::default(), policy(json!({"binding": {"key": F24}})));
        let down = press(&mut t, &p, F24, true);
        assert!(down.swallow && !down.bump_revision);
        assert_eq!(down.event, Some(Raw::key(7, 0, F24, true))); // still reported to the gesture machine
        assert!(press(&mut t, &p, F24, true).swallow); // repeat
        assert!(press(&mut t, &p, F24, false).swallow); // up of a swallowed down
        assert!(!press(&mut t, &p, F24, false).swallow); // a second up is not ours any more
    }

    #[test]
    fn the_binding_needs_exact_modifiers() {
        let p = policy(json!({"binding": {"key": vk::SPACE, "control": "either"}}));
        let mut t = Tracker::default();
        assert!(!press(&mut t, &p, vk::SPACE, true).swallow); // no Ctrl
        press(&mut t, &p, vk::SPACE, false);
        press(&mut t, &p, vk::RCONTROL, true);
        assert!(press(&mut t, &p, vk::SPACE, true).swallow);
        // Ctrl released before Space: the up is still swallowed (memo per key).
        press(&mut t, &p, vk::RCONTROL, false);
        assert!(press(&mut t, &p, vk::SPACE, false).swallow);
        press(&mut t, &p, vk::RCONTROL, true);
        press(&mut t, &p, vk::LSHIFT, true);
        assert!(!press(&mut t, &p, vk::SPACE, true).swallow); // extra modifier
    }

    #[test]
    fn a_modifier_only_binding_never_swallows_keys() {
        let p = policy(json!({"binding": {"control": "either", "win": "either"}}));
        let mut t = Tracker::default();
        press(&mut t, &p, vk::LCONTROL, true);
        let s = press(&mut t, &p, vk::LWIN, true);
        assert!(!s.swallow);
        assert!(!press(&mut t, &p, A, true).swallow);
    }

    #[test]
    fn the_cancel_key_is_ours_only_while_cancel_is_active() {
        let idle = policy(json!({"binding": {"key": F24}, "cancel": {"key": vk::ESCAPE}}));
        let active = policy(json!({"binding": {"key": F24}, "cancel": {"key": vk::ESCAPE}, "cancel_active": true}));
        let mut t = Tracker::default();
        let s = press(&mut t, &idle, vk::ESCAPE, true);
        assert!(!s.swallow && s.bump_revision);
        press(&mut t, &idle, vk::ESCAPE, false);
        assert!(press(&mut t, &active, vk::ESCAPE, true).swallow);
        // The policy goes idle while Esc is held: its up is still swallowed.
        assert!(press(&mut t, &idle, vk::ESCAPE, false).swallow);
        // Cancel needs exact modifiers too (Ctrl+Esc is Start's).
        press(&mut t, &active, vk::LCONTROL, true);
        assert!(!press(&mut t, &active, vk::ESCAPE, true).swallow);
    }

    #[test]
    fn passthrough_lets_everything_through_and_skips_the_memo() {
        let normal = policy(json!({"binding": {"key": F24}}));
        let recorder = policy(json!({"binding": {"key": F24}, "passthrough": true}));
        let mut t = Tracker::default();
        let s = press(&mut t, &recorder, F24, true);
        assert!(!s.swallow && s.bump_revision);
        assert!(!press(&mut t, &recorder, F24, false).swallow);
        // As in hook.py: a key swallowed before the recorder opened keeps its memo while passthrough is on.
        assert!(press(&mut t, &normal, F24, true).swallow);
        assert!(!press(&mut t, &recorder, F24, false).swallow);
        assert!(press(&mut t, &normal, F24, false).swallow);
    }

    #[test]
    fn our_injected_keys_pass_untouched_and_agent_keys_only_bump_the_revision() {
        let p = policy(json!({"binding": {"key": F24}}));
        let mut t = Tracker::default();
        for extra in [VOICE_MARKER, AGENT_MARKER] {
            for code in [vk::LCONTROL, vk::LWIN, A, F24] {
                for down in [true, false] {
                    let s = t.key(
                        &p,
                        KeyInput {
                            vk: code,
                            scan: 0,
                            down,
                            extra,
                        },
                        1,
                    );
                    assert!(!s.swallow && s.event.is_none(), "{extra:#x} {code:#x}");
                    assert_eq!(s.bump_revision, extra == AGENT_MARKER && down);
                }
            }
        }
        assert_eq!(t.flags(), 0);
        // The user's own key still reaches the gesture machine.
        assert_eq!(press(&mut t, &p, A, true).event.map(|e| e.kind), Some(Kind::Key));
    }

    #[test]
    fn mouse_button_downs_are_gesture_input_unless_injected() {
        assert_eq!(Tracker::mouse(0, false, 5), Step::default());
        assert_eq!(
            Tracker::mouse(0, true, 5),
            Step {
                swallow: false,
                bump_revision: true,
                event: Some(Raw::new(Kind::Mouse, 5))
            }
        );
        assert_eq!(Tracker::mouse(VOICE_MARKER, true, 5), Step::default());
        let agent = Tracker::mouse(AGENT_MARKER, true, 5);
        assert!(agent.bump_revision && agent.event.is_none());
    }

    #[test]
    fn reset_forgets_modifiers_and_the_swallow_memo() {
        let p = policy(json!({"binding": {"key": F24}}));
        let mut t = Tracker::default();
        press(&mut t, &p, vk::LSHIFT, true);
        press(&mut t, &p, F24, true);
        t.reset();
        assert_eq!(t.flags(), 0);
        assert!(!press(&mut t, &p, F24, false).swallow);
    }

    #[test]
    fn drop_stale_forgets_only_settled_modifiers_that_are_physically_up() {
        let p = Policy::default();
        let mut t = Tracker::default();
        t.key(&p, key(vk::LCONTROL, true), 1_000);
        t.key(&p, key(vk::LWIN, true), 1_000);
        t.key(&p, key(vk::LSHIFT, true), 1_200);
        let held = |code| code == vk::LWIN; // Win is still physically held
        assert_eq!(t.drop_stale(1_100, 250, held), None); // nothing settled yet
        // Ctrl settled and up -> dropped; Win held -> kept; Shift not settled -> kept.
        assert_eq!(
            t.drop_stale(1_300, 250, held),
            Some(f::WIN | f::LEFT_WIN | f::SHIFT | f::LEFT_SHIFT)
        );
        assert_eq!(t.drop_stale(1_300, 250, held), None);
        assert_eq!(t.drop_stale(1_500, 250, held), Some(f::WIN | f::LEFT_WIN));
        // A modifier that is held keeps its first down time across auto-repeats.
        t.key(&p, key(vk::LWIN, true), 9_999);
        assert_eq!(t.drop_stale(1_500, 250, |_| false), Some(0));
    }

    #[test]
    fn drop_stale_clears_a_modifier_from_the_swallow_memo() {
        let p = policy(json!({"binding": {"key": vk::LCONTROL}})); // a modifier as the key: never swallowed anyway
        let mut t = Tracker::default();
        t.key(&p, key(vk::LCONTROL, true), 0);
        assert_eq!(t.drop_stale(1_000, 10, |_| false), Some(0));
    }

    #[test]
    fn the_event_json_has_raw_inputs_fields() {
        let key = Raw::key(12, f::SHIFT, A, true).to_json();
        assert_eq!(
            key,
            json!({"kind": "key", "at": 12, "flags": f::SHIFT, "code": A, "down": true})
        );
        let tap = Raw::tap_disabled(3, Detail::SessionChange(7)).to_json();
        assert_eq!(tap["kind"], "tapDisabled");
        assert_eq!(tap["detail"], "session change 7");
        assert_eq!(
            Raw::tap_disabled(3, Detail::Reinstalled).to_json()["detail"],
            "hook re-installed"
        );
        assert_eq!(Raw::foreground(4, 0xABCD).to_json()["code"], 0xABCD);
        assert_eq!(Raw::new(Kind::Mouse, 5).to_json()["kind"], "mouse");
    }

    #[test]
    fn vk_set_ignores_codes_above_255() {
        let mut s = VkSet::default();
        s.insert(300);
        assert!(!s.contains(300) && s == VkSet::default());
        s.insert(255);
        s.insert(0);
        assert!(s.contains(255) && s.contains(0) && !s.contains(1));
    }

    #[test]
    fn the_policy_wire_form_is_strict() {
        assert_eq!(policy(json!({})), Policy::default());
        assert!(serde_json::from_value::<Policy>(json!({"recorder": true})).is_err());
        assert!(serde_json::from_value::<Policy>(json!({"binding": {"key": 999}})).is_err());
        assert!(serde_json::from_value::<Policy>(json!({"passthrough": "yes"})).is_err());
    }
}
