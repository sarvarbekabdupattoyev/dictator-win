//! Modifier flags and shortcut bindings: the parts of `dictation/shortcut.py` the hook needs to decide swallowing
//! (`Flags`, `MODIFIER_KEYS`, `GENERIC_MODIFIERS`, `ShortcutModifiers.from_flags/holds_exactly`,
//! `ShortcutBinding.exact_modifiers/matches_key_press`). Pure: no Windows calls.

use serde::Deserialize;

/// The modifier bitset the gesture machine works with (`shortcut.Flags`): one general bit per modifier plus one bit
/// per physical side, like macOS `CGEventFlags`.
pub mod flags {
    pub const SHIFT: u32 = 1 << 17;
    pub const CONTROL: u32 = 1 << 18;
    pub const ALT: u32 = 1 << 19;
    pub const WIN: u32 = 1 << 20;
    pub const LEFT_CONTROL: u32 = 0x1;
    pub const LEFT_SHIFT: u32 = 0x2;
    pub const RIGHT_SHIFT: u32 = 0x4;
    pub const LEFT_WIN: u32 = 0x8;
    pub const RIGHT_WIN: u32 = 0x10;
    pub const LEFT_ALT: u32 = 0x20;
    pub const RIGHT_ALT: u32 = 0x40;
    pub const RIGHT_CONTROL: u32 = 0x2000;
}

pub mod vk {
    pub const SHIFT: u32 = 0x10;
    pub const CONTROL: u32 = 0x11;
    pub const MENU: u32 = 0x12;
    pub const ESCAPE: u32 = 0x1B;
    pub const SPACE: u32 = 0x20;
    pub const LWIN: u32 = 0x5B;
    pub const RWIN: u32 = 0x5C;
    pub const F24: u32 = 0x87;
    pub const LSHIFT: u32 = 0xA0;
    pub const RSHIFT: u32 = 0xA1;
    pub const LCONTROL: u32 = 0xA2;
    pub const RCONTROL: u32 = 0xA3;
    pub const LMENU: u32 = 0xA4;
    pub const RMENU: u32 = 0xA5;
}

/// The eight modifier keys, in slot order (a slot is a bit of [`ModifierSet`]): (vk, general flag, side flag).
pub const MODIFIER_KEYS: [(u32, u32, u32); 8] = [
    (vk::LSHIFT, flags::SHIFT, flags::LEFT_SHIFT),
    (vk::RSHIFT, flags::SHIFT, flags::RIGHT_SHIFT),
    (vk::LCONTROL, flags::CONTROL, flags::LEFT_CONTROL),
    (vk::RCONTROL, flags::CONTROL, flags::RIGHT_CONTROL),
    (vk::LMENU, flags::ALT, flags::LEFT_ALT),
    (vk::RMENU, flags::ALT, flags::RIGHT_ALT),
    (vk::LWIN, flags::WIN, flags::LEFT_WIN),
    (vk::RWIN, flags::WIN, flags::RIGHT_WIN),
];

/// Generic codes some injected events use, mapped to the left side (`GENERIC_MODIFIERS`).
pub fn generic_to_left(code: u32) -> u32 {
    match code {
        vk::SHIFT => vk::LSHIFT,
        vk::CONTROL => vk::LCONTROL,
        vk::MENU => vk::LMENU,
        other => other,
    }
}

/// The slot of a (sided) modifier vk, or None for any other key.
pub fn modifier_slot(code: u32) -> Option<usize> {
    MODIFIER_KEYS.iter().position(|&(k, _, _)| k == code)
}

/// Held modifiers, one bit per [`MODIFIER_KEYS`] slot.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct ModifierSet(pub u8);

impl ModifierSet {
    pub fn contains(self, slot: usize) -> bool {
        self.0 & (1 << slot) != 0
    }

    pub fn insert(&mut self, slot: usize) {
        self.0 |= 1 << slot;
    }

    pub fn remove(&mut self, slot: usize) {
        self.0 &= !(1 << slot);
    }

    pub fn is_empty(self) -> bool {
        self.0 == 0
    }

    /// `flags_for_keys`: the bitset of the held modifiers, sides kept.
    pub fn flags(self) -> u32 {
        MODIFIER_KEYS
            .iter()
            .enumerate()
            .filter(|&(slot, _)| self.contains(slot))
            .fold(0, |acc, (_, &(_, general, side))| acc | general | side)
    }
}

/// Which side(s) of a modifier (`shortcut.Side`); a missing modifier is `None` around it.
#[derive(Clone, Copy, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum Side {
    Left,
    Right,
    Either,
    Both,
}

/// `shortcut._side`: the side a flags bitset holds for one modifier.
fn side_of(flags: u32, general: u32, left: u32, right: u32) -> Option<Side> {
    match (flags & left != 0, flags & right != 0) {
        (true, false) => Some(Side::Left),
        (false, true) => Some(Side::Right),
        (true, true) => Some(Side::Both),
        (false, false) => (flags & general != 0).then_some(Side::Either),
    }
}

/// `shortcut._exact`: the held side satisfies the required one exactly.
fn exact(held: Option<Side>, required: Option<Side>) -> bool {
    match (held, required) {
        (None, None) => true,
        (Some(_), Some(Side::Either)) => true,
        (Some(h), Some(r)) => h == r,
        _ => false,
    }
}

/// `ShortcutModifiers`: control, alt, shift, win.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Modifiers {
    pub control: Option<Side>,
    pub alt: Option<Side>,
    pub shift: Option<Side>,
    pub win: Option<Side>,
}

impl Modifiers {
    pub fn from_flags(f: u32) -> Self {
        Self {
            control: side_of(f, flags::CONTROL, flags::LEFT_CONTROL, flags::RIGHT_CONTROL),
            alt: side_of(f, flags::ALT, flags::LEFT_ALT, flags::RIGHT_ALT),
            shift: side_of(f, flags::SHIFT, flags::LEFT_SHIFT, flags::RIGHT_SHIFT),
            win: side_of(f, flags::WIN, flags::LEFT_WIN, flags::RIGHT_WIN),
        }
    }

    fn sided(self) -> [Option<Side>; 4] {
        [self.control, self.alt, self.shift, self.win]
    }

    /// `holds_exactly`: every modifier is held exactly as `required` asks, and no other modifier is held.
    pub fn holds_exactly(self, required: Self) -> bool {
        self.sided().into_iter().zip(required.sided()).all(|(h, r)| exact(h, r))
    }
}

/// `ShortcutBinding` as the hook sees it. Wire form (in `hook.set_policy`):
/// `{"key": 135 | null, "control": "left"|"right"|"either"|"both"|null, "alt": ..., "shift": ..., "win": ...}`;
/// every field may be left out (= null). `key` is a virtual-key code 1..=255 (`ShortcutBinding.from_json` keeps
/// only 0 < code < 256).
#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Binding {
    #[serde(default, deserialize_with = "key_code")]
    pub key: Option<u32>,
    #[serde(default)]
    pub control: Option<Side>,
    #[serde(default)]
    pub alt: Option<Side>,
    #[serde(default)]
    pub shift: Option<Side>,
    #[serde(default)]
    pub win: Option<Side>,
}

fn key_code<'de, D: serde::Deserializer<'de>>(deserializer: D) -> Result<Option<u32>, D::Error> {
    let value = Option::<u32>::deserialize(deserializer)?;
    match value {
        Some(code) if !(1..=255).contains(&code) => {
            Err(serde::de::Error::custom("key must be a virtual-key code 1..=255"))
        }
        other => Ok(other),
    }
}

impl Binding {
    pub fn modifiers(self) -> Modifiers {
        Modifiers {
            control: self.control,
            alt: self.alt,
            shift: self.shift,
            win: self.win,
        }
    }

    /// `exact_modifiers`.
    pub fn exact_modifiers(self, flags: u32) -> bool {
        Modifiers::from_flags(flags).holds_exactly(self.modifiers())
    }

    /// `matches_key_press`.
    pub fn matches_key_press(self, code: u32, flags: u32) -> bool {
        self.key == Some(code) && self.exact_modifiers(flags)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn set(vks: &[u32]) -> ModifierSet {
        let mut s = ModifierSet::default();
        for &v in vks {
            s.insert(modifier_slot(generic_to_left(v)).unwrap());
        }
        s
    }

    #[test]
    fn flags_for_keys_keeps_sides() {
        assert_eq!(set(&[]).flags(), 0);
        assert_eq!(set(&[vk::LCONTROL]).flags(), flags::CONTROL | flags::LEFT_CONTROL);
        assert_eq!(set(&[vk::RCONTROL]).flags(), flags::CONTROL | flags::RIGHT_CONTROL);
        assert_eq!(
            set(&[vk::LCONTROL, vk::LWIN]).flags(),
            flags::CONTROL | flags::LEFT_CONTROL | flags::WIN | flags::LEFT_WIN
        );
        assert_eq!(set(&[vk::SHIFT]).flags(), flags::SHIFT | flags::LEFT_SHIFT); // generic -> left
        assert_eq!(
            set(&[vk::MENU, vk::RMENU]).flags(),
            flags::ALT | flags::LEFT_ALT | flags::RIGHT_ALT
        );
        assert_eq!(modifier_slot(0x41), None);
    }

    #[test]
    fn from_flags_reads_each_side() {
        let m = Modifiers::from_flags(set(&[vk::LCONTROL, vk::RCONTROL, vk::RSHIFT]).flags());
        assert_eq!(m.control, Some(Side::Both));
        assert_eq!(m.shift, Some(Side::Right));
        assert_eq!(m.alt, None);
        assert_eq!(Modifiers::from_flags(flags::WIN).win, Some(Side::Either)); // general bit only
    }

    fn binding(value: serde_json::Value) -> Binding {
        serde_json::from_value(value).unwrap()
    }

    #[test]
    fn exact_modifiers_follows_shortcut_py() {
        let ctrl_win = binding(json!({"control": "either", "win": "either"}));
        assert!(ctrl_win.exact_modifiers(set(&[vk::LCONTROL, vk::LWIN]).flags()));
        assert!(ctrl_win.exact_modifiers(set(&[vk::RCONTROL, vk::RWIN]).flags()));
        assert!(!ctrl_win.exact_modifiers(set(&[vk::LCONTROL]).flags()));
        assert!(!ctrl_win.exact_modifiers(set(&[vk::LCONTROL, vk::LWIN, vk::LSHIFT]).flags())); // extra modifier
        let right_ctrl = binding(json!({"control": "right"}));
        assert!(right_ctrl.exact_modifiers(set(&[vk::RCONTROL]).flags()));
        assert!(!right_ctrl.exact_modifiers(set(&[vk::LCONTROL]).flags()));
        assert!(!right_ctrl.exact_modifiers(set(&[vk::LCONTROL, vk::RCONTROL]).flags())); // both != right
        let both = binding(json!({"shift": "both"}));
        assert!(both.exact_modifiers(set(&[vk::LSHIFT, vk::RSHIFT]).flags()));
        assert!(!both.exact_modifiers(set(&[vk::LSHIFT]).flags()));
        let none = Binding::default();
        assert!(none.exact_modifiers(0));
        assert!(!none.exact_modifiers(set(&[vk::LSHIFT]).flags()));
    }

    #[test]
    fn matches_key_press_needs_the_key_and_exact_modifiers() {
        let esc = binding(json!({"key": vk::ESCAPE}));
        assert!(esc.matches_key_press(vk::ESCAPE, 0));
        assert!(!esc.matches_key_press(vk::ESCAPE, set(&[vk::LCONTROL]).flags()));
        assert!(!esc.matches_key_press(vk::SPACE, 0));
        let ctrl_space = binding(json!({"key": vk::SPACE, "control": "either"}));
        assert!(ctrl_space.matches_key_press(vk::SPACE, set(&[vk::RCONTROL]).flags()));
        assert!(!binding(json!({"control": "either"})).matches_key_press(vk::SPACE, flags::CONTROL));
    }

    #[test]
    fn the_wire_form_is_strict() {
        assert_eq!(binding(json!({})), Binding::default());
        assert_eq!(binding(json!({"key": null, "win": null})), Binding::default());
        for bad in [
            json!({"key": 0}),
            json!({"key": 256}),
            json!({"key": -1}),
            json!({"key": "A"}),
            json!({"control": "middle"}),
            json!({"control": true}),
            json!({"keyCode": 65}),
        ] {
            assert!(serde_json::from_value::<Binding>(bad.clone()).is_err(), "{bad}");
        }
    }
}
