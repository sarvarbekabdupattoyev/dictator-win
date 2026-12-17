//! Pure text helpers of the UI Automation commands: ports of `_short`, `_line` and the role names of
//! `winctl/uia.py`, so the helper's output is the Python driver's, character for character.

/// `_short`: one line, line breaks shown as ` ⏎ `, cut after `limit` characters (code points) with an ellipsis.
pub fn short(text: &str, limit: usize) -> String {
    let mut s = String::with_capacity(text.len().min(limit * 4 + 8));
    for ch in text.chars() {
        match ch {
            '\r' => s.push(' '),
            '\n' => s.push_str(" ⏎ "),
            c => s.push(c),
        }
    }
    if s.chars().count() <= limit {
        s
    } else {
        let mut cut: String = s.chars().take(limit).collect();
        cut.push('…');
        cut
    }
}

/// Python's `hex(n)`: lower case, no padding.
pub fn hex(value: u64) -> String {
    format!("{value:#x}")
}

/// `str(ControlTypeName).removesuffix("Control")` of the `uiautomation` package.
pub fn role_name(control_type: i32) -> &'static str {
    match control_type {
        50000 => "Button",
        50001 => "Calendar",
        50002 => "CheckBox",
        50003 => "ComboBox",
        50004 => "Edit",
        50005 => "Hyperlink",
        50006 => "Image",
        50007 => "ListItem",
        50008 => "List",
        50009 => "Menu",
        50010 => "MenuBar",
        50011 => "MenuItem",
        50012 => "ProgressBar",
        50013 => "RadioButton",
        50014 => "ScrollBar",
        50015 => "Slider",
        50016 => "Spinner",
        50017 => "StatusBar",
        50018 => "Tab",
        50019 => "TabItem",
        50020 => "Text",
        50021 => "ToolBar",
        50022 => "ToolTip",
        50023 => "Tree",
        50024 => "TreeItem",
        50025 => "Custom",
        50026 => "Group",
        50027 => "Thumb",
        50028 => "DataGrid",
        50029 => "DataItem",
        50030 => "Document",
        50031 => "SplitButton",
        50032 => "Window",
        50033 => "Pane",
        50034 => "Header",
        50035 => "HeaderItem",
        50036 => "Table",
        50037 => "TitleBar",
        50038 => "Separator",
        50039 => "SemanticZoom",
        50040 => "AppBar",
        _ => "Unknown",
    }
}

/// What the snapshot and find commands know about one element (`_info`).
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Info {
    pub role: &'static str,
    pub name: String,
    pub automation_id: String,
    pub class: String,
    pub patterns: Vec<&'static str>,
    pub states: Vec<&'static str>,
    pub value: String,
    pub rect: Vec<i64>,
    pub interactive: bool,
}

/// `_line`: one snapshot line.
pub fn line(reference: &str, info: &Info, compact: bool) -> String {
    let mut parts: Vec<String> = vec![reference.to_owned(), info.role.to_owned()];
    if !info.name.is_empty() {
        parts.push(format!("\"{}\"", short(&info.name, 100)));
    }
    if !info.value.is_empty() && info.value != info.name {
        parts.push(format!("value=\"{}\"", short(&info.value, 100)));
    }
    if !compact && !info.automation_id.is_empty() {
        parts.push(format!("id={}", short(&info.automation_id, 60)));
    }
    if !info.patterns.is_empty() {
        parts.push(format!("[{}]", info.patterns.join(",")));
    }
    if !info.states.is_empty() {
        parts.push(format!("{{{}}}", info.states.join(",")));
    }
    if !compact && !info.rect.is_empty() {
        let numbers: Vec<String> = info.rect.iter().map(i64::to_string).collect();
        parts.push(format!("({})", numbers.join(",")));
    }
    parts.join(" ")
}

/// Python's `int(text, 0)` for `--window`: `0x`/`0o`/`0b` prefixes or decimal, optional sign and surrounding spaces.
pub fn parse_int_auto(raw: &str) -> Option<i64> {
    let text = raw.trim().replace('_', "");
    let (negative, body) = match text.strip_prefix('-') {
        Some(rest) => (true, rest.to_owned()),
        None => (false, text.strip_prefix('+').unwrap_or(&text).to_owned()),
    };
    let lower = body.to_lowercase();
    let value = if let Some(h) = lower.strip_prefix("0x") {
        i64::from_str_radix(h, 16).ok()?
    } else if let Some(o) = lower.strip_prefix("0o") {
        i64::from_str_radix(o, 8).ok()?
    } else if let Some(b) = lower.strip_prefix("0b") {
        i64::from_str_radix(b, 2).ok()?
    } else if lower.len() > 1 && lower.starts_with('0') {
        return None; // Python refuses "010" with base 0
    } else {
        lower.parse::<i64>().ok()?
    };
    Some(if negative { -value } else { value })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn short_text_is_one_line_and_cut() {
        assert_eq!(short("a\r\nb", 10), "a  ⏎ b");
        assert_eq!(short("abcdef", 3), "abc…");
        assert_eq!(short("abc", 3), "abc");
        assert_eq!(short("ééé", 2), "éé…");
    }

    #[test]
    fn hex_is_python_style() {
        assert_eq!(hex(0), "0x0");
        assert_eq!(hex(0x1A2B), "0x1a2b");
    }

    #[test]
    fn lines_match_the_python_format() {
        let info = Info {
            role: "Edit",
            name: "Name".into(),
            automation_id: "txt".into(),
            patterns: vec!["value"],
            states: vec!["focused", "readonly"],
            value: "abc".into(),
            rect: vec![1, 2, 30, 4],
            ..Info::default()
        };
        assert_eq!(
            line("@s1:e2", &info, false),
            "@s1:e2 Edit \"Name\" value=\"abc\" id=txt [value] {focused,readonly} (1,2,30,4)"
        );
        assert_eq!(
            line("@s1:e2", &info, true),
            "@s1:e2 Edit \"Name\" value=\"abc\" [value] {focused,readonly}"
        );
        let same = Info {
            value: "Name".into(),
            ..info
        };
        assert!(!line("@s1:e2", &same, true).contains("value="));
    }

    #[test]
    fn python_int_base_zero() {
        assert_eq!(parse_int_auto("0x10"), Some(16));
        assert_eq!(parse_int_auto(" 42 "), Some(42));
        assert_eq!(parse_int_auto("0"), Some(0));
        assert_eq!(parse_int_auto("010"), None);
        assert_eq!(parse_int_auto("abc"), None);
        assert_eq!(parse_int_auto("0b11"), Some(3));
    }

    #[test]
    fn role_names_cover_the_control_types() {
        assert_eq!(role_name(50000), "Button");
        assert_eq!(role_name(50032), "Window");
        assert_eq!(role_name(1), "Unknown");
    }
}
