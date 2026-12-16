//! `dictator-native.exe`: with no arguments, serves protocol v1 on stdin/stdout until stdin ends or
//! `sys.shutdown`. Started by Dictator's supervisor (`dictator.native`), not by people.

use std::io::{BufReader, Write};
use std::process::ExitCode;

const USAGE: &str = "usage: dictator-native [--version | --help]
Serves Dictator's native-helper protocol v1 (JSON lines) on stdin/stdout. Logs go to stderr;
set DICTATOR_NATIVE_LOG=off|error|warn|info|debug|trace to change the level.";

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.iter().map(String::as_str).collect::<Vec<_>>().as_slice() {
        [] => {}
        ["--version" | "-V"] => {
            return say(&format!(
                "dictator-native {} (protocol {})",
                dictator_native::VERSION,
                dictator_native::protocol::PROTOCOL
            ));
        }
        ["--help" | "-h"] => return say(USAGE),
        _ => {
            let _ = writeln!(std::io::stderr(), "{USAGE}");
            return ExitCode::from(2);
        }
    }

    dictator_native::logging::init();
    dictator_native::logging::install_panic_hook();
    log::info!(
        "dictator-native {} started (pid {})",
        dictator_native::VERSION,
        std::process::id()
    );
    let input = BufReader::with_capacity(64 * 1024, std::io::stdin());
    let exit = dictator_native::serve(input, std::io::stdout(), dictator_native::registry());
    log::info!("dictator-native stopped: {exit:?}");
    ExitCode::from(u8::try_from(exit.code()).unwrap_or(1))
}

/// Prints a line to stdout for `--version`/`--help` (no protocol is running then).
#[allow(clippy::print_stdout)]
fn say(text: &str) -> ExitCode {
    println!("{text}");
    ExitCode::SUCCESS
}
