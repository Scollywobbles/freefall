//! Local preview only. No connection, credentials, capture, remote input,
//! or updater modules are imported into this build.

#[cfg(not(target_os = "linux"))]
compile_error!("This isolated preview targets Linux Wayland desktops.");

pub mod demo;
mod ink;
mod overlay;
pub mod protocol;
mod renderer;

// Synthetic test fixtures never participate in the application.
#[cfg(test)]
mod cursor;
#[cfg(test)]
mod sandbox;

async fn interrupt() -> anyhow::Result<()> {
    use tokio::signal::unix::{SignalKind, signal};
    let mut interrupt = signal(SignalKind::interrupt())?;
    let mut terminate = signal(SignalKind::terminate())?;
    tokio::select! {
        _ = interrupt.recv() => {}
        _ = terminate.recv() => {}
    }
    Ok(())
}
