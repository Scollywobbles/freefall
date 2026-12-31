//! Closed set of local commands. Unknown arguments are never passed through.
use std::{env, ffi::OsString, process::ExitCode};

const HELP: &str = "\
Freefall — offline Wayland preview

  freefall --demo      Draw a short click-through overlay on your desktop
  freefall --doctor    Check the display and Wayland layer shell locally
  freefall --probe     Same as --doctor
  freefall --help      Show this help

Sign-in is separate. Use ./freefall-isolated --login from the project directory.";

#[derive(Debug, PartialEq, Eq)]
enum Command {
    Help,
    Demo,
    Doctor,
}

fn parse(args: &[OsString]) -> Option<Command> {
    match args {
        [] => Some(Command::Help),
        [arg] if arg == "--help" || arg == "-h" => Some(Command::Help),
        [arg] if arg == "--demo" => Some(Command::Demo),
        [arg] if arg == "--doctor" || arg == "--probe" => Some(Command::Doctor),
        _ => None,
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> ExitCode {
    let result = match parse(&env::args_os().skip(1).collect::<Vec<_>>()) {
        Some(Command::Help) => {
            println!("{HELP}");
            return ExitCode::SUCCESS;
        }
        Some(Command::Doctor) => freefall::protocol::probe().await,
        Some(Command::Demo) => freefall::demo::run().await,
        None => {
            eprintln!("Unsupported command.\n\n{HELP}");
            return ExitCode::from(2);
        }
    };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("Freefall preview failed. {error:#}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_only_one_offline_command() {
        assert_eq!(parse(&[]), Some(Command::Help));
        assert_eq!(parse(&["-h".into()]), Some(Command::Help));
        assert_eq!(parse(&["--help".into()]), Some(Command::Help));
        assert_eq!(parse(&["--demo".into()]), Some(Command::Demo));
        assert_eq!(parse(&["--doctor".into()]), Some(Command::Doctor));
        assert_eq!(parse(&["--probe".into()]), Some(Command::Doctor));
        for flag in [
            "--login",
            "--account",
            "--bar",
            "--mic",
            "--update",
            "--ui",
            "--planner",
            "--mode",
            "--trace",
            "--demo=true",
            "run a command",
        ] {
            assert_eq!(parse(&[flag.into()]), None);
            assert_eq!(parse(&["--demo".into(), flag.into()]), None);
            assert_eq!(parse(&[flag.into(), "--doctor".into()]), None);
        }
    }
}
