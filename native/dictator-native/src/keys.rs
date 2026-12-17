//! Key chords and text as key events, with no Windows calls, so the rules are unit-tested everywhere.
//!
//! Ports of `dictator.winctl.uia` (`parse_chord`, `text_batches`) and `dictator.dictation.paste_rules`
//! (`typing_chunks`); the test cases are the same ones the Python tests use.

pub const VK_SHIFT: u16 = 0x10;
pub const VK_CONTROL: u16 = 0x11;
pub const VK_MENU: u16 = 0x12;
pub const VK_RETURN: u16 = 0x0D;
pub const VK_LWIN: u16 = 0x5B;

/// Longest chord Python sends (`ctrl+shift+alt+x`).
const MAX_CHORD_KEYS: usize = 4;

/// One keyboard event for `SendInput`.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct KeyEvent {
    /// Virtual key, or 0 for a Unicode event.
    pub vk: u16,
    /// A UTF-16 unit for a Unicode event, else 0.
    pub scan: u16,
    pub unicode: bool,
    pub extended: bool,
    pub up: bool,
}

impl KeyEvent {
    fn vk(vk: u16, up: bool) -> Self {
        Self {
            vk,
            scan: 0,
            unicode: false,
            extended: is_extended(vk),
            up,
        }
    }

    fn unit(unit: u16, up: bool) -> Self {
        Self {
            vk: 0,
            scan: unit,
            unicode: true,
            extended: false,
            up,
        }
    }
}

/// Keys whose hardware scan code carries the E0 prefix (Insert, Delete, navigation, arrows, Apps).
fn is_extended(vk: u16) -> bool {
    matches!(vk, 0x21..=0x28 | 0x2C..=0x2E | 0x5D)
}

fn named_key(name: &str) -> Option<u16> {
    Some(match name {
        "ctrl" | "control" => VK_CONTROL,
        "shift" => VK_SHIFT,
        "alt" => VK_MENU,
        "win" | "cmd" => VK_LWIN,
        "enter" | "return" => VK_RETURN,
        "tab" => 0x09,
        "esc" | "escape" => 0x1B,
        "space" => 0x20,
        "backspace" => 0x08,
        "delete" | "del" => 0x2E,
        "insert" => 0x2D,
        "home" => 0x24,
        "end" => 0x23,
        "pageup" => 0x21,
        "pagedown" => 0x22,
        "up" => 0x26,
        "down" => 0x28,
        "left" => 0x25,
        "right" => 0x27,
        "apps" | "menu" => 0x5D,
        "printscreen" => 0x2C,
        "plus" | "equals" => 0xBB, // VK_OEM_PLUS: the =/+ key (`uia.py` _VK)
        "minus" => 0xBD,           // VK_OEM_MINUS
        _ => return function_key(name),
    })
}

fn function_key(name: &str) -> Option<u16> {
    let n: u16 = name.strip_prefix('f')?.parse().ok()?;
    (1..=24).contains(&n).then(|| 0x6F + n)
}

fn is_modifier(vk: u16) -> bool {
    matches!(vk, VK_CONTROL | VK_SHIFT | VK_MENU | VK_LWIN)
}

/// `"ctrl+shift+s"` -> virtual keys, modifiers first and one key last. Refuses what Python refuses: Windows-key
/// chords and the chords that reach the secure desktop or open Start / Task Manager. (Policy stays in Python; this
/// is the same check again, so a helper that is asked directly cannot be talked into them.)
pub fn parse_chord(chord: &str) -> Result<Vec<u16>, String> {
    let lowered = chord.to_lowercase().replace(' ', "");
    let parts: Vec<&str> = lowered.split('+').collect();
    if parts.iter().any(|p| p.is_empty()) || parts.len() > MAX_CHORD_KEYS {
        return Err("a key chord looks like ctrl+s, alt+f4, enter or shift+tab".into());
    }
    let mut codes = Vec::with_capacity(parts.len());
    for part in parts {
        if let Some(vk) = named_key(part) {
            codes.push(vk);
            continue;
        }
        let mut chars = part.chars();
        match (chars.next(), chars.next()) {
            (Some(c), None) if c.is_ascii_alphanumeric() => codes.push(u16::from(c.to_ascii_uppercase() as u8)),
            _ => return Err(format!("unknown key {part}")),
        }
    }
    let (last, init) = codes.split_last().expect("at least one part");
    if init.iter().any(|c| !is_modifier(*c)) || (!init.is_empty() && is_modifier(*last)) {
        return Err("put modifiers first and one key last, e.g. ctrl+shift+s".into());
    }
    if codes.contains(&VK_LWIN) {
        return Err("Windows-key chords (win+r, win+x, win+e...) aren't sent by Dictator".into());
    }
    if forbidden(&codes) {
        return Err("that key chord isn't sent by Dictator".into());
    }
    Ok(codes)
}

fn forbidden(codes: &[u16]) -> bool {
    let only = |set: &[u16]| codes.len() == set.len() && set.iter().all(|vk| codes.contains(vk));
    only(&[VK_CONTROL, VK_MENU, 0x2E]) || only(&[VK_CONTROL, 0x1B]) || only(&[VK_CONTROL, VK_SHIFT, 0x1B])
}

/// Modifiers down in order, the key, then everything up in reverse.
pub fn chord_events(codes: &[u16]) -> Vec<KeyEvent> {
    let mut events: Vec<KeyEvent> = codes.iter().map(|vk| KeyEvent::vk(*vk, false)).collect();
    events.extend(codes.iter().rev().map(|vk| KeyEvent::vk(*vk, true)));
    events
}

/// How text becomes batches. `Agent` is winctl's typing (up to 200 events per `SendInput`, a line break is Enter);
/// `Voice` is dictation's (up to 20 UTF-16 units per batch, a line break is Shift+Enter in a batch of its own, a
/// lone `\r` is a line break too).
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum TextStyle {
    Agent,
    Voice,
}

const AGENT_BATCH_EVENTS: usize = 200;
const VOICE_BATCH_EVENTS: usize = 40; // 20 UTF-16 units, two events each

/// Unicode key events for `text`, in batches that never split a character (a surrogate pair's four events stay
/// together). Empty batches are never returned.
pub fn text_batches(text: &str, style: TextStyle) -> Vec<Vec<KeyEvent>> {
    text_batches_limited(
        text,
        style,
        match style {
            TextStyle::Agent => AGENT_BATCH_EVENTS,
            TextStyle::Voice => VOICE_BATCH_EVENTS,
        },
    )
}

pub fn text_batches_limited(text: &str, style: TextStyle, limit: usize) -> Vec<Vec<KeyEvent>> {
    let normalized = match style {
        TextStyle::Agent => text.replace("\r\n", "\n"),
        TextStyle::Voice => text.replace("\r\n", "\n").replace('\r', "\n"),
    };
    let mut batches: Vec<Vec<KeyEvent>> = vec![Vec::new()];
    for ch in normalized.chars() {
        if ch == '\n' {
            match style {
                TextStyle::Agent => push_group(&mut batches, line_break(style), limit),
                TextStyle::Voice => {
                    batches.push(line_break(style));
                    batches.push(Vec::new());
                }
            }
            continue;
        }
        let mut units = [0u16; 2];
        let group: Vec<KeyEvent> = ch
            .encode_utf16(&mut units)
            .iter()
            .flat_map(|u| [KeyEvent::unit(*u, false), KeyEvent::unit(*u, true)])
            .collect();
        push_group(&mut batches, group, limit);
    }
    batches.retain(|b| !b.is_empty());
    batches
}

fn push_group(batches: &mut Vec<Vec<KeyEvent>>, group: Vec<KeyEvent>, limit: usize) {
    let last = batches.last_mut().expect("always one batch");
    if !last.is_empty() && last.len() + group.len() > limit {
        batches.push(group);
    } else {
        last.extend(group);
    }
}

fn line_break(style: TextStyle) -> Vec<KeyEvent> {
    match style {
        TextStyle::Agent => vec![KeyEvent::vk(VK_RETURN, false), KeyEvent::vk(VK_RETURN, true)],
        TextStyle::Voice => vec![
            KeyEvent::vk(VK_SHIFT, false),
            KeyEvent::vk(VK_RETURN, false),
            KeyEvent::vk(VK_RETURN, true),
            KeyEvent::vk(VK_SHIFT, true),
        ],
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chords_parse_like_python() {
        assert_eq!(parse_chord("ctrl+s").unwrap(), vec![0x11, 0x53]);
        assert_eq!(parse_chord("alt+f4").unwrap(), vec![0x12, 0x73]);
        assert_eq!(parse_chord("Ctrl + Shift + S").unwrap(), vec![0x11, 0x10, 0x53]);
        assert_eq!(parse_chord("enter").unwrap(), vec![0x0D]);
        assert_eq!(parse_chord("f24").unwrap(), vec![0x87]);
        assert_eq!(parse_chord("5").unwrap(), vec![0x35]);
        assert_eq!(parse_chord("ctrl+plus").unwrap(), vec![0x11, 0xBB]);
        assert_eq!(parse_chord("ctrl+equals").unwrap(), vec![0x11, 0xBB]);
        assert_eq!(parse_chord("ctrl+minus").unwrap(), vec![0x11, 0xBD]);
    }

    #[test]
    fn windows_key_and_launcher_chords_are_refused() {
        for chord in [
            "win+r",
            "win+x",
            "win",
            "win+e",
            "win+1",
            "ctrl+win+d",
            "cmd+r",
            "ctrl+esc",
            "ctrl+shift+esc",
            "ctrl+alt+delete",
        ] {
            assert!(parse_chord(chord).is_err(), "{chord} must be refused");
        }
    }

    #[test]
    fn malformed_chords_are_refused() {
        for chord in [
            "",
            "+",
            "ctrl+",
            "+s",
            "ctrl+shift+alt+x+y",
            "s+ctrl",
            "ctrl+shift",
            "f25",
            "f0",
            "ab",
            "ctrl+ß",
            "ctrl+s+d",
        ] {
            assert!(parse_chord(chord).is_err(), "{chord:?} must be refused");
        }
    }

    #[test]
    fn chord_events_press_in_order_and_release_in_reverse() {
        let events = chord_events(&parse_chord("ctrl+shift+s").unwrap());
        let seq: Vec<(u16, bool)> = events.iter().map(|e| (e.vk, e.up)).collect();
        assert_eq!(
            seq,
            vec![
                (0x11, false),
                (0x10, false),
                (0x53, false),
                (0x53, true),
                (0x10, true),
                (0x11, true)
            ]
        );
    }

    #[test]
    fn navigation_keys_are_extended() {
        let events = chord_events(&parse_chord("shift+insert").unwrap());
        assert!(events.iter().filter(|e| e.vk == 0x2D).all(|e| e.extended));
        assert!(events.iter().filter(|e| e.vk == 0x10).all(|e| !e.extended));
    }

    #[test]
    fn agent_batches_never_split_a_character() {
        let text = format!("{}\n{}", "a😀".repeat(30), "b".repeat(7));
        let batches = text_batches_limited(&text, TextStyle::Agent, 10);
        assert!(batches.iter().all(|b| b.len() <= 10));
        let total: usize = batches.iter().map(Vec::len).sum();
        assert_eq!(total, 30 * (2 + 4) + 2 + 7 * 2);
        for batch in &batches {
            // no batch starts with a low surrogate
            assert!(!(0xDC00..=0xDFFF).contains(&batch[0].scan));
        }
    }

    #[test]
    fn agent_line_break_is_enter_and_crlf_is_one_break() {
        let batches = text_batches("a\r\nb", TextStyle::Agent);
        let flat: Vec<&KeyEvent> = batches.iter().flatten().collect();
        assert_eq!(flat.iter().filter(|e| e.vk == VK_RETURN).count(), 2);
        assert!(flat.iter().all(|e| e.vk == 0 || e.vk == VK_RETURN));
    }

    #[test]
    fn voice_text_is_twenty_units_per_batch_without_splitting_pairs() {
        let text = format!("{}😀{}", "a".repeat(19), "b".repeat(3));
        let batches = text_batches(&text, TextStyle::Voice);
        let units: Vec<usize> = batches.iter().map(|b| b.len() / 2).collect();
        assert_eq!(units, vec![19, 5]);
        assert_eq!(batches[1][0].scan, 0xD83D);
        assert_eq!(batches[1][2].scan, 0xDE00);
        assert!(
            text_batches(&"x".repeat(45), TextStyle::Voice)
                .iter()
                .all(|b| b.len() / 2 <= 20)
        );
    }

    #[test]
    fn voice_line_breaks_are_shift_enter_in_their_own_batch() {
        let batches = text_batches("one\r\ntwo\nthree\rfour", TextStyle::Voice);
        let kinds: Vec<&str> = batches
            .iter()
            .map(|b| if b[0].unicode { "text" } else { "newline" })
            .collect();
        assert_eq!(kinds, ["text", "newline", "text", "newline", "text", "newline", "text"]);
        let newline = &text_batches("\n", TextStyle::Voice);
        assert_eq!(newline.len(), 1);
        let seq: Vec<(u16, bool)> = newline[0].iter().map(|e| (e.vk, e.up)).collect();
        assert_eq!(seq, vec![(0x10, false), (0x0D, false), (0x0D, true), (0x10, true)]);
    }

    #[test]
    fn empty_text_has_no_batches() {
        assert!(text_batches("", TextStyle::Agent).is_empty());
        assert!(text_batches("", TextStyle::Voice).is_empty());
    }
}
