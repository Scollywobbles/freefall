//! Local preview geometry and offline display diagnostics.
//!
//! This module has no account, network, capture, or input-control interface.

#[derive(Clone, Copy, Debug)]
pub struct Screen {
    pub width: u32,
    pub height: u32,
    pub ink: bool,
}

// Return fixed labels rather than logging environment values, display socket
// names, file paths or errors that might contain identifying information.
fn desktop_label(desktop: &str, wayland: bool, x11: bool) -> &'static str {
    if !wayland {
        return if x11 { "X11" } else { "No display detected" };
    }
    for entry in desktop.split(':') {
        if entry.eq_ignore_ascii_case("kde") {
            return "KDE Plasma (Wayland)";
        }
        if entry.eq_ignore_ascii_case("gnome") {
            return "GNOME (Wayland)";
        }
    }
    "Wayland"
}

/// Query the local display registry without starting a sharing session.
pub async fn probe() -> anyhow::Result<()> {
    use std::env;

    let wayland = env::var_os("WAYLAND_DISPLAY").is_some_and(|s| !s.is_empty());
    let x11 = env::var_os("DISPLAY").is_some_and(|s| !s.is_empty());
    let desktop = env::var("XDG_CURRENT_DESKTOP").unwrap_or_default();
    println!("Freefall offline display diagnostics");
    println!("System  {} / {}", env::consts::OS, env::consts::ARCH);
    println!("Display  {}", desktop_label(&desktop, wayland, x11));

    #[cfg(target_os = "linux")]
    if wayland {
        // Keep a non-responsive compositor from blocking diagnostics.
        let (send, receive) = tokio::sync::oneshot::channel();
        std::thread::Builder::new().spawn(move || {
            let _ = send.send(crate::overlay::layer_shell_version().ok());
        })?;
        match tokio::time::timeout(std::time::Duration::from_secs(2), receive).await {
            Ok(Ok(Some(version))) => println!("Wayland layer shell  v{version}"),
            Ok(_) => println!("Wayland layer shell  unavailable"),
            Err(_) => println!("Wayland layer shell  compositor timed out"),
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::desktop_label;

    #[test]
    fn reports_wayland_before_xwayland_without_printing_raw_values() {
        assert_eq!(
            desktop_label("Example:KDE", true, true),
            "KDE Plasma (Wayland)"
        );
        assert_eq!(desktop_label("private-desktop", true, false), "Wayland");
        assert_eq!(desktop_label("private-desktop", false, true), "X11");
        assert_eq!(desktop_label("", false, false), "No display detected");
    }
}
