#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod hit;

use std::{
    sync::{
        atomic::{AtomicIsize, Ordering},
        Mutex, MutexGuard,
    },
    thread,
    time::{Duration, Instant},
};

use hit::{Geometry, HitMap, Region};
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    AppHandle, Emitter, Manager, State, WebviewWindow,
};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, Shortcut, ShortcutState};

#[derive(Default)]
struct Shell(Mutex<HitMap>);

impl Shell {
    fn map(&self) -> MutexGuard<'_, HitMap> {
        // The map is plain data, so it is still usable if a holder panicked.
        self.0.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }
}

#[tauri::command]
fn set_regions(regions: Vec<Region>, shell: State<'_, Shell>) {
    shell.map().regions = regions;
}

#[tauri::command]
fn set_capture(active: bool, shell: State<'_, Shell>) {
    shell.map().captured = active;
}

/// The window you were working in, while the command bar borrows the keyboard.
#[derive(Default)]
struct Borrowed(AtomicIsize);

/// The HUD never takes the keyboard from your work, except to type a command.
#[tauri::command]
fn take_focus(window: WebviewWindow, borrowed: State<'_, Borrowed>) -> Result<(), String> {
    let front = os::foreground();
    if front != own_handle(&window) {
        borrowed.0.store(front, Ordering::Relaxed);
    }
    let focus = || -> tauri::Result<()> {
        window.set_focusable(true)?;
        window.set_focus()
    };
    focus().map_err(|error| error.to_string())
}

#[tauri::command]
fn give_focus(window: WebviewWindow, borrowed: State<'_, Borrowed>) -> Result<(), String> {
    let previous = borrowed.0.swap(0, Ordering::Relaxed);
    // If you have already clicked into another app, leave you there.
    if previous != 0 && os::foreground() == own_handle(&window) {
        os::bring_to_front(previous);
    }
    window.set_focusable(false).map_err(|error| error.to_string())
}

fn own_handle(window: &WebviewWindow) -> isize {
    window.hwnd().map_or(-1, |hwnd| hwnd.0 as isize)
}

/// Replaces the global hotkey. The page is told about both the press and the release.
#[tauri::command]
fn set_hotkey(keys: String, app: AppHandle) -> Result<(), String> {
    if keys.trim().is_empty() {
        return app.global_shortcut().unregister_all().map_err(|error| error.to_string());
    }
    let hotkey: Shortcut = keys.parse().map_err(|_| format!("\"{keys}\" is not a key combination"))?;
    let hotkeys = app.global_shortcut();
    if hotkeys.is_registered(hotkey) {
        return Ok(());
    }
    hotkeys.unregister_all().map_err(|error| error.to_string())?;
    hotkeys.register(hotkey).map_err(|_| format!("Another program already uses {keys}"))
}

#[tauri::command]
fn quit(app: AppHandle) {
    app.exit(0);
}

fn main() {
    tauri::Builder::default()
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _, event| {
                    let down = event.state() == ShortcutState::Pressed;
                    if let Some(window) = app.get_webview_window("hud") {
                        if down && !window.is_visible().unwrap_or(true) {
                            let _ = window.show(); // Hidden from the tray.
                        }
                        let _ = window.emit("hotkey", down);
                    }
                })
                .build(),
        )
        .manage(Shell::default())
        .manage(Borrowed::default())
        .invoke_handler(tauri::generate_handler![set_regions, set_capture, set_hotkey, take_focus, give_focus, quit])
        .setup(|app| {
            let window = app.get_webview_window("hud").ok_or("the hud window is missing")?;
            fit_to_work_area(&window)?;
            window.set_ignore_cursor_events(true)?;
            window.show()?;
            build_tray(app.handle())?;
            thread::Builder::new().name("cursor-watch".into()).spawn(move || watch_cursor(window))?;
            if let Some(pid) = parent_pid(std::env::args()) {
                let handle = app.handle().clone();
                thread::Builder::new().name("parent-watch".into()).spawn(move || {
                    if os::wait_for_exit(pid) {
                        handle.exit(0);
                    }
                })?;
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("AETHER failed to start");
}

/// The launcher passes its own process id, so closing its window closes the HUD.
fn parent_pid(mut args: impl Iterator<Item = String>) -> Option<u32> {
    args.find(|arg| arg == "--parent-pid")?;
    args.next()?.parse().ok()
}

/// Cover the primary monitor except the taskbar, and record where that is.
fn fit_to_work_area(window: &WebviewWindow) -> tauri::Result<()> {
    let Some(monitor) = window.primary_monitor()? else {
        return Ok(());
    };
    let area = monitor.work_area();
    if window.outer_position()? != area.position || window.outer_size()? != area.size {
        window.set_position(area.position)?;
        window.set_size(area.size)?;
    }
    window.state::<Shell>().map().geometry = Geometry {
        x: f64::from(area.position.x),
        y: f64::from(area.position.y),
        scale: monitor.scale_factor(),
    };
    Ok(())
}

/// The window has no taskbar button, so the tray is the reliable way to reach it.
fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let toggle = MenuItem::with_id(app, "toggle", "Show or hide HUD", true, None::<&str>)?;
    let exit = MenuItem::with_id(app, "quit", "Quit AETHER", true, None::<&str>)?;
    let mut tray = TrayIconBuilder::new()
        .tooltip("AETHER")
        .menu(&Menu::with_items(app, &[&toggle, &exit])?)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "toggle" => {
                if let Some(window) = app.get_webview_window("hud") {
                    let _ = if window.is_visible().unwrap_or(true) { window.hide() } else { window.show() };
                }
            }
            "quit" => app.exit(0),
            _ => {}
        });
    if let Some(icon) = app.default_window_icon() {
        tray = tray.icon(icon.clone());
    }
    tray.build(app)?;
    Ok(())
}

/// A click-through window receives no mouse events, so it cannot notice the mouse
/// arriving over a panel. This thread watches the cursor and flips the setting.
fn watch_cursor(window: WebviewWindow) {
    const POLL: Duration = Duration::from_millis(12);
    const REFIT: Duration = Duration::from_secs(2);
    let mut interactive = false;
    let mut fitted = Instant::now();
    loop {
        thread::sleep(POLL);
        let (cursor, button_down) = os::read_pointer();
        let wanted = window.state::<Shell>().map().interactive(interactive, cursor, button_down);
        if wanted != interactive && window.set_ignore_cursor_events(!wanted).is_ok() {
            interactive = wanted;
            if !interactive {
                let _ = window.emit("mouse-left", ());
            }
        }
        // Follows resolution, scaling, taskbar and monitor changes.
        if fitted.elapsed() > REFIT {
            fitted = Instant::now();
            let _ = fit_to_work_area(&window);
        }
    }
}

#[cfg(windows)]
mod os {
    use windows_sys::Win32::{
        Foundation::{CloseHandle, POINT, WAIT_OBJECT_0},
        System::Threading::{OpenProcess, WaitForSingleObject, INFINITE, PROCESS_SYNCHRONIZE},
        UI::{
            Input::KeyboardAndMouse::{GetAsyncKeyState, VK_LBUTTON, VK_MBUTTON, VK_RBUTTON},
            WindowsAndMessaging::{GetCursorPos, GetForegroundWindow, SetForegroundWindow},
        },
    };

    /// Cursor position in physical pixels, and whether any mouse button is down.
    pub fn read_pointer() -> (Option<(f64, f64)>, bool) {
        let mut p = POINT { x: 0, y: 0 };
        // SAFETY: GetCursorPos writes only to the POINT we own, and
        // GetAsyncKeyState takes no pointers.
        unsafe {
            let cursor = (GetCursorPos(&mut p) != 0).then(|| (f64::from(p.x), f64::from(p.y)));
            let down = [VK_LBUTTON, VK_RBUTTON, VK_MBUTTON].iter().any(|&key| GetAsyncKeyState(i32::from(key)) < 0);
            (cursor, down)
        }
    }

    /// The window that has the keyboard, or 0.
    pub fn foreground() -> isize {
        // SAFETY: takes no arguments and only returns a handle.
        unsafe { GetForegroundWindow() as isize }
    }

    pub fn bring_to_front(window: isize) {
        // SAFETY: Windows checks the handle, so a window that has since closed is harmless.
        unsafe { SetForegroundWindow(window as _) };
    }

    /// Blocks until the process ends. False if it could not be watched.
    pub fn wait_for_exit(pid: u32) -> bool {
        // SAFETY: the handle is checked before use and closed exactly once.
        unsafe {
            let process = OpenProcess(PROCESS_SYNCHRONIZE, 0, pid);
            if process.is_null() {
                return false;
            }
            let ended = WaitForSingleObject(process, INFINITE) == WAIT_OBJECT_0;
            CloseHandle(process);
            ended
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{parent_pid, Shortcut};

    #[test]
    fn reads_hotkeys_as_people_write_them() {
        for keys in ["Ctrl+Alt+A", "ctrl+shift+space", "Super+J", "F9"] {
            assert!(keys.parse::<Shortcut>().is_ok(), "{keys}");
        }
        assert!("Ctrl+Nonsense".parse::<Shortcut>().is_err());
    }

    fn parse(args: &[&str]) -> Option<u32> {
        parent_pid(args.iter().map(|s| s.to_string()))
    }

    #[test]
    fn reads_the_parent_pid() {
        assert_eq!(parse(&["aether.exe", "--parent-pid", "4120"]), Some(4120));
        assert_eq!(parse(&["aether.exe"]), None);
        assert_eq!(parse(&["aether.exe", "--parent-pid"]), None);
        assert_eq!(parse(&["aether.exe", "--parent-pid", "x"]), None);
    }
}
