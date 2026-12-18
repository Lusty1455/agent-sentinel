use crate::config::{load_config, save_config, AgentWatchConfig, UiConfig};
use crate::control::{spawn_control_server, ControlCmd};
use crate::daemon::{send_rpc_async, spawn_subscriber, DaemonUpdate};
use crate::protocol::{
    default_status_file_path, detect_popup_trigger, filter_snapshot_for_notifications,
    first_open_approval, icon_path_for_provider, is_focused_on_agent_window, project_cards,
    status_priority, FilterTab, PopupTrigger, SessionCardView, Snapshot,
};
use crate::sound::{detect_transition_sound, play_sound_async, SoundKind};
use gtk4::gdk;
use gtk4::gio;
use gtk4::glib;
use gtk4::graphene::Point;
use gtk4::prelude::*;
use gtk4_layer_shell::{Edge, KeyboardMode, Layer, LayerShell};
use std::cell::RefCell;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::rc::Rc;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum OverlayMode {
    Panel,
    Toast,
}

struct UiState {
    daemon_sock: PathBuf,
    connected: bool,
    visible: bool,
    mode: OverlayMode,
    showing_settings: bool,
    toast_session_ids: Vec<String>,
    pointer_inside_panel: bool,
    auto_hide_generation: u64,
    current_tab: FilterTab,
    snapshot: Snapshot,
    config: UiConfig,
    last_auto_revealed_id: Option<String>,
    draft_answers: HashMap<String, String>,
    seen_session_statuses: HashMap<String, String>,
    initial_snapshot_loaded: bool,
    last_sound_at: Option<Instant>,
    _hold_guard: gio::ApplicationHoldGuard,
}

#[derive(Clone)]
struct UiWidgets {
    window: gtk4::ApplicationWindow,
    top_bar: gtk4::Box,
    toast_bar: gtk4::Box,
    toast_countdown_label: gtk4::Label,
    conn_dot: gtk4::Box,
    tab_all: gtk4::Button,
    tab_running: gtk4::Button,
    tab_completed: gtk4::Button,
    tab_waiting: gtk4::Button,
    settings_btn: gtk4::Button,
    cards_box: gtk4::Box,
    footer_hint: gtk4::Label,
}

pub fn run_ui(daemon_sock: PathBuf, control_sock: PathBuf, start_visible: bool) {
    let app = gtk4::Application::builder()
        .application_id("io.github.lusty1455.AgentSentinel")
        .build();

    let daemon_sock_clone = daemon_sock.clone();
    let control_sock_clone = control_sock.clone();

    app.connect_activate(move |app| {
        load_css();

        let hold_guard = app.hold();
        let window = gtk4::ApplicationWindow::builder()
            .application(app)
            .title("Agent Sentinel")
            .build();
        window.add_css_class("sentinel-overlay");

        window.init_layer_shell();
        window.set_namespace(Some("agent-sentinel"));
        window.set_layer(Layer::Top);
        window.set_exclusive_zone(0);
        window.set_anchor(Edge::Top, true);
        window.set_margin(Edge::Top, 8);

        let backdrop = gtk4::Box::new(gtk4::Orientation::Vertical, 0);
        backdrop.add_css_class("backdrop");
        backdrop.set_hexpand(true);
        backdrop.set_vexpand(true);
        backdrop.set_halign(gtk4::Align::Fill);
        backdrop.set_valign(gtk4::Align::Fill);

        let panel = gtk4::Box::new(gtk4::Orientation::Vertical, 8);
        panel.add_css_class("panel");
        panel.set_halign(gtk4::Align::Center);
        panel.set_valign(gtk4::Align::Start);
        panel.set_hexpand(false);
        panel.set_vexpand(false);
        panel.set_width_request(580);

        // Full Panel top bar: tabs + actions + settings + close
        let top_bar = gtk4::Box::new(gtk4::Orientation::Horizontal, 6);

        let tab_all = gtk4::Button::with_label("全部 0");
        let tab_running = gtk4::Button::with_label("进行中 0");
        let tab_completed = gtk4::Button::with_label("已完成 0");
        let tab_waiting = gtk4::Button::with_label("等待审批 0");
        for btn in [&tab_all, &tab_running, &tab_completed, &tab_waiting] {
            btn.add_css_class("tab-btn");
            top_bar.append(btn);
        }

        let bar_spacer = gtk4::Box::new(gtk4::Orientation::Horizontal, 0);
        bar_spacer.set_hexpand(true);
        top_bar.append(&bar_spacer);

        let conn_dot = gtk4::Box::new(gtk4::Orientation::Horizontal, 0);
        conn_dot.add_css_class("conn-dot");
        conn_dot.add_css_class("conn-dot-offline");
        conn_dot.set_valign(gtk4::Align::Center);
        conn_dot.set_tooltip_text(Some("正在连接 agent-sentineld.sock..."));

        let clear_done_btn = gtk4::Button::with_label("清空已完成");
        clear_done_btn.add_css_class("header-btn-soft");

        let clear_all_btn = gtk4::Button::with_label("清空全部");
        clear_all_btn.add_css_class("header-btn-soft");

        let settings_btn = gtk4::Button::with_label("⚙");
        settings_btn.add_css_class("header-btn-soft");
        settings_btn.set_tooltip_text(Some("设置"));

        let close_btn = gtk4::Button::with_label("×");
        close_btn.add_css_class("close-btn");

        top_bar.append(&conn_dot);
        top_bar.append(&clear_done_btn);
        top_bar.append(&clear_all_btn);
        top_bar.append(&settings_btn);
        top_bar.append(&close_btn);
        panel.append(&top_bar);

        // Compact Toast top bar (for 3s auto-popup in top-center red box)
        let toast_bar = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
        let toast_title = gtk4::Label::new(Some("Agent Sentinel 动态提醒"));
        toast_title.add_css_class("toast-bar-label");
        let toast_countdown_label = gtk4::Label::new(Some("3秒后自动收起"));
        toast_countdown_label.add_css_class("toast-countdown");
        let toast_spacer = gtk4::Box::new(gtk4::Orientation::Horizontal, 0);
        toast_spacer.set_hexpand(true);

        let toast_expand_btn = gtk4::Button::with_label("展开全部");
        toast_expand_btn.add_css_class("header-btn-soft");
        let toast_settings_btn = gtk4::Button::with_label("⚙");
        toast_settings_btn.add_css_class("header-btn-soft");
        let toast_close_btn = gtk4::Button::with_label("×");
        toast_close_btn.add_css_class("close-btn");

        toast_bar.append(&toast_title);
        toast_bar.append(&toast_countdown_label);
        toast_bar.append(&toast_spacer);
        toast_bar.append(&toast_expand_btn);
        toast_bar.append(&toast_settings_btn);
        toast_bar.append(&toast_close_btn);
        toast_bar.set_visible(false);
        panel.append(&toast_bar);

        // Scrollable cards / settings list
        let cards_box = gtk4::Box::new(gtk4::Orientation::Vertical, 8);
        let scroll = gtk4::ScrolledWindow::builder()
            .hscrollbar_policy(gtk4::PolicyType::Never)
            .vscrollbar_policy(gtk4::PolicyType::Automatic)
            .max_content_height(460)
            .propagate_natural_height(true)
            .child(&cards_box)
            .build();
        panel.append(&scroll);

        let footer_hint = gtk4::Label::new(Some(
            "Esc / 点击空白关闭 · 1-4 切换标签 · a/d 快速审批 · 点击卡片聚焦窗口",
        ));
        footer_hint.add_css_class("footer-hint");
        footer_hint.set_xalign(0.0);
        panel.append(&footer_hint);

        backdrop.append(&panel);
        window.set_child(Some(&backdrop));

        let shared_status = Arc::new(Mutex::new(
            "{\"connected\":false,\"visible\":false,\"sessions\":0}".to_string(),
        ));

        let initial_config = load_config();
        let state = Rc::new(RefCell::new(UiState {
            daemon_sock: daemon_sock_clone.clone(),
            connected: false,
            visible: start_visible,
            mode: OverlayMode::Panel,
            showing_settings: false,
            toast_session_ids: Vec::new(),
            pointer_inside_panel: false,
            auto_hide_generation: 0,
            current_tab: FilterTab::All,
            snapshot: Snapshot::default(),
            config: initial_config,
            last_auto_revealed_id: None,
            draft_answers: HashMap::new(),
            seen_session_statuses: HashMap::new(),
            initial_snapshot_loaded: false,
            last_sound_at: None,
            _hold_guard: hold_guard,
        }));

        let widgets = UiWidgets {
            window: window.clone(),
            top_bar,
            toast_bar,
            toast_countdown_label,
            conn_dot,
            tab_all: tab_all.clone(),
            tab_running: tab_running.clone(),
            tab_completed: tab_completed.clone(),
            tab_waiting: tab_waiting.clone(),
            settings_btn: settings_btn.clone(),
            cards_box,
            footer_hint,
        };

        // Track pointer hover over panel to pause 3s auto-hide
        let motion_ctrl = gtk4::EventControllerMotion::new();
        {
            let state_c = state.clone();
            motion_ctrl.connect_enter(move |_, _, _| {
                let mut st = state_c.borrow_mut();
                st.pointer_inside_panel = true;
                st.auto_hide_generation = st.auto_hide_generation.wrapping_add(1);
            });
        }
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            motion_ctrl.connect_leave(move |_| {
                let should_reschedule = {
                    let mut st = state_c.borrow_mut();
                    st.pointer_inside_panel = false;
                    st.visible && st.mode == OverlayMode::Toast && !st.showing_settings
                };
                if should_reschedule {
                    schedule_toast_autohide(&state_c, &widgets_c, &shared_c);
                }
            });
        }
        panel.add_controller(motion_ctrl);

        // Click outside panel in Panel mode -> hide overlay
        let backdrop_click = gtk4::GestureClick::new();
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            let panel_c = panel.clone();
            let backdrop_c = backdrop.clone();
            backdrop_click.connect_released(move |_, _, x, y| {
                if state_c.borrow().mode != OverlayMode::Panel {
                    return;
                }
                let inside = panel_c
                    .compute_bounds(&backdrop_c)
                    .is_some_and(|bounds| bounds.contains_point(&Point::new(x as f32, y as f32)));
                if !inside {
                    hide_overlay(&state_c, &widgets_c, &shared_c);
                }
            });
        }
        backdrop.add_controller(backdrop_click);

        // Close buttons
        for btn in [&close_btn, &toast_close_btn] {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            btn.connect_clicked(move |_| {
                hide_overlay(&state_c, &widgets_c, &shared_c);
            });
        }

        // Expand from Toast -> Panel
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            toast_expand_btn.connect_clicked(move |_| {
                show_panel(&state_c, &widgets_c, &shared_c, false);
            });
        }

        // Settings buttons
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            settings_btn.connect_clicked(move |_| {
                let next = !state_c.borrow().showing_settings;
                state_c.borrow_mut().showing_settings = next;
                render_ui(&state_c, &widgets_c, &shared_c);
            });
        }
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            toast_settings_btn.connect_clicked(move |_| {
                show_panel(&state_c, &widgets_c, &shared_c, true);
            });
        }

        // Clear completed / clear all buttons
        {
            let daemon_c = daemon_sock_clone.clone();
            clear_done_btn.connect_clicked(move |_| {
                send_rpc_async(
                    daemon_c.clone(),
                    "clear_sessions",
                    serde_json::json!({ "scope": "completed" }),
                );
            });
        }
        {
            let daemon_c = daemon_sock_clone.clone();
            clear_all_btn.connect_clicked(move |_| {
                send_rpc_async(
                    daemon_c.clone(),
                    "clear_sessions",
                    serde_json::json!({ "scope": "all" }),
                );
            });
        }

        // Tab buttons (1-4 order: All, Running, Completed, Waiting)
        for (btn, tab) in [
            (tab_all, FilterTab::All),
            (tab_running, FilterTab::Running),
            (tab_completed, FilterTab::Completed),
            (tab_waiting, FilterTab::Waiting),
        ] {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            btn.connect_clicked(move |_| {
                {
                    let mut st = state_c.borrow_mut();
                    st.showing_settings = false;
                    st.current_tab = tab;
                }
                render_ui(&state_c, &widgets_c, &shared_c);
            });
        }

        // Keyboard controller (active in Panel mode)
        let key_ctrl = gtk4::EventControllerKey::new();
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            key_ctrl.connect_key_pressed(move |_, key, _, _| {
                if key == gdk::Key::Escape {
                    if state_c.borrow().showing_settings {
                        state_c.borrow_mut().showing_settings = false;
                        render_ui(&state_c, &widgets_c, &shared_c);
                    } else {
                        hide_overlay(&state_c, &widgets_c, &shared_c);
                    }
                    return glib::Propagation::Stop;
                }

                let entry_focused = gtk4::prelude::RootExt::focus(&widgets_c.window)
                    .is_some_and(|w| w.is::<gtk4::Entry>() || w.is::<gtk4::Text>());
                if entry_focused || state_c.borrow().showing_settings {
                    return glib::Propagation::Proceed;
                }

                match key {
                    gdk::Key::_1 => {
                        state_c.borrow_mut().current_tab = FilterTab::All;
                        render_ui(&state_c, &widgets_c, &shared_c);
                        glib::Propagation::Stop
                    }
                    gdk::Key::_2 => {
                        state_c.borrow_mut().current_tab = FilterTab::Running;
                        render_ui(&state_c, &widgets_c, &shared_c);
                        glib::Propagation::Stop
                    }
                    gdk::Key::_3 => {
                        state_c.borrow_mut().current_tab = FilterTab::Completed;
                        render_ui(&state_c, &widgets_c, &shared_c);
                        glib::Propagation::Stop
                    }
                    gdk::Key::_4 => {
                        state_c.borrow_mut().current_tab = FilterTab::Waiting;
                        render_ui(&state_c, &widgets_c, &shared_c);
                        glib::Propagation::Stop
                    }
                    gdk::Key::a | gdk::Key::A => {
                        let st = state_c.borrow();
                        if let Some(inter) = first_open_approval(&st.snapshot) {
                            send_rpc_async(
                                st.daemon_sock.clone(),
                                "interaction_respond",
                                serde_json::json!({
                                    "interaction_id": inter.interaction_id,
                                    "action": "approve",
                                    "answer": null,
                                }),
                            );
                            return glib::Propagation::Stop;
                        }
                        glib::Propagation::Proceed
                    }
                    gdk::Key::d | gdk::Key::D => {
                        let st = state_c.borrow();
                        if let Some(inter) = first_open_approval(&st.snapshot) {
                            send_rpc_async(
                                st.daemon_sock.clone(),
                                "interaction_respond",
                                serde_json::json!({
                                    "interaction_id": inter.interaction_id,
                                    "action": "deny",
                                    "answer": null,
                                }),
                            );
                            return glib::Propagation::Stop;
                        }
                        glib::Propagation::Proceed
                    }
                    _ => glib::Propagation::Proceed,
                }
            });
        }
        window.add_controller(key_ctrl);

        // Channels for daemon updates & local control socket
        let (daemon_tx, daemon_rx) = async_channel::unbounded::<DaemonUpdate>();
        let (ctrl_tx, ctrl_rx) = async_channel::unbounded::<ControlCmd>();

        spawn_subscriber(daemon_sock_clone.clone(), daemon_tx);
        {
            let shared_c = shared_status.clone();
            spawn_control_server(
                control_sock_clone.clone(),
                ctrl_tx,
                Arc::new(move || {
                    shared_c
                        .lock()
                        .map(|g| g.clone())
                        .unwrap_or_else(|_| "{}".to_string())
                }),
            );
        }

        // Initial render & visibility
        apply_theme_class(&widgets.window, &state.borrow().config.theme_mode);
        if start_visible {
            show_panel(&state, &widgets, &shared_status, false);
        } else {
            hide_overlay(&state, &widgets, &shared_status);
        }

        // Daemon event loop on GTK main context
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            glib::spawn_future_local(async move {
                while let Ok(update) = daemon_rx.recv().await {
                    let mut trigger = PopupTrigger::None;
                    {
                        let mut st = state_c.borrow_mut();
                        match update {
                            DaemonUpdate::Connected(conn) => {
                                st.connected = conn;
                            }
                            DaemonUpdate::Snapshot(snap) => {
                                st.connected = true;
                                let notify_snap = filter_snapshot_for_notifications(&snap, |p| {
                                    st.config.is_provider_enabled(p)
                                });
                                let (sound_kind, next_statuses) = detect_transition_sound(
                                    &st.seen_session_statuses,
                                    &notify_snap,
                                    st.initial_snapshot_loaded,
                                );

                                trigger = detect_popup_trigger(
                                    &st.seen_session_statuses,
                                    &notify_snap,
                                    st.initial_snapshot_loaded,
                                    st.last_auto_revealed_id.as_deref(),
                                    st.config.popup_on_complete,
                                    st.config.popup_on_interrupt_unfocused,
                                    is_focused_on_agent_window,
                                );

                                if let PopupTrigger::InteractiveApproval { ref interaction_id } =
                                    trigger
                                {
                                    st.last_auto_revealed_id = Some(interaction_id.clone());
                                }

                                st.seen_session_statuses = next_statuses;
                                st.initial_snapshot_loaded = true;
                                st.snapshot = *snap;

                                if st.config.sound_enabled {
                                    if let Some(kind) = sound_kind {
                                        let now = Instant::now();
                                        let debounced = st.last_sound_at.is_some_and(|prev| {
                                            now.duration_since(prev) < Duration::from_millis(600)
                                        });
                                        if !debounced {
                                            st.last_sound_at = Some(now);
                                            play_sound_async(kind);
                                        }
                                    }
                                }
                            }
                        }
                    }

                    match trigger {
                        PopupTrigger::InteractiveApproval { .. } => {
                            show_panel(&state_c, &widgets_c, &shared_c, false);
                        }
                        PopupTrigger::Toast { session_ids } => {
                            // Don't downgrade an open Panel into a Toast
                            let is_panel_open = {
                                let st = state_c.borrow();
                                st.visible && st.mode == OverlayMode::Panel
                            };
                            if is_panel_open {
                                render_ui(&state_c, &widgets_c, &shared_c);
                            } else {
                                show_toast(&state_c, &widgets_c, &shared_c, session_ids);
                            }
                        }
                        PopupTrigger::None => {
                            render_ui(&state_c, &widgets_c, &shared_c);
                        }
                    }
                }
            });
        }

        // Control command loop on GTK main context
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            glib::spawn_future_local(async move {
                while let Ok(cmd) = ctrl_rx.recv().await {
                    let cur_visible = state_c.borrow().visible;
                    let cur_mode = state_c.borrow().mode;
                    match cmd {
                        ControlCmd::Toggle => {
                            if cur_visible && cur_mode == OverlayMode::Panel {
                                hide_overlay(&state_c, &widgets_c, &shared_c);
                            } else {
                                show_panel(&state_c, &widgets_c, &shared_c, false);
                            }
                        }
                        ControlCmd::Show => {
                            show_panel(&state_c, &widgets_c, &shared_c, false);
                        }
                        ControlCmd::Hide => {
                            hide_overlay(&state_c, &widgets_c, &shared_c);
                        }
                    }
                }
            });
        }
    });

    let empty_args: [&str; 0] = [];
    app.run_with_args(&empty_args);
}

fn load_css() {
    let provider = gtk4::CssProvider::new();
    provider.load_from_data(include_str!("style.css"));
    if let Some(display) = gdk::Display::default() {
        gtk4::style_context_add_provider_for_display(
            &display,
            &provider,
            gtk4::STYLE_PROVIDER_PRIORITY_APPLICATION,
        );
    }
}

fn detect_dark_mode(theme_mode: &str) -> bool {
    match theme_mode {
        "dark" => return true,
        "light" => return false,
        _ => {}
    }
    if let Some(settings) = gtk4::Settings::default() {
        if settings.is_gtk_application_prefer_dark_theme() {
            return true;
        }
    }
    if let Ok(out) = Command::new("gsettings")
        .args(["get", "org.gnome.desktop.interface", "color-scheme"])
        .output()
    {
        if out.status.success() {
            let stdout = String::from_utf8_lossy(&out.stdout);
            if stdout.contains("prefer-dark") {
                return true;
            }
        }
    }
    false
}

fn apply_theme_class(window: &gtk4::ApplicationWindow, theme_mode: &str) {
    if detect_dark_mode(theme_mode) {
        window.add_css_class("theme-dark");
    } else {
        window.remove_css_class("theme-dark");
    }
}

fn configure_window_mode(window: &gtk4::ApplicationWindow, mode: OverlayMode) {
    match mode {
        OverlayMode::Toast => {
            window.add_css_class("mode-toast");
            window.set_anchor(Edge::Top, true);
            window.set_anchor(Edge::Bottom, false);
            window.set_anchor(Edge::Left, false);
            window.set_anchor(Edge::Right, false);
            window.set_keyboard_mode(KeyboardMode::None);
        }
        OverlayMode::Panel => {
            window.remove_css_class("mode-toast");
            window.set_anchor(Edge::Top, true);
            window.set_anchor(Edge::Bottom, true);
            window.set_anchor(Edge::Left, true);
            window.set_anchor(Edge::Right, true);
            window.set_keyboard_mode(KeyboardMode::OnDemand);
        }
    }
}

fn schedule_toast_autohide(
    state: &Rc<RefCell<UiState>>,
    widgets: &UiWidgets,
    shared_status: &Arc<Mutex<String>>,
) {
    let (secs, generation) = {
        let mut st = state.borrow_mut();
        st.auto_hide_generation = st.auto_hide_generation.wrapping_add(1);
        (st.config.auto_hide_secs, st.auto_hide_generation)
    };
    if secs == 0 {
        widgets.toast_countdown_label.set_text("常驻提醒");
        return;
    }
    widgets
        .toast_countdown_label
        .set_text(&format!("{secs}秒后自动收起"));

    let state_c = state.clone();
    let widgets_c = widgets.clone();
    let shared_c = shared_status.clone();
    glib::timeout_add_local_once(Duration::from_secs(secs), move || {
        let should_hide = {
            let st = state_c.borrow();
            st.visible
                && st.mode == OverlayMode::Toast
                && !st.showing_settings
                && !st.pointer_inside_panel
                && st.auto_hide_generation == generation
        };
        if should_hide {
            hide_overlay(&state_c, &widgets_c, &shared_c);
        }
    });
}

fn show_toast(
    state: &Rc<RefCell<UiState>>,
    widgets: &UiWidgets,
    shared_status: &Arc<Mutex<String>>,
    session_ids: Vec<String>,
) {
    {
        let mut st = state.borrow_mut();
        st.visible = true;
        st.mode = OverlayMode::Toast;
        st.showing_settings = false;
        st.toast_session_ids = session_ids;
    }
    configure_window_mode(&widgets.window, OverlayMode::Toast);
    render_ui(state, widgets, shared_status);
    widgets.window.set_visible(true);
    widgets.window.present();
    schedule_toast_autohide(state, widgets, shared_status);
    sync_shared_status(state, shared_status);
}

fn show_panel(
    state: &Rc<RefCell<UiState>>,
    widgets: &UiWidgets,
    shared_status: &Arc<Mutex<String>>,
    open_settings: bool,
) {
    {
        let mut st = state.borrow_mut();
        st.visible = true;
        st.mode = OverlayMode::Panel;
        st.showing_settings = open_settings;
        st.toast_session_ids.clear();
        st.auto_hide_generation = st.auto_hide_generation.wrapping_add(1);
    }
    configure_window_mode(&widgets.window, OverlayMode::Panel);
    render_ui(state, widgets, shared_status);
    widgets.window.set_visible(true);
    widgets.window.present();
    sync_shared_status(state, shared_status);
}

fn hide_overlay(
    state: &Rc<RefCell<UiState>>,
    widgets: &UiWidgets,
    shared_status: &Arc<Mutex<String>>,
) {
    {
        let mut st = state.borrow_mut();
        st.visible = false;
        st.showing_settings = false;
        st.pointer_inside_panel = false;
        st.toast_session_ids.clear();
        st.auto_hide_generation = st.auto_hide_generation.wrapping_add(1);
    }
    widgets.window.set_keyboard_mode(KeyboardMode::None);
    widgets.window.set_visible(false);
    sync_shared_status(state, shared_status);
}

fn sync_shared_status(state: &Rc<RefCell<UiState>>, shared_status: &Arc<Mutex<String>>) {
    let st = state.borrow();
    let (_, counts) = project_cards(&st.snapshot, st.current_tab);
    let json = serde_json::json!({
        "version": env!("CARGO_PKG_VERSION"),
        "connected": st.connected,
        "visible": st.visible,
        "mode": if st.mode == OverlayMode::Toast { "toast" } else { "panel" },
        "sessions": counts.all,
        "running": counts.running,
        "waiting": counts.waiting,
        "completed": counts.completed,
    })
    .to_string();
    if let Ok(mut guard) = shared_status.lock() {
        *guard = json.clone();
    }
    let status_path = default_status_file_path();
    if let Some(parent) = status_path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let tmp_path = status_path.with_extension("json.tmp");
    if std::fs::write(&tmp_path, json.as_bytes()).is_ok() {
        let _ = std::fs::rename(&tmp_path, &status_path);
    }
}

fn dot_class_for_status(status: &str) -> &'static str {
    match status {
        "waiting_approval" | "waiting_answer" => "dot-waiting",
        "running" => "dot-running",
        "completed" => "dot-completed",
        "failed" | "error" => "dot-failed",
        _ => "dot-idle",
    }
}

fn status_chip_info(status: &str) -> (&'static str, &'static str) {
    match status {
        "running" => ("进行中", "chip-running"),
        "completed" => ("已完成", "chip-completed"),
        "waiting_approval" => ("等待审批", "chip-waiting"),
        "waiting_answer" => ("等待回答", "chip-waiting"),
        "failed" | "error" => ("意外失败", "chip-failed"),
        "cancelled" => ("已暂停", "chip-idle"),
        _ => ("空闲", "chip-idle"),
    }
}

fn render_ui(
    state: &Rc<RefCell<UiState>>,
    widgets: &UiWidgets,
    shared_status: &Arc<Mutex<String>>,
) {
    let (
        connected,
        current_tab,
        cards,
        counts,
        daemon_sock,
        mode,
        showing_settings,
        toast_ids,
        show_output,
        theme_mode,
    ) = {
        let st = state.borrow();
        let tab = if st.mode == OverlayMode::Toast {
            FilterTab::All
        } else {
            st.current_tab
        };
        let (cards, counts) = project_cards(&st.snapshot, tab);
        (
            st.connected,
            st.current_tab,
            cards,
            counts,
            st.daemon_sock.clone(),
            st.mode,
            st.showing_settings,
            st.toast_session_ids.clone(),
            st.config.show_output_summary,
            st.config.theme_mode.clone(),
        )
    };

    apply_theme_class(&widgets.window, &theme_mode);

    let is_toast = mode == OverlayMode::Toast && !showing_settings;
    widgets.top_bar.set_visible(!is_toast);
    widgets.toast_bar.set_visible(is_toast);
    widgets
        .footer_hint
        .set_visible(!is_toast && !showing_settings);

    if showing_settings {
        widgets.settings_btn.add_css_class("active");
    } else {
        widgets.settings_btn.remove_css_class("active");
    }

    if connected {
        widgets.conn_dot.remove_css_class("conn-dot-offline");
        widgets.conn_dot.add_css_class("conn-dot-online");
        widgets
            .conn_dot
            .set_tooltip_text(Some("已连接到 agent-sentineld.sock"));
    } else {
        widgets.conn_dot.remove_css_class("conn-dot-online");
        widgets.conn_dot.add_css_class("conn-dot-offline");
        widgets
            .conn_dot
            .set_tooltip_text(Some("守护进程离线，正在重连..."));
    }

    widgets.tab_all.set_label(&format!("全部 {}", counts.all));
    widgets
        .tab_running
        .set_label(&format!("进行中 {}", counts.running));
    widgets
        .tab_completed
        .set_label(&format!("已完成 {}", counts.completed));
    widgets
        .tab_waiting
        .set_label(&format!("等待审批 {}", counts.waiting));

    for (btn, tab) in [
        (&widgets.tab_all, FilterTab::All),
        (&widgets.tab_running, FilterTab::Running),
        (&widgets.tab_completed, FilterTab::Completed),
        (&widgets.tab_waiting, FilterTab::Waiting),
    ] {
        if tab == current_tab {
            btn.add_css_class("active");
        } else {
            btn.remove_css_class("active");
        }
    }

    while let Some(child) = widgets.cards_box.first_child() {
        widgets.cards_box.remove(&child);
    }

    if showing_settings {
        let settings_view = build_settings_view(state, widgets, shared_status);
        widgets.cards_box.append(&settings_view);
        sync_shared_status(state, shared_status);
        return;
    }

    let visible_cards: Vec<SessionCardView> = if is_toast && !toast_ids.is_empty() {
        let filtered: Vec<SessionCardView> = cards
            .iter()
            .filter(|c| toast_ids.contains(&c.session_id))
            .cloned()
            .collect();
        if filtered.is_empty() {
            cards
        } else {
            filtered
        }
    } else {
        cards
    };

    if visible_cards.is_empty() {
        let empty = gtk4::Label::new(Some(if connected {
            "当前分类下暂无活跃 AI 会话"
        } else {
            "正在等待 agent-sentineld.sock 守护进程连接..."
        }));
        empty.add_css_class("empty-state");
        empty.set_halign(gtk4::Align::Center);
        widgets.cards_box.append(&empty);
    } else {
        // Group cards by provider_label preserving priority order
        let mut groups: Vec<(String, Vec<SessionCardView>)> = Vec::new();
        for card in visible_cards {
            if let Some((_, list)) = groups
                .iter_mut()
                .find(|(label, _)| label == &card.provider_label)
            {
                list.push(card);
            } else {
                groups.push((card.provider_label.clone(), vec![card]));
            }
        }

        for (group_label, group_cards) in groups {
            if !is_toast {
                let best_status = group_cards
                    .iter()
                    .min_by_key(|c| status_priority(&c.effective_status))
                    .map(|c| c.effective_status.as_str())
                    .unwrap_or("idle");

                let group_header = gtk4::Box::new(gtk4::Orientation::Horizontal, 6);
                group_header.add_css_class("group-header-row");
                let dot = gtk4::Box::new(gtk4::Orientation::Horizontal, 0);
                dot.add_css_class("group-dot");
                dot.add_css_class(dot_class_for_status(best_status));
                dot.set_valign(gtk4::Align::Center);

                let header_label =
                    gtk4::Label::new(Some(&format!("{} ({})", group_label, group_cards.len())));
                header_label.add_css_class("group-title");
                header_label.set_xalign(0.0);

                group_header.append(&dot);
                group_header.append(&header_label);
                widgets.cards_box.append(&group_header);
            }

            for card in &group_cards {
                let row = build_session_card(
                    card,
                    &daemon_sock,
                    show_output,
                    state,
                    widgets,
                    shared_status,
                );
                widgets.cards_box.append(&row);
            }
        }
    }

    sync_shared_status(state, shared_status);
}

fn build_settings_view(
    state: &Rc<RefCell<UiState>>,
    widgets: &UiWidgets,
    shared_status: &Arc<Mutex<String>>,
) -> gtk4::Box {
    let root_box = gtk4::Box::new(gtk4::Orientation::Vertical, 10);

    let card = gtk4::Box::new(gtk4::Orientation::Vertical, 12);
    card.add_css_class("settings-card");

    // 1. Auto-hide seconds stepper
    {
        let row = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
        let labels = gtk4::Box::new(gtk4::Orientation::Vertical, 1);
        labels.set_hexpand(true);
        let t = gtk4::Label::new(Some("自动弹窗停留时间"));
        t.add_css_class("settings-row-title");
        t.set_xalign(0.0);
        let d = gtk4::Label::new(Some("默认 3 秒自动收起（设为 0 表示常驻不自动收起）"));
        d.add_css_class("settings-row-desc");
        d.set_xalign(0.0);
        labels.append(&t);
        labels.append(&d);

        let cur_secs = state.borrow().config.auto_hide_secs;
        let dec_btn = gtk4::Button::with_label("−");
        dec_btn.add_css_class("tab-btn");
        let val_lbl = gtk4::Label::new(Some(&if cur_secs == 0 {
            "常驻".to_string()
        } else {
            format!("{cur_secs}s")
        }));
        val_lbl.add_css_class("settings-row-title");
        val_lbl.set_width_request(36);
        let inc_btn = gtk4::Button::with_label("+");
        inc_btn.add_css_class("tab-btn");

        {
            let state_c = state.clone();
            let val_c = val_lbl.clone();
            dec_btn.connect_clicked(move |_| {
                let mut st = state_c.borrow_mut();
                st.config.auto_hide_secs = st.config.auto_hide_secs.saturating_sub(1);
                let s = st.config.auto_hide_secs;
                save_config(&st.config);
                val_c.set_text(&if s == 0 {
                    "常驻".to_string()
                } else {
                    format!("{s}s")
                });
            });
        }
        {
            let state_c = state.clone();
            let val_c = val_lbl.clone();
            inc_btn.connect_clicked(move |_| {
                let mut st = state_c.borrow_mut();
                st.config.auto_hide_secs = (st.config.auto_hide_secs + 1).min(15);
                let s = st.config.auto_hide_secs;
                save_config(&st.config);
                val_c.set_text(&format!("{s}s"));
            });
        }

        row.append(&labels);
        row.append(&dec_btn);
        row.append(&val_lbl);
        row.append(&inc_btn);
        card.append(&row);
    }

    // 2. Toggle switches
    type ToggleHandler = Box<dyn Fn(&mut UiConfig, bool)>;
    let make_switch_row = |title: &str, desc: &str, initial: bool, on_toggle: ToggleHandler| {
        let row = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
        let labels = gtk4::Box::new(gtk4::Orientation::Vertical, 1);
        labels.set_hexpand(true);
        let t = gtk4::Label::new(Some(title));
        t.add_css_class("settings-row-title");
        t.set_xalign(0.0);
        let d = gtk4::Label::new(Some(desc));
        d.add_css_class("settings-row-desc");
        d.set_xalign(0.0);
        labels.append(&t);
        labels.append(&d);

        let sw = gtk4::Switch::new();
        sw.set_active(initial);
        sw.set_valign(gtk4::Align::Center);
        let state_c = state.clone();
        sw.connect_state_set(move |_, active| {
            let mut st = state_c.borrow_mut();
            on_toggle(&mut st.config, active);
            save_config(&st.config);
            glib::Propagation::Proceed
        });

        row.append(&labels);
        row.append(&sw);
        row
    };

    let cfg_snap = state.borrow().config.clone();
    card.append(&make_switch_row(
        "任务完成时自动弹出",
        "无论当前是否聚焦在 Agent 窗口均在顶栏下方弹出提醒",
        cfg_snap.popup_on_complete,
        Box::new(|c, v| c.popup_on_complete = v),
    ));
    card.append(&make_switch_row(
        "非 Agent 窗口聚焦时意外中断弹出",
        "切换至浏览器等其他窗口期间若任务异常失败或中断则弹窗提示",
        cfg_snap.popup_on_interrupt_unfocused,
        Box::new(|c, v| c.popup_on_interrupt_unfocused = v),
    ));
    card.append(&make_switch_row(
        "显示输出结果摘要",
        "关闭时卡片仅保留「工程：会话名」与「你的输入」",
        cfg_snap.show_output_summary,
        Box::new(|c, v| c.show_output_summary = v),
    ));
    card.append(&make_switch_row(
        "启用 Agent Sentinel 专属提示音",
        "状态切换时播放独立合成的 PipeWire 和弦提示音",
        cfg_snap.sound_enabled,
        Box::new(|c, v| c.sound_enabled = v),
    ));

    // 3. Sound audition row
    {
        let row = gtk4::Box::new(gtk4::Orientation::Horizontal, 6);
        let lbl = gtk4::Label::new(Some("试听提示音"));
        lbl.add_css_class("settings-row-title");
        lbl.set_hexpand(true);
        lbl.set_xalign(0.0);
        row.append(&lbl);

        for (label, kind) in [
            ("完成音", SoundKind::Complete),
            ("审批音", SoundKind::Attention),
            ("失败音", SoundKind::Error),
        ] {
            let btn = gtk4::Button::with_label(label);
            btn.add_css_class("tab-btn");
            btn.connect_clicked(move |_| {
                play_sound_async(kind);
            });
            row.append(&btn);
        }
        card.append(&row);
    }

    // 4. Theme mode selector
    {
        let row = gtk4::Box::new(gtk4::Orientation::Horizontal, 6);
        let lbl = gtk4::Label::new(Some("外观主题"));
        lbl.add_css_class("settings-row-title");
        lbl.set_hexpand(true);
        lbl.set_xalign(0.0);
        row.append(&lbl);

        for (label, mode_val) in [("跟随系统", "system"), ("浅色", "light"), ("深色", "dark")]
        {
            let btn = gtk4::Button::with_label(label);
            btn.add_css_class("tab-btn");
            if cfg_snap.theme_mode == mode_val {
                btn.add_css_class("active");
            }
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            btn.connect_clicked(move |_| {
                {
                    let mut st = state_c.borrow_mut();
                    st.config.theme_mode = mode_val.to_string();
                    save_config(&st.config);
                }
                render_ui(&state_c, &widgets_c, &shared_c);
            });
            row.append(&btn);
        }
        card.append(&row);
    }

    root_box.append(&card);

    // 5. Per-agent desktop-first notification & path configuration card
    let agents_card = gtk4::Box::new(gtk4::Orientation::Vertical, 10);
    agents_card.add_css_class("settings-card");

    let agents_header = gtk4::Label::new(Some("Agent 通知与路径适配（优先桌面端）"));
    agents_header.add_css_class("settings-row-title");
    agents_header.set_xalign(0.0);
    agents_card.append(&agents_header);

    let agents_sub = gtk4::Label::new(Some(
        "开启/关闭对应 Agent 通知，或选择桌面端数据目录实时监听会话",
    ));
    agents_sub.add_css_class("settings-row-desc");
    agents_sub.set_xalign(0.0);
    agents_card.append(&agents_sub);

    type AgentSpec<'a> = (
        &'a str,
        AgentWatchConfig,
        fn(&mut UiConfig) -> &mut AgentWatchConfig,
    );
    let agent_specs: [AgentSpec<'_>; 5] = [
        (
            "Antigravity (AGY 桌面端)",
            cfg_snap.agents.agy.clone(),
            |c| &mut c.agents.agy,
        ),
        (
            "Claude (优先桌面端)",
            cfg_snap.agents.claude.clone(),
            |c| &mut c.agents.claude,
        ),
        (
            "Codex (优先桌面端)",
            cfg_snap.agents.codex.clone(),
            |c| &mut c.agents.codex,
        ),
        ("Pi Agent", cfg_snap.agents.pi.clone(), |c| &mut c.agents.pi),
        ("OpenCode", cfg_snap.agents.opencode.clone(), |c| {
            &mut c.agents.opencode
        }),
    ];

    for (title, agent_cfg, accessor) in agent_specs {
        let block = gtk4::Box::new(gtk4::Orientation::Vertical, 5);

        let top = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
        let title_lbl = gtk4::Label::new(Some(title));
        title_lbl.add_css_class("settings-row-title");
        title_lbl.set_xalign(0.0);
        title_lbl.set_hexpand(true);

        let is_desktop = agent_cfg.priority_mode != "cli";
        let prio_btn = gtk4::Button::with_label(if is_desktop {
            "桌面端优先"
        } else {
            "CLI 优先"
        });
        prio_btn.add_css_class("priority-badge");
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            prio_btn.connect_clicked(move |_| {
                {
                    let mut st = state_c.borrow_mut();
                    let entry = accessor(&mut st.config);
                    entry.priority_mode = if entry.priority_mode == "cli" {
                        "desktop".to_string()
                    } else {
                        "cli".to_string()
                    };
                    save_config(&st.config);
                }
                render_ui(&state_c, &widgets_c, &shared_c);
            });
        }

        let sw = gtk4::Switch::new();
        sw.set_active(agent_cfg.enabled);
        sw.set_valign(gtk4::Align::Center);
        {
            let state_c = state.clone();
            sw.connect_state_set(move |_, active| {
                let mut st = state_c.borrow_mut();
                accessor(&mut st.config).enabled = active;
                save_config(&st.config);
                glib::Propagation::Proceed
            });
        }

        top.append(&title_lbl);
        top.append(&prio_btn);
        top.append(&sw);
        block.append(&top);

        let bottom = gtk4::Box::new(gtk4::Orientation::Horizontal, 6);
        let path_lbl = gtk4::Label::new(Some(&agent_cfg.path));
        path_lbl.add_css_class("agent-path-label");
        path_lbl.set_xalign(0.0);
        path_lbl.set_hexpand(true);
        path_lbl.set_ellipsize(gtk4::pango::EllipsizeMode::Start);
        path_lbl.set_tooltip_text(Some(&agent_cfg.path));

        let pick_btn = gtk4::Button::with_label("选择路径");
        pick_btn.add_css_class("tab-btn");
        {
            let state_c = state.clone();
            let widgets_c = widgets.clone();
            let shared_c = shared_status.clone();
            let cur_path = agent_cfg.path.clone();
            let dialog_title = format!("选择 {title} 数据目录");
            pick_btn.connect_clicked(move |_| {
                let mut builder = gtk4::FileDialog::builder().title(&dialog_title).modal(true);
                let init_path = PathBuf::from(&cur_path);
                if init_path.is_dir() {
                    builder = builder.initial_folder(&gio::File::for_path(&init_path));
                }
                let dialog = builder.build();
                let state_inner = state_c.clone();
                let widgets_inner = widgets_c.clone();
                let shared_inner = shared_c.clone();
                dialog.select_folder(None::<&gtk4::Window>, gio::Cancellable::NONE, move |res| {
                    if let Ok(file) = res {
                        if let Some(chosen) = file.path() {
                            {
                                let mut st = state_inner.borrow_mut();
                                accessor(&mut st.config).path =
                                    chosen.to_string_lossy().to_string();
                                save_config(&st.config);
                            }
                            render_ui(&state_inner, &widgets_inner, &shared_inner);
                        }
                    }
                });
            });
        }

        bottom.append(&path_lbl);
        bottom.append(&pick_btn);
        block.append(&bottom);
        agents_card.append(&block);
    }

    // GitHub Actions (REST API)
    {
        let block = gtk4::Box::new(gtk4::Orientation::Vertical, 5);

        let top = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
        let title_lbl = gtk4::Label::new(Some("GitHub Actions (REST API)"));
        title_lbl.add_css_class("settings-row-title");
        title_lbl.set_xalign(0.0);
        title_lbl.set_hexpand(true);

        let sw = gtk4::Switch::new();
        sw.set_active(cfg_snap.agents.github_actions.enabled);
        sw.set_valign(gtk4::Align::Center);
        {
            let state_c = state.clone();
            sw.connect_state_set(move |_, active| {
                let mut st = state_c.borrow_mut();
                st.config.agents.github_actions.enabled = active;
                save_config(&st.config);
                glib::Propagation::Proceed
            });
        }

        top.append(&title_lbl);
        top.append(&sw);
        block.append(&top);

        let bottom = gtk4::Box::new(gtk4::Orientation::Horizontal, 6);
        let entry = gtk4::Entry::new();
        entry.add_css_class("question-entry");
        entry.set_hexpand(true);
        entry.set_placeholder_text(Some(
            "owner/repo（多个用逗号分隔，如 Lusty1455/agent-sentinel）",
        ));
        entry.set_text(&cfg_snap.agents.github_actions.path);
        {
            let state_c = state.clone();
            entry.connect_changed(move |e| {
                let mut st = state_c.borrow_mut();
                st.config.agents.github_actions.path = e.text().trim().to_string();
                save_config(&st.config);
            });
        }
        bottom.append(&entry);
        block.append(&bottom);
        agents_card.append(&block);
    }

    agents_card.append(&make_switch_row(
        "其他 CLI Agent 通知",
        "控制 Gemini CLI / Agents Spy / Cursor 等其余 CLI 的弹窗与提示音",
        cfg_snap.agents.other_cli,
        Box::new(|c, v| c.agents.other_cli = v),
    ));

    root_box.append(&agents_card);

    // Back button
    let footer_row = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
    let spacer = gtk4::Box::new(gtk4::Orientation::Horizontal, 0);
    spacer.set_hexpand(true);
    let back_btn = gtk4::Button::with_label("返回会话列表");
    back_btn.add_css_class("btn-clear");
    {
        let state_c = state.clone();
        let widgets_c = widgets.clone();
        let shared_c = shared_status.clone();
        back_btn.connect_clicked(move |_| {
            state_c.borrow_mut().showing_settings = false;
            render_ui(&state_c, &widgets_c, &shared_c);
        });
    }
    footer_row.append(&spacer);
    footer_row.append(&back_btn);
    root_box.append(&footer_row);

    root_box
}

fn build_session_card(
    card: &SessionCardView,
    daemon_sock: &Path,
    show_output: bool,
    state: &Rc<RefCell<UiState>>,
    widgets: &UiWidgets,
    shared_status: &Arc<Mutex<String>>,
) -> gtk4::Box {
    let container = gtk4::Box::new(gtk4::Orientation::Vertical, 8);
    container.add_css_class("session-card");
    match card.effective_status.as_str() {
        "waiting_approval" | "waiting_answer" => container.add_css_class("waiting"),
        "running" => container.add_css_class("running"),
        "failed" | "error" => container.add_css_class("failed"),
        _ => {}
    }

    // Horizontal clickable body container (physically isolated from action buttons below)
    let body_row = gtk4::Box::new(gtk4::Orientation::Horizontal, 12);

    // Left: 42x42 icon container
    let icon_box = gtk4::Box::new(gtk4::Orientation::Vertical, 0);
    icon_box.add_css_class("icon-box");
    icon_box.set_size_request(42, 42);
    icon_box.set_halign(gtk4::Align::Center);
    icon_box.set_valign(gtk4::Align::Center);

    if let Some(icon_path) =
        icon_path_for_provider(&card.provider_key, card.terminal_app.as_deref())
    {
        let img = gtk4::Image::from_file(&icon_path);
        img.set_pixel_size(24);
        img.set_halign(gtk4::Align::Center);
        img.set_valign(gtk4::Align::Center);
        img.set_hexpand(true);
        img.set_vexpand(true);
        icon_box.append(&img);
    } else {
        let initial = card
            .provider_label
            .chars()
            .next()
            .unwrap_or('A')
            .to_string();
        let fallback = gtk4::Label::new(Some(&initial));
        fallback.add_css_class("icon-fallback-text");
        fallback.set_halign(gtk4::Align::Center);
        fallback.set_valign(gtk4::Align::Center);
        fallback.set_hexpand(true);
        fallback.set_vexpand(true);
        icon_box.append(&fallback);
    }

    // Center:
    // Row 1: projects名字：conversation窗口名字 + 状态标签
    // Row 2: > 我提出的会话窗口的输入
    // Row 3 (optional): only shown for waiting/failed or when show_output_summary is enabled
    let center_col = gtk4::Box::new(gtk4::Orientation::Vertical, 3);
    center_col.set_hexpand(true);
    center_col.set_valign(gtk4::Align::Center);

    let header_line = if card.project_name.eq_ignore_ascii_case(&card.title)
        || card.title == "等待下一步指令"
    {
        card.project_name.clone()
    } else {
        format!("{}：{}", card.project_name, card.title)
    };

    let name_row = gtk4::Box::new(gtk4::Orientation::Horizontal, 6);
    let project_conv_label = gtk4::Label::new(Some(&header_line));
    project_conv_label.add_css_class("project-conv-title");
    project_conv_label.set_xalign(0.0);
    project_conv_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
    name_row.append(&project_conv_label);

    let (chip_text, chip_class) = status_chip_info(&card.effective_status);
    let status_chip = gtk4::Label::new(Some(chip_text));
    status_chip.add_css_class("status-chip");
    status_chip.add_css_class(chip_class);
    status_chip.set_valign(gtk4::Align::Center);
    name_row.append(&status_chip);
    center_col.append(&name_row);

    let user_input_label = gtk4::Label::new(Some(&format!("> {}", card.user_input)));
    user_input_label.add_css_class("card-user-input");
    user_input_label.set_xalign(0.0);
    user_input_label.set_wrap(true);
    user_input_label.set_lines(2);
    user_input_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
    center_col.append(&user_input_label);

    let needs_attention_line = matches!(
        card.effective_status.as_str(),
        "waiting_approval" | "waiting_answer" | "failed" | "error"
    );
    if show_output || needs_attention_line {
        let summary_label = gtk4::Label::new(Some(&format!("$ {}", card.summary_text)));
        summary_label.add_css_class("card-summary");
        match card.effective_status.as_str() {
            "waiting_approval" | "waiting_answer" => summary_label.add_css_class("waiting-text"),
            "failed" | "error" => summary_label.add_css_class("failed-text"),
            _ => {}
        }
        summary_label.set_xalign(0.0);
        summary_label.set_wrap(true);
        summary_label.set_lines(2);
        summary_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        center_col.append(&summary_label);
    }

    // Right: PID + elapsed time on top, terminal app chip on bottom
    let right_col = gtk4::Box::new(gtk4::Orientation::Vertical, 6);
    right_col.set_halign(gtk4::Align::End);
    right_col.set_valign(gtk4::Align::Fill);

    let mut meta_parts: Vec<String> = Vec::new();
    if let Some(pid) = card.terminal_pid {
        meta_parts.push(format!("PID {pid}"));
    }
    if !card.elapsed_label.is_empty() {
        meta_parts.push(card.elapsed_label.clone());
    }
    let meta_label = gtk4::Label::new(Some(&meta_parts.join("  ")));
    meta_label.add_css_class("meta-text");
    meta_label.set_xalign(1.0);
    right_col.append(&meta_label);

    let right_spacer = gtk4::Box::new(gtk4::Orientation::Vertical, 0);
    right_spacer.set_vexpand(true);
    right_col.append(&right_spacer);

    if let Some(app_name) = card
        .terminal_app
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        let app_chip = gtk4::Label::new(Some(&format!("{app_name} ↗")));
        app_chip.add_css_class("app-chip");
        app_chip.set_halign(gtk4::Align::End);
        right_col.append(&app_chip);
    }

    body_row.append(&icon_box);
    body_row.append(&center_col);
    body_row.append(&right_col);

    // Clicking body_row focuses the session window and hides the overlay
    let body_click = gtk4::GestureClick::new();
    {
        let sid = card.session_id.clone();
        let sock = daemon_sock.to_path_buf();
        let state_c = state.clone();
        let widgets_c = widgets.clone();
        let shared_c = shared_status.clone();
        body_click.connect_released(move |_, _, _, _| {
            send_rpc_async(
                sock.clone(),
                "focus_session",
                serde_json::json!({ "session_id": sid }),
            );
            hide_overlay(&state_c, &widgets_c, &shared_c);
        });
    }
    body_row.add_controller(body_click);
    container.append(&body_row);

    // Separate action bar (click-isolated from body_row)
    if let Some(inter) = card.open_interaction.as_ref() {
        let action_row = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
        action_row.set_margin_top(2);

        if inter.kind == "question" {
            let entry = gtk4::Entry::new();
            entry.add_css_class("question-entry");
            entry.set_placeholder_text(Some("输入回复内容..."));
            entry.set_hexpand(true);
            if let Some(draft) = state.borrow().draft_answers.get(&inter.interaction_id) {
                entry.set_text(draft);
            }
            {
                let state_c = state.clone();
                let iid = inter.interaction_id.clone();
                entry.connect_changed(move |e| {
                    state_c
                        .borrow_mut()
                        .draft_answers
                        .insert(iid.clone(), e.text().to_string());
                });
            }

            let submit_btn = gtk4::Button::with_label("提交");
            submit_btn.add_css_class("btn-approve");
            {
                let sock = daemon_sock.to_path_buf();
                let iid = inter.interaction_id.clone();
                let entry_c = entry.clone();
                let state_c = state.clone();
                submit_btn.connect_clicked(move |_| {
                    let answer = entry_c.text().trim().to_string();
                    if answer.is_empty() {
                        return;
                    }
                    state_c.borrow_mut().draft_answers.remove(&iid);
                    send_rpc_async(
                        sock.clone(),
                        "interaction_respond",
                        serde_json::json!({
                            "interaction_id": iid,
                            "action": "answer",
                            "answer": answer,
                        }),
                    );
                });
            }

            let reject_btn = gtk4::Button::with_label("拒绝");
            reject_btn.add_css_class("btn-deny");
            {
                let sock = daemon_sock.to_path_buf();
                let iid = inter.interaction_id.clone();
                let state_c = state.clone();
                reject_btn.connect_clicked(move |_| {
                    state_c.borrow_mut().draft_answers.remove(&iid);
                    send_rpc_async(
                        sock.clone(),
                        "interaction_respond",
                        serde_json::json!({
                            "interaction_id": iid,
                            "action": "deny",
                            "answer": null,
                        }),
                    );
                });
            }

            action_row.append(&entry);
            action_row.append(&submit_btn);
            action_row.append(&reject_btn);
        } else {
            let spacer = gtk4::Box::new(gtk4::Orientation::Horizontal, 0);
            spacer.set_hexpand(true);

            let approve_btn = gtk4::Button::with_label("允许");
            approve_btn.add_css_class("btn-approve");
            {
                let sock = daemon_sock.to_path_buf();
                let iid = inter.interaction_id.clone();
                approve_btn.connect_clicked(move |_| {
                    send_rpc_async(
                        sock.clone(),
                        "interaction_respond",
                        serde_json::json!({
                            "interaction_id": iid,
                            "action": "approve",
                            "answer": null,
                        }),
                    );
                });
            }

            let deny_btn = gtk4::Button::with_label("拒绝");
            deny_btn.add_css_class("btn-deny");
            {
                let sock = daemon_sock.to_path_buf();
                let iid = inter.interaction_id.clone();
                deny_btn.connect_clicked(move |_| {
                    send_rpc_async(
                        sock.clone(),
                        "interaction_respond",
                        serde_json::json!({
                            "interaction_id": iid,
                            "action": "deny",
                            "answer": null,
                        }),
                    );
                });
            }

            action_row.append(&spacer);
            action_row.append(&approve_btn);
            action_row.append(&deny_btn);
        }
        container.append(&action_row);
    } else if card.can_acknowledge_clear {
        let action_row = gtk4::Box::new(gtk4::Orientation::Horizontal, 8);
        action_row.set_margin_top(2);
        let spacer = gtk4::Box::new(gtk4::Orientation::Horizontal, 0);
        spacer.set_hexpand(true);

        let clear_btn = gtk4::Button::with_label("已阅清除");
        clear_btn.add_css_class("btn-clear");
        {
            let sock = daemon_sock.to_path_buf();
            let sid = card.session_id.clone();
            clear_btn.connect_clicked(move |_| {
                send_rpc_async(
                    sock.clone(),
                    "clear_sessions",
                    serde_json::json!({ "session_id": sid }),
                );
            });
        }
        action_row.append(&spacer);
        action_row.append(&clear_btn);
        container.append(&action_row);
    }

    container
}
