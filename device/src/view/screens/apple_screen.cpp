/* SPDX-FileCopyrightText: 2026 M5Stack Technology CO LTD
 * SPDX-License-Identifier: MIT */
#include "apple_screen.h"
#include "asset_manager.h"
#include "bindings.h"

namespace screen {
AppleScreen::AppleScreen(viewmodel::BaseViewModel& model, app::AssetManager& assets)
    : BaseScreen(model, assets) { init(); }

void AppleScreen::build_content(lv_obj_t* content) {
    auto add_label = [&](const char* text, int y, int font_size) {
        auto* label = lv_label_create(content);
        lv_label_set_text(label, text);
        lv_obj_set_width(label, 288);
        lv_label_set_long_mode(label, LV_LABEL_LONG_WRAP);
        lv_obj_align(label, LV_ALIGN_TOP_LEFT, 16, y);
        auto* font = assets().load_standard_font(font_size, app::StandardFontWeight::Regular);
        lv_obj_set_style_text_font(label, font ? font : LV_FONT_DEFAULT, 0);
        reactive::bind_theme(label, view_model().dark_mode_subject(), reactive::ThemeRole::Text);
    };
    add_label("Your coding workspace,\nwherever you are.", 12, 16);
    add_label("Local + computer sessions", 62, 12);
    add_label("Connection setup in development", 84, 12);
    add_label("Hold ESC to exit", 113, 12);
}
} // namespace screen
