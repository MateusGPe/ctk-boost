#include "ctk_boost/color.hpp"
#include "ctk_boost/renderer.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <string>
#include <thread>
#include <vector>

namespace {

using ctk_boost::Color;
using ctk_boost::CornerRadii;
using ctk_boost::GlobalRenderStats;
using ctk_boost::ProgressBarParams;
using ctk_boost::Renderer;
using ctk_boost::RoundedRectParams;
using ctk_boost::ScrollbarParams;
using ctk_boost::SliderParams;
using ctk_boost::VerticalSplitRectParams;

// Read pixel at (x, y) in PRGB32 little-endian [B, G, R, A]
Color pixel_at(const Renderer& r, int x, int y) {
    EXPECT_GE(x, 0);
    EXPECT_LT(x, r.width());
    EXPECT_GE(y, 0);
    EXPECT_LT(y, r.height());
    const uint8_t* row = r.data() + static_cast<size_t>(y) * static_cast<size_t>(r.stride());
    const uint8_t* px = row + static_cast<size_t>(x) * 4u;
    return Color{px[2], px[1], px[0], px[3]};
}

// =============================================================================
// 1. Color Parsing — Exhaustive Branch & Adversarial Tests
// =============================================================================
TEST(ColorAdversarialTest, ParsesWhitespaceControlCharsAndMixedCase) {
    EXPECT_EQ(Color::try_parse(" \t\r\n #aBc \v\f "), (Color{0xAA, 0xBB, 0xCC, 255}));
    EXPECT_EQ(Color::try_parse("#aBcD"), (Color{0xAA, 0xBB, 0xCC, 0xDD}));
    EXPECT_EQ(Color::try_parse("01234567"), (Color{0x01, 0x23, 0x45, 0x67}));
    EXPECT_EQ(Color::try_parse("TrAnSpArEnT"), (Color{0, 0, 0, 0}));
    EXPECT_EQ(Color::try_parse("RGB( 1 , 2 , 3 )"), (Color{1, 2, 3, 255}));
    EXPECT_EQ(Color::try_parse("RGBA( 255 , 128 , 0 , 0.25 )"), (Color{255, 128, 0, 64}));
    EXPECT_EQ(Color::try_parse("rgba(0, 0, 0, 0)"), (Color{0, 0, 0, 0}));
    EXPECT_EQ(Color::try_parse("rgba(255, 255, 255, 1)"), (Color{255, 255, 255, 255}));
}

TEST(ColorAdversarialTest, RejectsMalformedRgbAndHexStrings) {
    EXPECT_FALSE(Color::try_parse("   \t\n  ").has_value());
    EXPECT_FALSE(Color::try_parse("#1").has_value());
    EXPECT_FALSE(Color::try_parse("#1234567").has_value());
    EXPECT_FALSE(Color::try_parse("#123456789").has_value());
    EXPECT_FALSE(Color::try_parse("#12345z").has_value());
    EXPECT_FALSE(Color::try_parse("rgb()").has_value());
    EXPECT_FALSE(Color::try_parse("rgb(1, 2, 3").has_value());
    EXPECT_FALSE(Color::try_parse("rgb(1, 2, 3, 4)").has_value());
    EXPECT_FALSE(Color::try_parse("rgba(1, 2, 3)").has_value());
    EXPECT_FALSE(Color::try_parse("rgba(1, 2, 3, 0.5, 9)").has_value());
    EXPECT_FALSE(Color::try_parse("rgb(-1, 0, 0)").has_value());
    EXPECT_FALSE(Color::try_parse("rgb(0, 256, 0)").has_value());
    EXPECT_FALSE(Color::try_parse("rgb(0, 0, )").has_value());
    EXPECT_FALSE(Color::try_parse("rgb(1x, 2, 3)").has_value());
    EXPECT_FALSE(Color::try_parse("rgba(1, 2, 3, )").has_value());
    EXPECT_FALSE(Color::try_parse("rgba(1, 2, 3, abc)").has_value());
    EXPECT_FALSE(Color::try_parse("rgba(1, 2, 3, nan)").has_value());
    EXPECT_FALSE(Color::try_parse("rgba(1, 2, 3, inf)").has_value());
    EXPECT_FALSE(Color::try_parse("rgba(1, 2, 3, -inf)").has_value());
    EXPECT_FALSE(Color::try_parse("rgba(1, 2, 3, " + std::string(64, '0') + ")").has_value());
    EXPECT_FALSE(Color::try_parse("rgb(1, 2, 3)extra").has_value());
    EXPECT_FALSE(Color::try_parse("transparents").has_value());
    EXPECT_FALSE(Color::try_parse("not_hex").has_value());
}

TEST(ColorAdversarialTest, DefaultConstructorAndEquality) {
    Color c;
    EXPECT_EQ(c.r, 0u);
    EXPECT_EQ(c.g, 0u);
    EXPECT_EQ(c.b, 0u);
    EXPECT_EQ(c.a, 255u);
    EXPECT_EQ(c, (Color{0, 0, 0, 255}));
    EXPECT_NE(c, (Color{0, 0, 0, 0}));
    EXPECT_EQ(Color::from_string("invalid"), (Color{0, 0, 0, 255}));
}

// RED-PHASE CONTRACT TEST: Out-of-range RGBA alpha (>1.0 or <0.0) should be rejected,
// matching the strict [0..255] validation applied to R, G, B channels.
TEST(ColorAdversarialTest, RejectsOutOfRangeAlphaRedPhase) {
    EXPECT_FALSE(Color::try_parse("rgba(10, 20, 30, 1.5)").has_value());
    EXPECT_FALSE(Color::try_parse("rgba(10, 20, 30, -0.5)").has_value());
}

// =============================================================================
// 2. Renderer Stats, Getters & Header Inline Coverage
// =============================================================================
TEST(RendererAdversarialTest, TracksAndResetsLocalAndGlobalStats) {
    Renderer::reset_global_stats();
    Renderer r;
    EXPECT_EQ(r.width(), 0);
    EXPECT_EQ(r.height(), 0);
    EXPECT_EQ(r.cap_width(), 0);
    EXPECT_EQ(r.cap_height(), 0);
    EXPECT_EQ(r.stride(), 0);
    EXPECT_EQ(r.byte_size(), 0u);
    EXPECT_EQ(r.render_count(), 0u);
    EXPECT_EQ(r.realloc_count(), 0u);
    EXPECT_EQ(r.last_raster_ns(), 0u);
    EXPECT_EQ(r.total_raster_ns(), 0u);

    RoundedRectParams p;
    p.width = 40;
    p.height = 30;
    p.fill_color = Color{10, 20, 30, 255};
    ASSERT_TRUE(r.render_rounded_rect(p));

    EXPECT_EQ(r.render_count(), 1u);
    EXPECT_EQ(r.realloc_count(), 1u);
    EXPECT_EQ(r.byte_size(), static_cast<size_t>(r.stride()) * 30u);
    EXPECT_GE(r.total_raster_ns(), r.last_raster_ns());

    Renderer::record_blit_ns(12345u);
    GlobalRenderStats gs = Renderer::get_global_stats();
    EXPECT_EQ(gs.render_count, 1u);
    EXPECT_EQ(gs.realloc_count, 1u);
    EXPECT_EQ(gs.blit_count, 1u);
    EXPECT_EQ(gs.total_blit_ns, 12345u);

    r.reset_stats();
    EXPECT_EQ(r.render_count(), 0u);
    EXPECT_EQ(r.realloc_count(), 0u);
    EXPECT_EQ(r.last_raster_ns(), 0u);
    EXPECT_EQ(r.total_raster_ns(), 0u);

    Renderer::reset_global_stats();
    gs = Renderer::get_global_stats();
    EXPECT_EQ(gs.render_count, 0u);
    EXPECT_EQ(gs.realloc_count, 0u);
    EXPECT_EQ(gs.total_raster_ns, 0u);
    EXPECT_EQ(gs.blit_count, 0u);
    EXPECT_EQ(gs.total_blit_ns, 0u);
}

// =============================================================================
// 3. RED-PHASE: Arithmetic Overflow & Backing-Buffer Invariants
// =============================================================================
TEST(RendererAdversarialTest, RejectsIntMaxDimensionsWithoutOverflowOrThrowRedPhase) {
    Renderer r;
    RoundedRectParams seed;
    seed.width = 8;
    seed.height = 8;
    seed.fill_color = Color{11, 22, 33, 255};
    ASSERT_TRUE(r.render_rounded_rect(seed));

    constexpr int kIntMax = std::numeric_limits<int>::max();
    const std::vector<std::pair<int, int>> bad_dims = {
        {kIntMax, 1},
        {1, kIntMax},
        {kIntMax - 10, 2},
        {std::numeric_limits<int>::min(), 10},
        {10, std::numeric_limits<int>::min()},
    };

    for (const auto& [w, h] : bad_dims) {
        RoundedRectParams p;
        p.width = w;
        p.height = h;
        p.fill_color = Color{255, 0, 0, 255};
        bool result = true;
        EXPECT_NO_THROW({ result = r.render_rounded_rect(p); })
            << "Thrown for dims " << w << "x" << h;
        EXPECT_FALSE(result) << "Expected false for overflow dims " << w << "x" << h;
    }
    // Previous valid state must remain intact
    EXPECT_EQ(r.width(), 8);
    EXPECT_EQ(r.height(), 8);
    EXPECT_EQ(pixel_at(r, 4, 4), (Color{11, 22, 33, 255}));
}

TEST(RendererAdversarialTest, SetLogicalSizeEnforcesBufferCapacityInvariantRedPhase) {
    Renderer r;
    RoundedRectParams p;
    p.width = 16;
    p.height = 16;
    p.fill_color = Color{50, 100, 150, 255};
    ASSERT_TRUE(r.render_rounded_rect(p));

    const size_t max_bytes = static_cast<size_t>(r.stride()) * static_cast<size_t>(r.cap_height());
    // Attempt to set logical size beyond backing buffer capacity
    r.set_logical_size(100000, 100000);
    EXPECT_LE(r.width(), r.cap_width())
        << "width() exceeded cap_width() — enables OOB read in buffer()/blit_to_photo()";
    EXPECT_LE(r.height(), r.cap_height())
        << "height() exceeded cap_height() — enables OOB read in buffer()/blit_to_photo()";
    EXPECT_LE(r.byte_size(), max_bytes)
        << "byte_size() exceeded allocated backing buffer size";

    // Attempt to set negative logical size
    r.set_logical_size(-10, -20);
    EXPECT_GE(r.width(), 0);
    EXPECT_GE(r.height(), 0);
}

// =============================================================================
// 4. Rounded Rect Corner Rendering (All 4 Corners & Invalid Args)
// =============================================================================
TEST(RendererAdversarialTest, RendersAllFourRoundedRectCornersAndRejectsInvalid) {
    Renderer r;
    EXPECT_FALSE(r.render_rounded_rect_corner(0, 0, 8.0, 2.0, Color{255, 0, 0, 255}, Color{0, 255, 0, 255}, Color{0, 0, 255, 255}));
    EXPECT_FALSE(r.render_rounded_rect_corner(-4, 0, 8.0, 2.0, Color{255, 0, 0, 255}, Color{0, 255, 0, 255}, Color{0, 0, 255, 255}));
    EXPECT_FALSE(r.render_rounded_rect_corner(16, -1, 8.0, 2.0, Color{255, 0, 0, 255}, Color{0, 255, 0, 255}, Color{0, 0, 255, 255}));
    EXPECT_FALSE(r.render_rounded_rect_corner(16, 4, 8.0, 2.0, Color{255, 0, 0, 255}, Color{0, 255, 0, 255}, Color{0, 0, 255, 255}));

    const Color fill{10, 200, 10, 255};
    const Color border{240, 20, 20, 255};
    const Color bg{5, 5, 250, 255};
    const int size = 24;

    // 0=TL, 1=TR, 2=BR, 3=BL
    const std::array<std::pair<int, int>, 4> outer_corners = {{{0, 0}, {size - 1, 0}, {size - 1, size - 1}, {0, size - 1}}};
    const std::array<std::pair<int, int>, 4> inner_points = {{{size - 1, size - 1}, {0, size - 1}, {0, 0}, {size - 1, 0}}};

    for (int idx = 0; idx < 4; ++idx) {
        ASSERT_TRUE(r.render_rounded_rect_corner(size, idx, 16.0, 3.0, fill, border, bg, 1.0, false));
        EXPECT_EQ(pixel_at(r, outer_corners[idx].first, outer_corners[idx].second), bg)
            << "Corner index " << idx << " outer pixel should be bg";
        EXPECT_EQ(pixel_at(r, inner_points[idx].first, inner_points[idx].second), fill)
            << "Corner index " << idx << " inner pixel should be fill";
    }

    // Non-finite radius/border/scale fall back cleanly
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();
    ASSERT_TRUE(r.render_rounded_rect_corner(16, 0, nan, inf, fill, border, bg, nan, true));
    EXPECT_EQ(pixel_at(r, 8, 8), fill);
}

// =============================================================================
// 5. Rounded Rect Variants: bg_corners, Alpha Blending, DPI Scales, Fast/Slow Paths
// =============================================================================
TEST(RendererAdversarialTest, RendersBackgroundCornerQuadrants) {
    Renderer r;
    RoundedRectParams p;
    p.width = 40;
    p.height = 40;
    p.radii = CornerRadii::uniform(16.0);
    p.fill_color = Color{128, 128, 128, 255};
    p.bg_color = Color{0, 0, 0, 255};
    p.has_bg_corners = true;
    p.bg_corner_tl = Color{255, 0, 0, 255};
    p.bg_corner_tr = Color{0, 255, 0, 255};
    p.bg_corner_br = Color{0, 0, 255, 255};
    p.bg_corner_bl = Color{0, 0, 0, 0}; // falls back to bg_color

    ASSERT_TRUE(r.render_rounded_rect(p));
    EXPECT_EQ(pixel_at(r, 0, 0), p.bg_corner_tl);
    EXPECT_EQ(pixel_at(r, 39, 0), p.bg_corner_tr);
    EXPECT_EQ(pixel_at(r, 39, 39), p.bg_corner_br);
    EXPECT_EQ(pixel_at(r, 0, 39), p.bg_color);
    EXPECT_EQ(pixel_at(r, 20, 20), p.fill_color);

    // Also cover unpremultiply_alpha = true branch for bg_corners
    p.unpremultiply_alpha = true;
    p.bg_corner_tl = Color{200, 0, 0, 128};
    ASSERT_TRUE(r.render_rounded_rect(p));
    EXPECT_EQ(pixel_at(r, 0, 0), (Color{200, 0, 0, 128}));
}

TEST(RendererAdversarialTest, SemiTransparentFillAndBorderOverSemiTransparentBg) {
    Renderer r;
    RoundedRectParams p;
    p.width = 40;
    p.height = 40;
    p.radii = CornerRadii::uniform(6.0);
    p.border_width = 4.0;
    p.fill_color = Color{200, 50, 50, 128};
    p.border_color = Color{50, 50, 200, 128};
    p.bg_color = Color{20, 180, 20, 128};
    p.unpremultiply_alpha = true;

    ASSERT_TRUE(r.render_rounded_rect(p));
    Color center = pixel_at(r, 20, 20);
    EXPECT_GT(center.a, 128u);
    EXPECT_GT(center.r, 100u);
    EXPECT_GT(center.g, 60u);

    // Fully transparent fill and border => early return leaving bg untouched
    p.fill_color = Color{0, 0, 0, 0};
    p.border_color = Color{0, 0, 0, 0};
    p.bg_color = Color{42, 84, 126, 255};
    p.unpremultiply_alpha = false;
    ASSERT_TRUE(r.render_rounded_rect(p));
    EXPECT_EQ(pixel_at(r, 20, 20), p.bg_color);
}

TEST(RendererAdversarialTest, ZeroBgClearAndDPIScalingFactors) {
    Renderer r;
    const double scales[] = {0.5, 1.0, 1.25, 2.0, 4.0, 0.0, -2.0,
                             std::numeric_limits<double>::quiet_NaN(),
                             std::numeric_limits<double>::infinity()};
    for (double s : scales) {
        RoundedRectParams p;
        p.width = 120;
        p.height = 80;
        p.radii = CornerRadii::uniform(8.0);
        p.border_width = 2.0;
        p.scale = s;
        p.fill_color = Color{60, 120, 180, 255};
        p.border_color = Color{240, 200, 80, 255};
        p.bg_color = Color{0, 0, 0, 0};
        ASSERT_TRUE(r.render_rounded_rect(p));
        EXPECT_EQ(pixel_at(r, 60, 40), p.fill_color);
    }

    // Border wider than half width -> no fill drawn
    RoundedRectParams thick;
    thick.width = 20;
    thick.height = 20;
    thick.border_width = 15.0;
    thick.fill_color = Color{0, 255, 0, 255};
    thick.border_color = Color{255, 0, 0, 255};
    thick.bg_color = Color{0, 0, 0, 255};
    ASSERT_TRUE(r.render_rounded_rect(thick));
    EXPECT_EQ(pixel_at(r, 10, 10), thick.border_color);
}

TEST(RendererAdversarialTest, NonFiniteParametersHandledAcrossAllPrimitives) {
    Renderer r;
    const double nan = std::numeric_limits<double>::quiet_NaN();
    const double inf = std::numeric_limits<double>::infinity();

    RoundedRectParams rr;
    rr.width = 64;
    rr.height = 32;
    rr.radii = CornerRadii{nan, inf, -inf, 4.0};
    rr.border_width = nan;
    rr.scale = nan;
    rr.fill_color = Color{100, 100, 100, 255};
    ASSERT_TRUE(r.render_rounded_rect(rr));
    EXPECT_EQ(pixel_at(r, 32, 16), rr.fill_color);

    ProgressBarParams pb;
    pb.width = 80;
    pb.height = 16;
    pb.corner_radius = nan;
    pb.border_width = inf;
    pb.progress_value_1 = nan;
    pb.progress_value_2 = inf;
    pb.scale = inf;
    pb.fill_color = Color{40, 40, 40, 255};
    pb.progress_color = Color{0, 120, 215, 255};
    ASSERT_TRUE(r.render_progress_bar(pb));

    SliderParams sl;
    sl.width = 80;
    sl.height = 16;
    sl.corner_radius = inf;
    sl.border_width = nan;
    sl.button_length = nan;
    sl.button_corner_radius = inf;
    sl.slider_value = nan;
    sl.fill_color = Color{40, 40, 40, 255};
    sl.progress_color = Color{0, 120, 215, 255};
    sl.button_color = Color{255, 255, 255, 255};
    ASSERT_TRUE(r.render_slider(sl));

    ScrollbarParams sb;
    sb.width = 16;
    sb.height = 80;
    sb.corner_radius = nan;
    sb.border_spacing = inf;
    sb.start_value = nan;
    sb.end_value = -inf;
    sb.scrollbar_color = Color{128, 128, 128, 255};
    ASSERT_TRUE(r.render_scrollbar(sb));

    VerticalSplitRectParams vs;
    vs.width = 80;
    vs.height = 24;
    vs.corner_radius = nan;
    vs.border_width = inf;
    vs.left_section_width = nan;
    vs.left_fill_color = Color{255, 0, 0, 255};
    vs.right_fill_color = Color{0, 0, 255, 255};
    ASSERT_TRUE(r.render_vertical_split_rect(vs));
}

// =============================================================================
// 6. All Orientations & Edge Cases for ProgressBar, Slider, Scrollbar, VSplit
// =============================================================================
TEST(RendererAdversarialTest, ProgressBarAllDirectionsAndReversedValues) {
    Renderer r;
    const Color track{30, 30, 30, 255};
    const Color prog{0, 200, 100, 255};
    const Color bg{0, 0, 0, 255};

    // Invalid dimensions
    ProgressBarParams bad;
    bad.width = 0;
    bad.height = 10;
    EXPECT_FALSE(r.render_progress_bar(bad));

    // Horizontal reverse (right-to-left) with v1 > v2
    ProgressBarParams p;
    p.width = 200;
    p.height = 20;
    p.corner_radius = 6.0;
    p.progress_value_1 = 0.6;
    p.progress_value_2 = 0.0;
    p.vertical = false;
    p.reverse = true;
    p.fill_color = track;
    p.progress_color = prog;
    p.bg_color = bg;
    ASSERT_TRUE(r.render_progress_bar(p));
    EXPECT_EQ(pixel_at(r, 150, 10), prog);
    EXPECT_EQ(pixel_at(r, 20, 10), track);

    // Vertical reverse (top-to-bottom)
    p.width = 20;
    p.height = 200;
    p.vertical = true;
    p.reverse = true;
    p.progress_value_1 = 0.0;
    p.progress_value_2 = 0.5;
    ASSERT_TRUE(r.render_progress_bar(p));
    EXPECT_EQ(pixel_at(r, 10, 40), prog);
    EXPECT_EQ(pixel_at(r, 10, 160), track);

    // Transparent progress color skips inner draw
    p.progress_color = Color{0, 0, 0, 0};
    ASSERT_TRUE(r.render_progress_bar(p));
    EXPECT_EQ(pixel_at(r, 10, 40), track);
}

TEST(RendererAdversarialTest, SliderVerticalAndTransparentParts) {
    Renderer r;
    SliderParams bad;
    bad.width = -1;
    bad.height = 20;
    EXPECT_FALSE(r.render_slider(bad));

    SliderParams s;
    s.width = 24;
    s.height = 200;
    s.corner_radius = 8.0;
    s.button_length = 20.0;
    s.button_corner_radius = 10.0;
    s.slider_value = 0.5;
    s.vertical = true;
    s.fill_color = Color{50, 50, 50, 255};
    s.progress_color = Color{30, 180, 90, 255};
    s.button_color = Color{240, 240, 240, 255};
    s.bg_color = Color{0, 0, 0, 255};
    ASSERT_TRUE(r.render_slider(s));
    EXPECT_EQ(pixel_at(r, 12, 100), s.button_color);
    EXPECT_EQ(pixel_at(r, 12, 160), s.progress_color);
    EXPECT_EQ(pixel_at(r, 12, 30), s.fill_color);

    // Transparent thumb and progress
    s.button_color = Color{0, 0, 0, 0};
    s.progress_color = Color{0, 0, 0, 0};
    ASSERT_TRUE(r.render_slider(s));
    EXPECT_EQ(pixel_at(r, 12, 100), s.fill_color);

    // Horizontal transparent thumb
    s.vertical = false;
    s.width = 200;
    s.height = 24;
    ASSERT_TRUE(r.render_slider(s));
    EXPECT_EQ(pixel_at(r, 100, 12), s.fill_color);
}

TEST(RendererAdversarialTest, ScrollbarHorizontalAndEdgeValues) {
    Renderer r;
    ScrollbarParams bad;
    bad.width = 16;
    bad.height = 0;
    EXPECT_FALSE(r.render_scrollbar(bad));

    ScrollbarParams sb;
    sb.width = 200;
    sb.height = 16;
    sb.corner_radius = 6.0;
    sb.border_spacing = 2.0;
    sb.start_value = 0.75; // swapped with end_value
    sb.end_value = 0.25;
    sb.vertical = false;
    sb.scrollbar_color = Color{120, 130, 140, 255};
    sb.bg_color = Color{10, 10, 10, 255};
    ASSERT_TRUE(r.render_scrollbar(sb));
    EXPECT_EQ(pixel_at(r, 100, 8), sb.scrollbar_color);
    EXPECT_EQ(pixel_at(r, 10, 8), sb.bg_color);
    EXPECT_EQ(pixel_at(r, 190, 8), sb.bg_color);

    // Equal start and end -> no thumb
    sb.start_value = 0.5;
    sb.end_value = 0.5;
    ASSERT_TRUE(r.render_scrollbar(sb));
    EXPECT_EQ(pixel_at(r, 100, 8), sb.bg_color);
}

TEST(RendererAdversarialTest, VerticalSplitRectInvalidAndExtremeSplits) {
    Renderer r;
    VerticalSplitRectParams bad;
    bad.width = 0;
    bad.height = 40;
    EXPECT_FALSE(r.render_vertical_split_rect(bad));

    VerticalSplitRectParams vs;
    vs.width = 100;
    vs.height = 30;
    vs.corner_radius = 0.0;
    vs.border_width = 0.0;
    vs.left_section_width = 0.0; // all right
    vs.left_fill_color = Color{255, 0, 0, 255};
    vs.right_fill_color = Color{0, 0, 255, 255};
    ASSERT_TRUE(r.render_vertical_split_rect(vs));
    EXPECT_EQ(pixel_at(r, 50, 15), vs.right_fill_color);

    vs.left_section_width = 999.0; // all left
    ASSERT_TRUE(r.render_vertical_split_rect(vs));
    EXPECT_EQ(pixel_at(r, 50, 15), vs.left_fill_color);
}

// =============================================================================
// 7. Resize & Reallocation Stress (Huge Threshold, 4K Shrink, +/-1px Jitter)
// =============================================================================
TEST(RendererAdversarialTest, ShrinkHysteresisAcrossSmallMediumAndHugeCapacities) {
    Renderer r;
    RoundedRectParams p;
    p.fill_color = Color{10, 140, 220, 255};
    p.bg_color = Color{0, 0, 0, 255};

    // Grow to > 1024 (kHugeThreshold)
    p.width = 2000;
    p.height = 1200;
    ASSERT_TRUE(r.render_rounded_rect(p));
    EXPECT_GE(r.cap_width(), 2000);
    EXPECT_GE(r.cap_height(), 1200);
    const int huge_cap_w = r.cap_width();

    // Shrink to medium (257..1024) for 8 frames -> triggers calc_shrink_capacity medium branch
    p.width = 600;
    p.height = 400;
    for (int i = 0; i < 8; ++i) {
        ASSERT_TRUE(r.render_rounded_rect(p));
    }
    EXPECT_LT(r.cap_width(), huge_cap_w);
    EXPECT_GE(r.cap_width(), 600);
    EXPECT_LE(r.cap_width(), 1024);

    // Grow to 3840x2160 (4K) then shrink to 1200x1100 (huge branch on shrink)
    p.width = 3840;
    p.height = 2160;
    ASSERT_TRUE(r.render_rounded_rect(p));
    const int cap_4k_w = r.cap_width();
    p.width = 1200;
    p.height = 1050;
    for (int i = 0; i < 8; ++i) {
        ASSERT_TRUE(r.render_rounded_rect(p));
    }
    EXPECT_LT(r.cap_width(), cap_4k_w);
    EXPECT_GE(r.cap_width(), 1200);

    // Rapid +1px / -1px jitter must not reallocate once inside capacity
    const uint64_t before_realloc = r.realloc_count();
    for (int i = 0; i < 20; ++i) {
        p.width = 1200 + ((i % 2 == 0) ? 1 : -1);
        p.height = 1050 + ((i % 2 == 0) ? 1 : -1);
        ASSERT_TRUE(r.render_rounded_rect(p));
    }
    EXPECT_EQ(r.realloc_count(), before_realloc);
}

TEST(RendererAdversarialTest, ConcurrentIndependentRenderersAndGlobalStats) {
    Renderer::reset_global_stats();
    constexpr int kThreads = 4;
    constexpr int kIters = 10;
    std::vector<std::thread> threads;
    threads.reserve(kThreads);

    for (int t = 0; t < kThreads; ++t) {
        threads.emplace_back([t]() {
            Renderer r;
            RoundedRectParams p;
            p.width = 32 + t * 8;
            p.height = 32 + t * 4;
            p.fill_color = Color{static_cast<uint8_t>(t * 50), 100, 150, 255};
            for (int i = 0; i < kIters; ++i) {
                EXPECT_TRUE(r.render_rounded_rect(p));
                Renderer::record_blit_ns(100u);
            }
            EXPECT_EQ(r.render_count(), static_cast<uint64_t>(kIters));
        });
    }
    for (auto& th : threads) th.join();

    GlobalRenderStats gs = Renderer::get_global_stats();
    EXPECT_EQ(gs.render_count, static_cast<uint64_t>(kThreads * kIters));
    EXPECT_EQ(gs.blit_count, static_cast<uint64_t>(kThreads * kIters));
}

} // namespace
