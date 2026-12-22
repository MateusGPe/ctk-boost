#pragma once

#include <algorithm>
#include <array>
#include <blend2d.h>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <optional>
#include <string_view>

namespace ctk_boost {

namespace detail {

// Compile-time Hex LUT adapted from ../tkblend/src/string_utils.hpp
inline constexpr auto kHexLut = []() consteval {
    std::array<uint8_t, 256> lut{};
    for (size_t i = 0; i < 256; ++i) {
        lut[i] = 0xFF;
    }
    for (char c = '0'; c <= '9'; ++c) {
        lut[static_cast<uint8_t>(c)] = static_cast<uint8_t>(c - '0');
    }
    for (char c = 'a'; c <= 'f'; ++c) {
        lut[static_cast<uint8_t>(c)] = static_cast<uint8_t>(c - 'a' + 10);
    }
    for (char c = 'A'; c <= 'F'; ++c) {
        lut[static_cast<uint8_t>(c)] = static_cast<uint8_t>(c - 'A' + 10);
    }
    return lut;
}();

inline constexpr bool is_hex_char(char c) noexcept {
    return kHexLut[static_cast<uint8_t>(c)] != 0xFF;
}

inline constexpr uint8_t parse_1hex(char c) noexcept {
    return static_cast<uint8_t>(kHexLut[static_cast<uint8_t>(c)] * 17);
}

inline constexpr uint8_t parse_2hex(char c1, char c2) noexcept {
    return static_cast<uint8_t>((kHexLut[static_cast<uint8_t>(c1)] << 4) |
                                kHexLut[static_cast<uint8_t>(c2)]);
}

inline constexpr std::string_view trim_view(std::string_view sv) noexcept {
    while (!sv.empty() && static_cast<unsigned char>(sv.front()) <= 32) {
        sv.remove_prefix(1);
    }
    while (!sv.empty() && static_cast<unsigned char>(sv.back()) <= 32) {
        sv.remove_suffix(1);
    }
    return sv;
}

inline constexpr bool iequals(std::string_view a, std::string_view b) noexcept {
    if (a.size() != b.size()) return false;
    for (size_t i = 0; i < a.size(); ++i) {
        char ca = a[i];
        char cb = b[i];
        if (ca >= 'A' && ca <= 'Z') ca = static_cast<char>(ca + 32);
        if (cb >= 'A' && cb <= 'Z') cb = static_cast<char>(cb + 32);
        if (ca != cb) return false;
    }
    return true;
}

inline bool parse_channel_u8(std::string_view sv, uint8_t& out) noexcept {
    sv = trim_view(sv);
    if (sv.empty()) return false;
    int val = 0;
    auto [ptr, ec] = std::from_chars(sv.data(), sv.data() + sv.size(), val);
    if (ec != std::errc() || ptr != sv.data() + sv.size()) return false;
    if (val < 0 || val > 255) return false;
    out = static_cast<uint8_t>(val);
    return true;
}

inline bool parse_alpha_f(std::string_view sv, uint8_t& out) noexcept {
    sv = trim_view(sv);
    if (sv.empty() || sv.size() >= 64) return false;
    char buf[64];
    std::copy(sv.begin(), sv.end(), buf);
    buf[sv.size()] = '\0';
    char* end = nullptr;
    double val = std::strtod(buf, &end);
    if (end != buf + sv.size() || !std::isfinite(val)) return false;
    val = std::clamp(val, 0.0, 1.0);
    out = static_cast<uint8_t>(val * 255.0 + 0.5);
    return true;
}

} // namespace detail

struct Color {
    uint8_t r = 0;
    uint8_t g = 0;
    uint8_t b = 0;
    uint8_t a = 255;

    constexpr Color() = default;
    constexpr Color(uint8_t r_, uint8_t g_, uint8_t b_, uint8_t a_ = 255)
        : r(r_), g(g_), b(b_), a(a_) {}

    constexpr bool operator==(const Color&) const noexcept = default;

    BLRgba32 to_bl_rgba32() const noexcept { return BLRgba32(r, g, b, a); }

    static std::optional<Color> try_parse(std::string_view sv) noexcept {
        sv = detail::trim_view(sv);
        if (sv.empty()) return std::nullopt;

        if (detail::iequals(sv, "transparent")) {
            return Color{0, 0, 0, 0};
        }

        if (sv.size() >= 5 &&
            (sv.starts_with("rgb(") || sv.starts_with("RGB(") ||
             sv.starts_with("rgba(") || sv.starts_with("RGBA(")) &&
            sv.back() == ')') {
            bool has_alpha = (sv[3] == 'a' || sv[3] == 'A');
            std::string_view inner = sv.substr(has_alpha ? 5 : 4);
            inner.remove_suffix(1);

            std::array<std::string_view, 4> parts{};
            size_t count = 0;
            while (!inner.empty() && count < 4) {
                size_t comma = inner.find(',');
                if (comma == std::string_view::npos) {
                    parts[count++] = inner;
                    inner = {};
                } else {
                    parts[count++] = inner.substr(0, comma);
                    inner = inner.substr(comma + 1);
                }
            }
            if (!inner.empty() || count != (has_alpha ? 4u : 3u)) {
                return std::nullopt;
            }
            uint8_t r = 0, g = 0, b = 0, a = 255;
            if (!detail::parse_channel_u8(parts[0], r) ||
                !detail::parse_channel_u8(parts[1], g) ||
                !detail::parse_channel_u8(parts[2], b)) {
                return std::nullopt;
            }
            if (has_alpha && !detail::parse_alpha_f(parts[3], a)) {
                return std::nullopt;
            }
            return Color{r, g, b, a};
        }

        if (sv.front() == '#') {
            sv.remove_prefix(1);
        }
        if (sv.size() != 3 && sv.size() != 4 && sv.size() != 6 && sv.size() != 8) {
            return std::nullopt;
        }
        for (char c : sv) {
            if (!detail::is_hex_char(c)) return std::nullopt;
        }
        switch (sv.size()) {
            case 3:
                return Color{detail::parse_1hex(sv[0]), detail::parse_1hex(sv[1]),
                             detail::parse_1hex(sv[2]), 255};
            case 4:
                return Color{detail::parse_1hex(sv[0]), detail::parse_1hex(sv[1]),
                             detail::parse_1hex(sv[2]), detail::parse_1hex(sv[3])};
            case 6:
                return Color{detail::parse_2hex(sv[0], sv[1]),
                             detail::parse_2hex(sv[2], sv[3]),
                             detail::parse_2hex(sv[4], sv[5]), 255};
            case 8:
                return Color{detail::parse_2hex(sv[0], sv[1]),
                             detail::parse_2hex(sv[2], sv[3]),
                             detail::parse_2hex(sv[4], sv[5]),
                             detail::parse_2hex(sv[6], sv[7])};
            default:
                return std::nullopt;
        }
    }

    static Color from_string(std::string_view sv, Color fallback = Color{0, 0, 0, 255}) noexcept {
        return try_parse(sv).value_or(fallback);
    }
};

} // namespace ctk_boost
