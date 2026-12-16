//! Language candidates, the rule of `dictation/whisper_engine.py` (study 05 §2.4): none → Whisper detects freely;
//! one → forced; several → detect once, restricted to the candidates (Whisper's own detection confuses Uzbek with
//! Turkish or Russian), then transcribe with the winner.

/// At most this many candidates in one request (Python sends the settings' few languages).
pub const MAX_CANDIDATES: usize = 16;

/// What the candidates ask for.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Choice {
    /// No usable candidate: Whisper picks among all its languages.
    Free,
    /// One candidate: transcribe in it, no detection.
    Forced(String),
    /// Several: detect, then pick the best of these (in the caller's order, which breaks ties).
    Among(Vec<String>),
}

/// Whether `code` looks like a Whisper language code ("en", "uz", "haw", "yue"): 2–3 ASCII lowercase letters.
pub fn well_formed(code: &str) -> bool {
    (2..=3).contains(&code.len()) && code.bytes().all(|b| b.is_ascii_lowercase())
}

/// The choice for `candidates`: blanks, duplicates and codes `known` refuses are dropped (Python's
/// `max(languages, key=scores.get(code, 0.0))` gives them no chance either), order is kept.
pub fn choice(candidates: &[String], known: impl Fn(&str) -> bool) -> Choice {
    let mut kept: Vec<String> = Vec::new();
    for code in candidates {
        let code = code.trim();
        if well_formed(code) && known(code) && !kept.iter().any(|k| k == code) {
            kept.push(code.to_owned());
        }
    }
    match kept.len() {
        0 => Choice::Free,
        1 => Choice::Forced(kept.remove(0)),
        _ => Choice::Among(kept),
    }
}

/// The candidate with the highest probability; the first one wins a tie, like Python's `max`. A candidate without
/// a probability counts as 0.
pub fn best(candidates: &[String], probability: impl Fn(&str) -> Option<f32>) -> &str {
    let mut best: Option<(&str, f32)> = None;
    for code in candidates {
        let p = probability(code).filter(|p| p.is_finite()).unwrap_or(0.0);
        if best.is_none_or(|(_, top)| p > top) {
            best = Some((code, p));
        }
    }
    best.map_or("", |(code, _)| code)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn codes(list: &[&str]) -> Vec<String> {
        list.iter().map(|s| (*s).to_owned()).collect()
    }

    fn whisper_knows(code: &str) -> bool {
        ["en", "ru", "uz", "tr", "kk", "haw"].contains(&code)
    }

    #[test]
    fn none_one_or_several_candidates() {
        assert_eq!(choice(&[], whisper_knows), Choice::Free);
        assert_eq!(choice(&codes(&["uz"]), whisper_knows), Choice::Forced("uz".into()));
        assert_eq!(
            choice(&codes(&["uz", "ru", "en"]), whisper_knows),
            Choice::Among(codes(&["uz", "ru", "en"]))
        );
    }

    #[test]
    fn unknown_malformed_blank_and_repeated_codes_are_dropped() {
        assert_eq!(
            choice(&codes(&["", "xx", "UZ", "uz", "uz-Latn", " uz ", "ru"]), whisper_knows),
            Choice::Among(codes(&["uz", "ru"]))
        );
        assert_eq!(
            choice(&codes(&["xx", "ru"]), whisper_knows),
            Choice::Forced("ru".into())
        );
        assert_eq!(choice(&codes(&["xx", "zz"]), whisper_knows), Choice::Free);
        assert!(well_formed("haw") && !well_formed("e") && !well_formed("engl") && !well_formed("é"));
    }

    #[test]
    fn detection_is_restricted_to_the_candidates() {
        // Whisper's own pick would be Turkish; the user speaks Uzbek or Russian.
        let probs = |code: &str| match code {
            "tr" => Some(0.6),
            "uz" => Some(0.25),
            "ru" => Some(0.1),
            _ => None,
        };
        assert_eq!(best(&codes(&["uz", "ru"]), probs), "uz");
        assert_eq!(best(&codes(&["ru", "uz"]), probs), "uz");
        assert_eq!(best(&codes(&["ru", "tr", "uz"]), probs), "tr");
    }

    #[test]
    fn ties_and_missing_probabilities_keep_the_callers_order() {
        let flat = |_: &str| Some(0.2);
        assert_eq!(best(&codes(&["ru", "uz"]), flat), "ru");
        let none = |_: &str| None;
        assert_eq!(best(&codes(&["uz", "ru"]), none), "uz");
        let nan = |code: &str| if code == "uz" { Some(f32::NAN) } else { Some(0.01) };
        assert_eq!(best(&codes(&["uz", "ru"]), nan), "ru");
        assert_eq!(best(&[], flat), "");
    }
}
