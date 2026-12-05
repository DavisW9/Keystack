#pragma once
#include "lvgl.h"
#include <string>
#include <vector>
#include <sys/types.h>

namespace app {
class CodexUI {
public:
    explicit CodexUI(bool& running);
    ~CodexUI();
    void start();
private:
    enum class Mode { Home, Project, Chat, Response, Menu, About, Approval, Login, Sessions, Remote, RemoteRevoke, PairReview, Paired };
    bool& running_;
    Mode mode_{Mode::Home};
    lv_obj_t *root_{}, *status_{}, *page_{}, *history_box_{}, *history_label_{}, *input_{}, *hint_{}, *battery_{}, *menu_{}, *login_panel_{}, *login_qr_{}, *login_code_{};
    lv_obj_t* menu_rows_[4]{};
    lv_obj_t* menu_labels_[4]{};
    lv_timer_t* timer_{};
    std::string history_, pending_output_, approval_id_, approval_detail_, approval_history_, project_, thread_id_;
    std::vector<std::string> sessions_, session_names_;
    std::string remote_;
    int input_fd_{-1}, output_fd_{-1};
    pid_t child_{-1};
    bool ready_{false}, active_{false}, approval_allowed_{false};
    bool resuming_{false};
    int selected_{0};
    unsigned ticks_{0};
    std::string status_text_;
    std::string turn_status_;
    std::string draft_;
    std::vector<std::vector<std::string>> approval_queue_;
    void spawn();
    void send(const std::string& action, const std::vector<std::string>& fields = {});
    void receive();
    void event(const std::vector<std::string>& parts);
    void append(const std::string& text);
    void status(const std::string& text);
    void hint(const char* text);
    void set_mode(Mode mode);
    void render_menu();
    void update_device_status();
    bool key(uint32_t key, bool held);
    static bool key_cb(uint32_t key, const char*, bool held, void* data);
    static void timer_cb(lv_timer_t* timer);
};
}
