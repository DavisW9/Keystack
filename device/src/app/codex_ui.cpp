#include "codex_ui.h"
#include "linux_input.h"
#include "device_status.h"
#include "screenshot_service.h"
#include <algorithm>
#include <cerrno>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <fcntl.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

namespace {
const char alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
std::string encode(const std::string& s) {
    std::string out; unsigned int v = 0; int bits = -6;
    for (unsigned char c : s) { v = (v << 8) | c; bits += 8; while (bits >= 0) { out += alphabet[(v >> bits) & 63]; bits -= 6; } }
    if (bits > -6) out += alphabet[((v << 8) >> (bits + 8)) & 63];
    while (out.size() % 4) out += '=';
    return out;
}
std::string decode(const std::string& s) {
    std::string out; unsigned int v = 0; int bits = -8;
    for (char c : s) { const char* p = std::strchr(alphabet, c); if (c == '=' || !p) break; v = (v << 6) | (p - alphabet); bits += 6; if (bits >= 0) { out += char((v >> bits) & 255); bits -= 8; } }
    return out;
}
std::vector<std::string> split(const std::string& s) {
    std::vector<std::string> result; size_t pos = 0, end;
    while ((end = s.find('\t', pos)) != std::string::npos) { result.push_back(s.substr(pos, end-pos)); pos = end+1; }
    result.push_back(s.substr(pos));
    for (size_t i = 1; i < result.size(); ++i) result[i] = decode(result[i]);
    return result;
}
}

namespace app {
CodexUI::CodexUI(bool& running) : running_(running) {}
CodexUI::~CodexUI() {
    platform::clear_global_key_listener(key_cb, this);
    if (timer_) lv_timer_delete(timer_);
    if (input_fd_ >= 0) { send("quit"); close(input_fd_); }
    if (output_fd_ >= 0) close(output_fd_);
    if (child_ > 0) {
        int status = 0;
        pid_t result = 0;
        for (int i = 0; i < 80 && result == 0; ++i) {
            result = waitpid(child_, &status, WNOHANG);
            if (result == 0) { timespec delay{0, 50000000}; nanosleep(&delay, nullptr); }
        }
        if (result == 0) { kill(child_, SIGTERM); waitpid(child_, nullptr, 0); }
    }
    if (root_ && lv_obj_is_valid(root_)) lv_obj_delete(root_);
}
void CodexUI::start() {
    root_ = lv_obj_create(nullptr);
    lv_obj_set_style_bg_color(root_, lv_color_hex(0x05090e), 0);
    lv_obj_set_style_bg_opa(root_, LV_OPA_COVER, 0);
    lv_obj_set_style_pad_all(root_, 0, 0);
    lv_obj_clear_flag(root_, LV_OBJ_FLAG_SCROLLABLE);
    status_ = lv_label_create(root_); lv_obj_set_pos(status_, 10, 7); lv_obj_set_width(status_, 254);
    lv_obj_set_style_text_font(status_, &lv_font_montserrat_14, 0);
    lv_obj_set_style_text_color(status_, lv_color_hex(0x62c8ff), 0);
    lv_label_set_long_mode(status_, LV_LABEL_LONG_DOT);
    page_ = lv_label_create(root_); lv_obj_align(page_, LV_ALIGN_TOP_RIGHT, -10, 7);
    lv_obj_set_style_text_font(page_, &lv_font_montserrat_12, 0); lv_obj_set_style_text_color(page_, lv_color_hex(0xa6d7ff), 0);
    menu_ = lv_obj_create(root_); lv_obj_remove_style_all(menu_);
    lv_obj_set_pos(menu_, 8, 28); lv_obj_set_size(menu_, 304, 102); lv_obj_clear_flag(menu_, LV_OBJ_FLAG_SCROLLABLE);
    for (int i = 0; i < 4; ++i) {
        menu_rows_[i] = lv_obj_create(menu_); lv_obj_remove_style_all(menu_rows_[i]);
        lv_obj_set_pos(menu_rows_[i], 0, i*25); lv_obj_set_size(menu_rows_[i], 304, 23);
        lv_obj_set_style_radius(menu_rows_[i], 2, 0); lv_obj_clear_flag(menu_rows_[i], LV_OBJ_FLAG_SCROLLABLE);
        menu_labels_[i] = lv_label_create(menu_rows_[i]); lv_obj_align(menu_labels_[i], LV_ALIGN_LEFT_MID, 8, 0);
        lv_obj_set_style_text_font(menu_labels_[i], &lv_font_montserrat_14, 0);
        lv_obj_set_style_text_color(menu_labels_[i], lv_color_hex(0xc8e4ff), 0);
    }
    history_box_ = lv_obj_create(root_); lv_obj_set_pos(history_box_, 8, 28); lv_obj_set_size(history_box_, 304, 104);
    lv_obj_set_style_bg_opa(history_box_, LV_OPA_TRANSP, 0); lv_obj_set_style_border_width(history_box_, 0, 0);
    lv_obj_set_style_pad_all(history_box_, 3, 0); lv_obj_set_scrollbar_mode(history_box_, LV_SCROLLBAR_MODE_AUTO);
    history_label_ = lv_label_create(history_box_); lv_obj_set_width(history_label_, 292);
    lv_obj_set_style_text_font(history_label_, &lv_font_montserrat_12, 0);
    lv_obj_set_style_text_color(history_label_, lv_color_hex(0xc8e4ff), 0); lv_label_set_long_mode(history_label_, LV_LABEL_LONG_WRAP);
    input_ = lv_textarea_create(root_); lv_obj_set_pos(input_, 8, 29); lv_obj_set_size(input_, 304, 100);
    lv_textarea_set_one_line(input_, false); lv_textarea_set_max_length(input_, 1024);
    lv_obj_add_state(input_, LV_STATE_FOCUSED);
    lv_obj_set_style_bg_color(input_, lv_color_hex(0x07101a), 0); lv_obj_set_style_bg_opa(input_, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(input_, lv_color_hex(0x247ff5), 0); lv_obj_set_style_border_width(input_, 2, 0);
    lv_obj_set_style_radius(input_, 2, 0); lv_obj_set_style_pad_all(input_, 6, 0);
    lv_obj_set_style_text_color(input_, lv_color_hex(0xd2e9ff), 0); lv_obj_set_style_text_font(input_, &lv_font_montserrat_14, 0);
    login_panel_ = lv_obj_create(root_); lv_obj_remove_style_all(login_panel_); lv_obj_set_pos(login_panel_, 8, 28); lv_obj_set_size(login_panel_, 304, 104); lv_obj_clear_flag(login_panel_, LV_OBJ_FLAG_SCROLLABLE);
    login_qr_ = lv_qrcode_create(login_panel_); lv_qrcode_set_size(login_qr_, 100); lv_qrcode_set_dark_color(login_qr_, lv_color_hex(0x000000)); lv_qrcode_set_light_color(login_qr_, lv_color_hex(0xffffff)); lv_qrcode_set_quiet_zone(login_qr_, true); lv_obj_set_pos(login_qr_, 0, 0);
    auto* login_label = lv_label_create(login_panel_); lv_label_set_text(login_label, "Scan to sign in\n\nThen enter code:"); lv_obj_set_pos(login_label, 112, 6); lv_obj_set_width(login_label, 188); lv_label_set_long_mode(login_label, LV_LABEL_LONG_WRAP); lv_obj_set_style_text_font(login_label, &lv_font_montserrat_12, 0); lv_obj_set_style_text_color(login_label, lv_color_hex(0xc8e4ff), 0);
    login_code_ = lv_label_create(login_panel_); lv_obj_set_pos(login_code_, 112, 66); lv_obj_set_style_text_font(login_code_, &lv_font_montserrat_14, 0); lv_obj_set_style_text_color(login_code_, lv_color_hex(0x62c8ff), 0);
    auto* divider = lv_obj_create(root_); lv_obj_remove_style_all(divider); lv_obj_set_pos(divider, 8, 137); lv_obj_set_size(divider, 304, 1);
    lv_obj_set_style_bg_color(divider, lv_color_hex(0x31639a), 0); lv_obj_set_style_bg_opa(divider, LV_OPA_COVER, 0);
    hint_ = lv_label_create(root_); lv_obj_set_pos(hint_, 10, 145); lv_obj_set_width(hint_, 224); lv_label_set_long_mode(hint_, LV_LABEL_LONG_DOT); lv_obj_set_style_text_font(hint_, &lv_font_montserrat_10, 0);
    lv_obj_set_style_text_color(hint_, lv_color_hex(0xa6c5dd), 0);
    battery_ = lv_label_create(root_); lv_obj_align(battery_, LV_ALIGN_BOTTOM_RIGHT, -10, -9);
    lv_obj_set_style_text_font(battery_, &lv_font_montserrat_10, 0); lv_obj_set_style_text_color(battery_, lv_color_hex(0x72c7ff), 0);
    lv_screen_load(root_);
    platform::set_global_key_listener(key_cb, this);
    std::signal(SIGPIPE, SIG_IGN);
    const char* home = std::getenv("HOME"); project_ = home ? home : "/tmp";
    set_mode(Mode::Home); status("Starting Codex...");
#if USE_DESKTOP
    if (const char* preview = std::getenv("CARDPUTER_PREVIEW")) {
        if (std::strcmp(preview, "compose") == 0) { set_mode(Mode::Chat); lv_textarea_set_text(input_, "Write a Python script to blink an LED on an ESP32."); }
        else if (std::strcmp(preview, "response") == 0) { active_ = false; history_ = "Here's a simple ESP32 blink script:\n\nfrom machine import Pin\nfrom time import sleep\n\nled = Pin(2, Pin.OUT)\nwhile True:\n    led.toggle()\n    sleep(0.5)"; set_mode(Mode::Response); }
        else if (std::strcmp(preview, "login") == 0) { const char* url = "https://auth.openai.com/codex/device"; lv_qrcode_update(login_qr_, url, std::strlen(url)); lv_label_set_text(login_code_, "ABCD-1234"); set_mode(Mode::Login); }
        else if (std::strcmp(preview, "navcheck") == 0) {
            ready_ = true;
            key('x', false); key('x', false); key(LV_KEY_ENTER, false);
            if (mode_ != Mode::Menu) std::abort();
            key(LV_KEY_ENTER, false);
            if (mode_ != Mode::Project) std::abort();
            lv_textarea_set_text(input_, ""); key('f', false); key('x', false);
            if (std::strcmp(lv_textarea_get_text(input_), "fx") != 0) std::abort();
            key(LV_KEY_ESC, false);
            if (mode_ != Mode::Home) std::abort();
        }
    } else
#endif
    spawn();
    update_device_status();
    timer_ = lv_timer_create(timer_cb, 40, this);
}
void CodexUI::spawn() {
    int to_child[2], from_child[2];
    if (pipe(to_child) || pipe(from_child)) { status("Cannot create bridge pipes"); return; }
    child_ = fork();
    if (child_ == 0) {
        dup2(to_child[0], STDIN_FILENO); dup2(from_child[1], STDOUT_FILENO);
        close(to_child[0]); close(to_child[1]); close(from_child[0]); close(from_child[1]);
#if USE_DESKTOP
        setenv("PYTHONPATH", CARDPUTER_SOURCE_ROOT, 1);
#else
        setenv("PYTHONPATH", "/usr/lib/codex-cardputer", 1);
#endif
        execlp("python3", "python3", "-m", "codex_cardputer.bridge", static_cast<char*>(nullptr));
        _exit(127);
    }
    close(to_child[0]); close(from_child[1]);
    if (child_ < 0) { close(to_child[1]); close(from_child[0]); status("Cannot start bridge"); return; }
    input_fd_ = to_child[1]; output_fd_ = from_child[0];
    fcntl(output_fd_, F_SETFL, fcntl(output_fd_, F_GETFL) | O_NONBLOCK);
}
void CodexUI::send(const std::string& action, const std::vector<std::string>& fields) {
    if (input_fd_ < 0) return;
    std::string message = action; for (const auto& field : fields) message += "\t" + encode(field); message += '\n';
    size_t written = 0;
    while (written < message.size()) { auto n = write(input_fd_, message.data()+written, message.size()-written); if (n < 0 && errno == EINTR) continue; if (n <= 0) { status("Bridge disconnected"); return; } written += n; }
}
void CodexUI::receive() {
    char buffer[4096]; ssize_t n;
    while (output_fd_ >= 0 && (n = read(output_fd_, buffer, sizeof(buffer))) > 0) pending_output_.append(buffer, n);
    size_t end;
    while ((end = pending_output_.find('\n')) != std::string::npos) { auto line = pending_output_.substr(0, end); pending_output_.erase(0, end+1); event(split(line)); }
    if (output_fd_ >= 0 && n == 0) { close(output_fd_); output_fd_ = -1; status("Bridge stopped"); }
}
void CodexUI::append(const std::string& text) {
    history_ += text; if (history_.size() > 24000) history_.erase(0, history_.size()-24000);
    lv_label_set_text(history_label_, history_.c_str()); lv_obj_update_layout(history_box_); lv_obj_scroll_to_y(history_box_, LV_COORD_MAX, LV_ANIM_OFF);
}
void CodexUI::status(const std::string& text) {
    status_text_ = text;
    std::string title = "</>  Keystack";
    if (mode_ == Mode::Chat) title = "</>  Keystack - New Chat";
    else if (mode_ == Mode::Response) title = active_ ? "</>  Keystack - Working..." : turn_status_ == "failed" ? "</>  Keystack - Failed" : turn_status_ == "interrupted" ? "</>  Keystack - Stopped" : "</>  Keystack - Done";
    else if (mode_ != Mode::Home) title = "</>  " + text;
    lv_label_set_text(status_, title.c_str());
    if (mode_ == Mode::Response) lv_label_set_text(page_, active_ ? "3/4" : "4/4");
}
void CodexUI::hint(const char* text) { lv_label_set_text(hint_, text); }
void CodexUI::update_device_status() {
#if USE_DESKTOP
    lv_label_set_text(battery_, "");
#else
    const auto device = platform::read_device_status();
    std::string value = device.wifi_connected ? std::string(LV_SYMBOL_WIFI) + " " : "";
    if (device.battery_present) {
        value += device.battery_charging ? LV_SYMBOL_CHARGE : device.battery_percent >= 75 ? LV_SYMBOL_BATTERY_FULL : device.battery_percent >= 50 ? LV_SYMBOL_BATTERY_3 : device.battery_percent >= 25 ? LV_SYMBOL_BATTERY_2 : LV_SYMBOL_BATTERY_1;
        value += " " + std::to_string(device.battery_percent) + "%";
    }
    lv_label_set_text(battery_, value.c_str());
#endif
}
void CodexUI::render_menu() {
    std::vector<std::string> entries;
    if (mode_ == Mode::Home) entries = {"New Chat", "History", "Settings", "About"};
    else if (mode_ == Mode::Menu) entries = {"Project folder", "Sign in", "Pair computer", "Use this device", "Revoke pairing", "Install Codex", "Stop response", "Back"};
    else if (mode_ == Mode::Sessions) entries = session_names_.empty() ? std::vector<std::string>{"No saved chats", "Back"} : session_names_;
    if (entries.empty()) return;
    selected_ = std::max(0, std::min(selected_, static_cast<int>(entries.size()) - 1));
    const int first = std::max(0, selected_ - 3);
    for (int i = 0; i < 4; ++i) {
        const int index = first + i;
        if (index >= static_cast<int>(entries.size())) { lv_obj_add_flag(menu_rows_[i], LV_OBJ_FLAG_HIDDEN); continue; }
        lv_obj_remove_flag(menu_rows_[i], LV_OBJ_FLAG_HIDDEN);
        const bool selected = index == selected_;
        lv_obj_set_style_bg_color(menu_rows_[i], lv_color_hex(0x1479ef), 0);
        lv_obj_set_style_bg_opa(menu_rows_[i], selected ? LV_OPA_COVER : LV_OPA_TRANSP, 0);
        static const char* home_icons[] = {LV_SYMBOL_PLUS, LV_SYMBOL_LIST, LV_SYMBOL_SETTINGS, LV_SYMBOL_BULLET};
        std::string label = (selected ? "> " : "  ");
        if (mode_ == Mode::Home) label += std::string(home_icons[index]) + "  ";
        label += entries[index];
        lv_label_set_text(menu_labels_[i], label.c_str());
        lv_obj_set_width(menu_labels_[i], 286); lv_label_set_long_mode(menu_labels_[i], LV_LABEL_LONG_DOT);
    }
}
void CodexUI::set_mode(Mode m) {
    if (mode_ == Mode::Chat && input_ && m != Mode::Chat) draft_ = lv_textarea_get_text(input_);
    mode_ = m;
    const bool menu_mode = m == Mode::Home || m == Mode::Menu || m == Mode::Sessions;
    const bool edit_mode = m == Mode::Project || m == Mode::Chat || m == Mode::Remote || m == Mode::RemoteRevoke;
    auto show = [](lv_obj_t* object, bool visible) { if (visible) lv_obj_remove_flag(object, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(object, LV_OBJ_FLAG_HIDDEN); };
    show(menu_, menu_mode); show(input_, edit_mode); show(login_panel_, m == Mode::Login); show(history_box_, !menu_mode && !edit_mode && m != Mode::Login);
    lv_label_set_text(page_, m == Mode::Home ? "1/4" : m == Mode::Chat ? "2/4" : m == Mode::Response ? (active_ ? "3/4" : "4/4") : "");
    selected_ = 0;
    if (menu_mode) render_menu();
    if (m == Mode::Home) { status("Codex"); hint("F/X select   Enter open"); }
    if (m == Mode::Project) { lv_textarea_set_text(input_, project_.c_str()); status("Project folder"); hint("Enter open   Esc back"); }
    if (m == Mode::Chat) { lv_textarea_set_text(input_, draft_.c_str()); status("New chat"); hint("Enter send   Tab settings   Esc back"); }
    if (m == Mode::Response) { lv_label_set_text(history_label_, history_.c_str()); status(active_ ? "Generating" : "Done"); hint(active_ ? "Receiving... F/X scroll" : "Enter reply   F/X scroll   Esc home"); }
    if (m == Mode::Menu) { status("Settings"); hint("F/X select   Enter open   Esc back"); }
    if (m == Mode::About) { lv_label_set_text(history_label_, "Keystack v0.0.5~beta1\n\nA keyboard-first Codex client.\nLocal sessions or a paired computer.\n\nEsc to go back."); status("About"); hint("Esc back"); }
    if (m == Mode::Approval) { status("Approval requested"); hint("Y approve   N deny   F/X scroll"); }
    if (m == Mode::Login) { status("Sign in"); hint("Scan QR, enter code   Esc back"); }
    if (m == Mode::Sessions) { status("History"); hint("F/X select   Enter open   Esc back"); }
    if (m == Mode::Remote) { status("Computer: user@host"); lv_textarea_set_text(input_, remote_.c_str()); hint("Enter review pairing   Esc back"); }
    if (m == Mode::RemoteRevoke) { status("Revoke host: user@host"); lv_textarea_set_text(input_, remote_.c_str()); hint("Enter revoke trust   Esc back"); }
    if (m == Mode::PairReview) { status("Verify host fingerprint"); hint("Y trust   N cancel   F/X scroll"); }
    if (m == Mode::Paired) { status("Add public key on computer"); hint("C connect   R revoke trust   Esc back"); }
}
void CodexUI::event(const std::vector<std::string>& p) {
    if (p.empty()) return; const auto& k = p[0];
    auto field = [&](size_t i) { return i < p.size() ? p[i] : std::string(); };
    if (k == "ready") { ready_ = true; status("Enter a project folder"); }
    else if (k == "location") { ready_ = true; active_ = false; thread_id_.clear(); history_.clear(); append("Connected: " + field(1) + "\n"); project_ = field(1) == "local" ? (std::getenv("HOME") ? std::getenv("HOME") : "/tmp") : "/"; set_mode(Mode::Project); }
    else if (k == "pair-review") { remote_ = field(1); history_.clear(); append("Compare host fingerprint with the computer:\n" + field(2) + "\n\nDevice public key (add to computer authorized_keys):\n" + field(3) + "\n"); lv_obj_scroll_to_y(history_box_, 0, LV_ANIM_OFF); set_mode(Mode::PairReview); }
    else if (k == "paired") { append("\nHost trusted. Add the device public key to the computer, then press C.\n"); set_mode(Mode::Paired); }
    else if (k == "revoked") { if (field(2) == "yes") { ready_ = false; thread_id_.clear(); } append("\nHost trust removed. Also remove the device key from the computer.\n"); set_mode(Mode::Remote); }
    else if (k == "setup-required") { append("\nCodex is not available. Press TAB then K to install.\n"); status("Install Codex from the menu"); }
    else if (k == "progress") { status(field(1)); }
    else if (k == "account" && field(1) == "sign-in-required") { append("Sign in using Settings > Sign in.\n"); if (mode_ == Mode::Home) hint("Sign in from Settings"); }
    else if (k == "thread") { thread_id_ = field(1); project_ = field(2); history_.clear(); draft_.clear(); append("Session: " + project_ + "\n"); set_mode(resuming_ ? Mode::Response : Mode::Chat); resuming_ = false; status("Ready"); }
    else if (k == "turn") { active_ = true; status("Codex working..."); }
    else if (k == "sessions") { sessions_.clear(); session_names_.clear(); for (size_t i = 1; i < p.size(); ++i) { auto at = p[i].find('\n'); if (at != std::string::npos) { sessions_.push_back(p[i].substr(0, at)); session_names_.push_back(p[i].substr(at+1)); } } set_mode(Mode::Sessions); }
    else if (k == "history") { if (!field(1).empty()) append(field(1) + "\n"); }
    else if (k == "delta") { append(field(1)); }
    else if (k == "activity") { status("Working: " + field(1)); }
    else if (k == "completed") { active_ = false; turn_status_ = field(1); if (mode_ == Mode::Approval) { history_ = approval_history_; approval_queue_.clear(); } append("\n[" + field(1) + "]\n"); if (field(1) == "failed" && !field(2).empty() && field(2) != "null") append(field(2) + "\n"); if (mode_ == Mode::Approval || mode_ == Mode::Response) set_mode(Mode::Response); status("Turn " + field(1)); }
    else if (k == "approval") { if (mode_ == Mode::Approval) { approval_queue_.push_back(p); return; } approval_id_ = field(1); approval_detail_ = field(3); approval_allowed_ = field(4) == "yes"; approval_history_ = history_; history_.clear(); append("APPROVAL\n" + approval_detail_ + "\n"); lv_obj_scroll_to_y(history_box_, 0, LV_ANIM_OFF); set_mode(Mode::Approval); if (!approval_allowed_) hint("N deny   Full details unavailable"); }
    else if (k == "login") { const auto url = field(1); const auto code = field(2); if (lv_qrcode_update(login_qr_, url.data(), url.size()) == LV_RESULT_OK) { lv_label_set_text(login_code_, code.c_str()); set_mode(Mode::Login); } else { append("\nOpen " + url + "\nCode: " + code + "\n"); set_mode(Mode::Response); status("QR unavailable"); } }
    else if (k == "login-completed") { append("\nSign-in: " + field(1) + "\n"); set_mode(Mode::Home); if (field(1) == "ok") hint("Signed in   Enter to begin"); else hint("Sign-in failed   See Settings"); }
    else if (k == "error") { if (field(2) == "send" || field(2) == "disconnect") { active_ = false; turn_status_ = "failed"; } append("\nError: " + field(1) + "\n"); if (mode_ != Mode::Approval) { turn_status_ = "failed"; set_mode(Mode::Response); } status("Codex error"); }
}
bool CodexUI::key(uint32_t key, bool held) {
    if (held) { if (key == LV_KEY_ESC) running_ = false; return true; }
    const bool menu_mode = mode_ == Mode::Home || mode_ == Mode::Menu || mode_ == Mode::Sessions;
    const bool editing = mode_ == Mode::Chat || mode_ == Mode::Project || mode_ == Mode::Remote || mode_ == Mode::RemoteRevoke;
    if (!editing && (key == 'f' || key == 'F')) key = LV_KEY_UP;
    else if (!editing && (key == 'x' || key == 'X')) key = LV_KEY_DOWN;
    if (key == LV_KEY_UP || key == LV_KEY_DOWN) { if (menu_mode) { selected_ += key == LV_KEY_UP ? -1 : 1; render_menu(); } else if (mode_ != Mode::Chat && mode_ != Mode::Project && mode_ != Mode::Remote && mode_ != Mode::RemoteRevoke) lv_obj_scroll_by(history_box_, 0, key == LV_KEY_UP ? 55 : -55, LV_ANIM_OFF); return true; }
    if (key == LV_KEY_ESC) { if (mode_ == Mode::Approval) return true; set_mode(Mode::Home); return true; }
    if (key == LV_KEY_NEXT && mode_ != Mode::Approval) { set_mode(Mode::Menu); return true; }
    if (mode_ == Mode::Approval) { if (key == 'n' || (key == 'y' && approval_allowed_)) { send("approve", {approval_id_, key == 'y' ? "accept" : "decline"}); history_ = approval_history_; append(key == 'y' ? "\nApproved once\n" : "\nDenied\n"); set_mode(Mode::Response); if (!approval_queue_.empty()) { auto next = approval_queue_.front(); approval_queue_.erase(approval_queue_.begin()); event(next); } } return true; }
    if (mode_ == Mode::PairReview) { if (key == 'y') { send("pair-confirm"); status("Saving trusted host..."); } else if (key == 'n') set_mode(Mode::Remote); return true; }
    if (mode_ == Mode::Paired) { if (key == 'c') { ready_ = false; send("connect", {remote_}); status("Connecting over SSH..."); } else if (key == 'r') send("pair-revoke", {remote_}); return true; }
    if (mode_ == Mode::Home && key == LV_KEY_ENTER) {
        if (selected_ == 0) { if (!ready_) { hint("Open Settings to install Codex"); return true; } if (active_) { set_mode(Mode::Response); return true; } resuming_ = false; draft_.clear(); send("new", {project_}); hint("Opening project..."); }
        else if (selected_ == 1) { send("sessions"); hint("Loading history..."); }
        else if (selected_ == 2) set_mode(Mode::Menu);
        else set_mode(Mode::About);
        return true;
    }
    if (mode_ == Mode::Menu) {
        if (key == 'p' || (key == LV_KEY_ENTER && selected_ == 0)) set_mode(Mode::Project);
        else if (key == 's') send("sessions");
        else if (key == 'l' || (key == LV_KEY_ENTER && selected_ == 1)) { send("login"); status("Starting sign-in..."); }
        else if (key == 'r' || (key == LV_KEY_ENTER && selected_ == 2)) set_mode(Mode::Remote);
        else if (key == 'd' || (key == LV_KEY_ENTER && selected_ == 3)) { ready_ = false; send("connect", {"local"}); status("Connecting to device..."); }
        else if (key == 'v' || (key == LV_KEY_ENTER && selected_ == 4)) set_mode(Mode::RemoteRevoke);
        else if (key == 'k' || (key == LV_KEY_ENTER && selected_ == 5)) { send("install"); status("Downloading Codex..."); }
        else if (key == 'i' || (key == LV_KEY_ENTER && selected_ == 6)) { send("interrupt"); set_mode(Mode::Response); }
        else if (key == LV_KEY_ENTER && selected_ == 7) set_mode(Mode::Home);
        return true;
    }
    if (mode_ == Mode::Sessions) { if (key == LV_KEY_ENTER && !sessions_.empty()) { resuming_ = true; send("resume", {sessions_[selected_]}); status("Opening session..."); } else if (key == LV_KEY_ENTER && sessions_.empty()) set_mode(Mode::Home); return true; }
    if (mode_ == Mode::Response) { if (key == LV_KEY_ENTER && !active_) set_mode(Mode::Chat); return true; }
    if (mode_ == Mode::Login || mode_ == Mode::About || mode_ == Mode::Home) return true;
    if (key == LV_KEY_ENTER) {
        const std::string text = lv_textarea_get_text(input_);
        if (text.empty() || (!ready_ && mode_ != Mode::Remote && mode_ != Mode::RemoteRevoke)) return true;
        if (mode_ == Mode::Remote) { if (active_) { status("Stop the current turn first"); return true; } remote_ = text; send("pair-begin", {text}); status("Fetching host fingerprint..."); }
        else if (mode_ == Mode::RemoteRevoke) { remote_ = text; send("pair-revoke", {text}); status("Removing host trust..."); }
        else if (mode_ == Mode::Project) { if (active_) { status("Stop the current turn first"); return true; } project_ = text; resuming_ = false; send("new", {text}); status("Opening project..."); }
        else if (!active_) { append("\nYou: " + text + "\nCodex: "); send("send", {text}); lv_textarea_set_text(input_, ""); draft_.clear(); turn_status_.clear(); active_ = true; set_mode(Mode::Response); status("Starting turn..."); }
        return true;
    }
    if (key == LV_KEY_BACKSPACE) { lv_textarea_delete_char(input_); return true; }
    if (key >= 32 && key <= 126) { lv_textarea_add_char(input_, key); return true; }
    return true;
}
bool CodexUI::key_cb(uint32_t key, const char*, bool held, void* data) { return static_cast<CodexUI*>(data)->key(key, held); }
void CodexUI::timer_cb(lv_timer_t* timer) {
    auto* self = static_cast<CodexUI*>(lv_timer_get_user_data(timer));
    self->receive();
    if (++self->ticks_ % 125 == 0) self->update_device_status();
#if USE_DESKTOP
    if (self->ticks_ == 20 && std::getenv("CARDPUTER_PREVIEW")) {
        platform::screenshot::capture_active_screen();
        self->running_ = false;
    }
#endif
}
}
