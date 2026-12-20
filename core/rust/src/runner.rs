//! Child-process runner corresponding to `core/runner.py`.
use std::{io, path::PathBuf, process::Stdio, time::Duration};
use tokio::{
    process::{Child, Command},
    sync::Mutex,
    time::timeout,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RunnerState {
    Stopped,
    Running,
    Stopping,
}

pub struct BotRunner {
    executable: PathBuf,
    control_dir: Option<PathBuf>,
    child: Mutex<Option<Child>>,
    stopping: Mutex<bool>,
    operation: Mutex<()>,
}
impl BotRunner {
    pub fn new(executable: PathBuf) -> Self {
        Self::with_control_dir(executable, None)
    }
    pub fn with_control_dir(executable: PathBuf, control_dir: Option<PathBuf>) -> Self {
        Self {
            executable,
            control_dir,
            child: Mutex::new(None),
            stopping: Mutex::new(false),
            operation: Mutex::new(()),
        }
    }
    pub async fn state(&self) -> RunnerState {
        let mut child = self.child.lock().await;
        if let Some(process) = child.as_mut() {
            if matches!(process.try_wait(), Ok(None)) {
                return if *self.stopping.lock().await {
                    RunnerState::Stopping
                } else {
                    RunnerState::Running
                };
            }
            *child = None;
        }
        RunnerState::Stopped
    }
    pub async fn start(&self) -> io::Result<bool> {
        let _operation = self.operation.lock().await;
        if self.state().await != RunnerState::Stopped {
            return Ok(false);
        }
        let child = Command::new(&self.executable)
            .arg("run-bot")
            .stdin(Stdio::piped())
            .stdout(Stdio::inherit())
            .stderr(Stdio::inherit())
            .spawn()?;
        *self.child.lock().await = Some(child);
        *self.stopping.lock().await = false;
        Ok(true)
    }
    pub async fn stop(&self, grace: Duration) -> io::Result<()> {
        let _operation = self.operation.lock().await;
        *self.stopping.lock().await = true;
        let mut child_guard = self.child.lock().await;
        let Some(child) = child_guard.as_mut() else {
            *self.stopping.lock().await = false;
            return Ok(());
        };
        // The bot polls its process-shutdown command while connected. Repeat
        // the request because startup can still be resolving settings when the
        // first request is written; the runtime correctly discards stale files.
        let graceful = timeout(grace, async {
            loop {
                if let Some(dir) = &self.control_dir {
                    crate::control::send_control_command_in(dir, "shutdown")?;
                } else {
                    crate::control::send_control_command("shutdown")?;
                }
                tokio::select! {
                    result = child.wait() => return result.map(|_| ()),
                    _ = tokio::time::sleep(Duration::from_millis(400)) => {}
                }
            }
        })
        .await;
        let result = if !matches!(graceful, Ok(Ok(()))) {
            let killed = child.kill().await;
            let _ = child.wait().await;
            killed
        } else {
            Ok(())
        };
        *child_guard = None;
        *self.stopping.lock().await = false;
        result
    }
    pub async fn force_stop(&self) -> io::Result<()> {
        let _operation = self.operation.lock().await;
        let mut guard = self.child.lock().await;
        if let Some(child) = guard.as_mut() {
            child.kill().await?;
            let _ = child.wait().await;
        }
        *guard = None;
        *self.stopping.lock().await = false;
        Ok(())
    }
}
