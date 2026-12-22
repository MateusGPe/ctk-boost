#include "ctk_boost/color.hpp"
#include "ctk_boost/renderer.hpp"

#include <gtest/gtest.h>
#include <cstdint>

namespace {

using ctk_boost::Color;
using ctk_boost::CornerRadii;
using ctk_boost::ProgressBarParams;
using ctk_boost::Renderer;
using ctk_boost::RoundedRectParams;
using ctk_boost::ScrollbarParams;
using ctk_boost::SliderParams;
using ctk_boost::VerticalSplitRectParams;

// Read pixel at (x, y) in BL_FORMAT_PRGB32 little-endian [B, G, R, A]
Color pixel_at(const Renderer& r, int x, int y) {
    const uint8_t* row = r.data() + static_cast<size_t>(y) * static_cast<size_t>(r.stride());
    const uint8_t* px = row + static_cast<size_t>(x) * 4;
    return Color{px[2], px[1], px[0], px[3]};
}

// -----------------------------------------------------------------------------
// Color parsing tests
// -----------------------------------------------------------------------------
TEST(ColorTest, ParsesHexFormats) {
    EXPECT_EQ(Color::try_parse("#f0a"), (Color{255, 0, 170, 255}));
    EXPECT_EQ(Color::try_parse("#f0a8"), (Color{255, 0, 170, 136}));
    EXPECT_EQ(Color::try_parse("#1f6aa5"), (Color{0x1F, 0x6A, 0xA5, 255}));
    EXPECT_EQ(Color::try_parse("#1F6AA580"), (Color{0x1F, 0x6A, 0xA5, 0x80}));
    EXPECT_EQ(Color::try_parse("  #00ff00  "), (Color{0, 255, 0, 255}));
    EXPECT_EQ(Color::try_parse("abcdef"), (Color{0xAB, 0xCD, 0xEF, 255}));
}

TEST(ColorTest, ParsesTransparentAndRgbFunctions) {
    EXPECT_EQ(Color::try_parse("transparent"), (Color{0, 0, 0, 0}));
    EXPECT_EQ(Color::try_parse("TRANSPARENT"), (Color{0, 0, 0, 0}));
    EXPECT_EQ(Color::try_parse("rgb(10, 20, 30)"), (Color{10, 20, 30, 255}));
    EXPECT_EQ(Color::try_parse("rgba(10, 20, 30, 0.5)"), (Color{10, 20, 30, 128}));
    EXPECT_EQ(Color::try_parse("rgba(255, 0, 128, 1.0)"), (Color{255, 0, 128, 255}));
    EXPECT_EQ(Color::try_parse("rgba(255, 0, 128, 0.0)"), (Color{255, 0, 128, 0}));
}

TEST(ColorTest, RejectsInvalidStrings) {
    EXPECT_FALSE(Color::try_parse("").has_value());
    EXPECT_FALSE(Color::try_parse("#").has_value());
    EXPECT_FALSE(Color::try_parse("#12").has_value());
    EXPECT_FALSE(Color::try_parse("#12345").has_value());
    EXPECT_FALSE(Color::try_parse("#GGGGGG").has_value());
    EXPECT_FALSE(Color::try_parse("red").has_value());
    EXPECT_FALSE(Color::try_parse("rgb(300, 0, 0)").has_value());
    EXPECT_FALSE(Color::try_parse("rgb(1, 2)").has_value());
}

TEST(ColorTest, FromStringUsesFallback) {
    Color fb{1, 2, 3, 4};
    EXPECT_EQ(Color::from_string("not-a-color", fb), fb);
    EXPECT_EQ(Color::from_string("#112233", fb), (Color{0x11, 0x22, 0x33, 255}));
}

// -----------------------------------------------------------------------------
// Renderer tests
// -----------------------------------------------------------------------------
TEST(RendererTest, RejectsInvalidDimensions) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 0;
    p.height = 100;
    EXPECT_FALSE(renderer.render_rounded_rect(p));
    EXPECT_EQ(renderer.data(), nullptr);

    p.width = -10;
    p.height = 20;
    EXPECT_FALSE(renderer.render_rounded_rect(p));
    EXPECT_EQ(renderer.width(), 0);
    EXPECT_EQ(renderer.height(), 0);
}

TEST(RendererTest, RendersSinglePixelCanvas) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 1;
    p.height = 1;
    p.fill_color = Color{200, 100, 50, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    EXPECT_EQ(renderer.width(), 1);
    EXPECT_EQ(renderer.height(), 1);
    EXPECT_GE(renderer.stride(), 4);
    EXPECT_NE(renderer.data(), nullptr);
    EXPECT_EQ(pixel_at(renderer, 0, 0), (Color{200, 100, 50, 255}));
}

TEST(RendererTest, RendersSharpRectWithoutBorder) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 64;
    p.height = 32;
    p.radii = CornerRadii::uniform(0.0);
    p.border_width = 0.0;
    p.fill_color = Color{30, 120, 210, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    EXPECT_EQ(pixel_at(renderer, 0, 0), p.fill_color);
    EXPECT_EQ(pixel_at(renderer, 32, 16), p.fill_color);
    EXPECT_EQ(pixel_at(renderer, 63, 31), p.fill_color);
}

TEST(RendererTest, RendersRoundedRectWithBorderAndBg) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 100;
    p.height = 60;
    p.radii = CornerRadii::uniform(20.0);
    p.border_width = 6.0;
    p.fill_color = Color{20, 160, 80, 255};
    p.border_color = Color{240, 40, 40, 255};
    p.bg_color = Color{10, 10, 10, 255};

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    // Outer corner pixel must be background
    EXPECT_EQ(pixel_at(renderer, 0, 0), p.bg_color);
    // Center pixel must be fill
    EXPECT_EQ(pixel_at(renderer, 50, 30), p.fill_color);
    // Mid-top border pixel (x=50, y=3) must be border
    EXPECT_EQ(pixel_at(renderer, 50, 3), p.border_color);
    // Just inside border (x=50, y=10) must be fill
    EXPECT_EQ(pixel_at(renderer, 50, 10), p.fill_color);
}

TEST(RendererTest, ClampsOversizedAndNegativeRadii) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 80;
    p.height = 40;
    p.radii = CornerRadii{999.0, -5.0, 999.0, 0.0};
    p.border_width = 0.0;
    p.fill_color = Color{255, 255, 255, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    // Top-left is rounded (clamped to 20) -> corner is background
    EXPECT_EQ(pixel_at(renderer, 0, 0), p.bg_color);
    // Top-right is sharp (negative clamped to 0) -> corner is fill
    EXPECT_EQ(pixel_at(renderer, 79, 0), p.fill_color);
    // Bottom-right is rounded -> corner is background
    EXPECT_EQ(pixel_at(renderer, 79, 39), p.bg_color);
    // Bottom-left is sharp -> corner is fill
    EXPECT_EQ(pixel_at(renderer, 0, 39), p.fill_color);
    // Center is fill
    EXPECT_EQ(pixel_at(renderer, 40, 20), p.fill_color);
}

TEST(RendererTest, SupportsTransparentFillOverBackground) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 60;
    p.height = 40;
    p.radii = CornerRadii::uniform(10.0);
    p.border_width = 4.0;
    p.fill_color = Color{0, 0, 0, 0};
    p.border_color = Color{255, 0, 0, 255};
    p.bg_color = Color{25, 35, 45, 255};

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    // Center stays background because fill is transparent
    EXPECT_EQ(pixel_at(renderer, 30, 20), p.bg_color);
    // Border is drawn red
    EXPECT_EQ(pixel_at(renderer, 30, 2), p.border_color);
}

TEST(RendererTest, ReusesBufferWhenDimensionsMatchAndReallocatesOnResize) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 100;
    p.height = 50;
    p.fill_color = Color{100, 100, 100, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    const uint8_t* ptr1 = renderer.data();
    ASSERT_NE(ptr1, nullptr);

    p.fill_color = Color{200, 50, 50, 255};
    ASSERT_TRUE(renderer.render_rounded_rect(p));
    const uint8_t* ptr2 = renderer.data();
    EXPECT_EQ(ptr1, ptr2);
    EXPECT_EQ(pixel_at(renderer, 50, 25), p.fill_color);

    p.width = 200;
    p.height = 100;
    ASSERT_TRUE(renderer.render_rounded_rect(p));
    EXPECT_EQ(renderer.width(), 200);
    EXPECT_EQ(renderer.height(), 100);
    EXPECT_EQ(pixel_at(renderer, 100, 50), p.fill_color);
}

TEST(RendererTest, AppliesScaleFactorToRadiiAndBorder) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 100;
    p.height = 60;
    p.radii = CornerRadii::uniform(10.0);
    p.border_width = 4.0;
    p.scale = 2.0; // effective radius 20, effective border 8
    p.fill_color = Color{0, 200, 0, 255};
    p.border_color = Color{0, 0, 255, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    // At x=50, y=5 (inside 8px scaled border) -> border color
    EXPECT_EQ(pixel_at(renderer, 50, 5), p.border_color);
    // At x=50, y=15 -> fill color
    EXPECT_EQ(pixel_at(renderer, 50, 15), p.fill_color);
}

TEST(RendererTest, UnpremultipliesAlphaWhenRequested) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 32;
    p.height = 32;
    p.radii = CornerRadii::uniform(0.0);
    p.fill_color = Color{200, 100, 50, 128};
    p.bg_color = Color{0, 0, 0, 0};
    p.unpremultiply_alpha = true;

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    Color c = pixel_at(renderer, 16, 16);
    EXPECT_EQ(c.a, 128);
    EXPECT_NEAR(c.r, 200, 3);
    EXPECT_NEAR(c.g, 100, 3);
    EXPECT_NEAR(c.b, 50, 3);
}

TEST(RendererTest, HandlesLargeCanvasDimensions) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 1920;
    p.height = 1080;
    p.radii = CornerRadii::uniform(24.0);
    p.border_width = 2.0;
    p.fill_color = Color{40, 44, 52, 255};
    p.border_color = Color{97, 175, 239, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    EXPECT_EQ(renderer.width(), 1920);
    EXPECT_EQ(renderer.height(), 1080);
    EXPECT_EQ(pixel_at(renderer, 960, 540), p.fill_color);
    EXPECT_EQ(pixel_at(renderer, 0, 0), p.bg_color);
}

TEST(RendererTest, RendersProgressBarHorizontalAndVertical) {
    Renderer renderer;
    ProgressBarParams p;
    p.width = 200;
    p.height = 20;
    p.corner_radius = 10.0;
    p.border_width = 0.0;
    p.progress_value_1 = 0.0;
    p.progress_value_2 = 0.5;
    p.vertical = false;
    p.reverse = false;
    p.fill_color = Color{40, 40, 40, 255};
    p.progress_color = Color{0, 150, 255, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_progress_bar(p));
    // Left half has progress color
    EXPECT_EQ(pixel_at(renderer, 50, 10), p.progress_color);
    // Right half has track fill color
    EXPECT_EQ(pixel_at(renderer, 150, 10), p.fill_color);

    // Vertical bottom-to-top
    p.width = 20;
    p.height = 200;
    p.vertical = true;
    p.reverse = false;
    ASSERT_TRUE(renderer.render_progress_bar(p));
    EXPECT_EQ(pixel_at(renderer, 10, 150), p.progress_color);
    EXPECT_EQ(pixel_at(renderer, 10, 50), p.fill_color);
}

TEST(RendererTest, RendersSliderWithThumbAndProgress) {
    Renderer renderer;
    SliderParams p;
    p.width = 200;
    p.height = 24;
    p.corner_radius = 8.0;
    p.border_width = 0.0;
    p.button_length = 20.0;
    p.button_corner_radius = 10.0;
    p.slider_value = 0.5;
    p.vertical = false;
    p.fill_color = Color{50, 50, 50, 255};
    p.progress_color = Color{30, 180, 90, 255};
    p.button_color = Color{240, 240, 240, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_slider(p));
    // Center has thumb
    EXPECT_EQ(pixel_at(renderer, 100, 12), p.button_color);
    // Left of center has progress
    EXPECT_EQ(pixel_at(renderer, 40, 12), p.progress_color);
    // Right of center has track fill
    EXPECT_EQ(pixel_at(renderer, 160, 12), p.fill_color);
}

TEST(RendererTest, RendersScrollbarThumb) {
    Renderer renderer;
    ScrollbarParams p;
    p.width = 16;
    p.height = 200;
    p.corner_radius = 6.0;
    p.border_spacing = 2.0;
    p.start_value = 0.25;
    p.end_value = 0.75;
    p.vertical = true;
    p.scrollbar_color = Color{120, 130, 140, 255};
    p.bg_color = Color{10, 10, 10, 255};

    ASSERT_TRUE(renderer.render_scrollbar(p));
    EXPECT_EQ(pixel_at(renderer, 8, 100), p.scrollbar_color);
    EXPECT_EQ(pixel_at(renderer, 8, 10), p.bg_color);
    EXPECT_EQ(pixel_at(renderer, 8, 190), p.bg_color);
}

TEST(RendererTest, RendersVerticalSplitRect) {
    Renderer renderer;
    VerticalSplitRectParams p;
    p.width = 160;
    p.height = 40;
    p.corner_radius = 8.0;
    p.border_width = 0.0;
    p.left_section_width = 120.0;
    p.left_fill_color = Color{30, 100, 200, 255};
    p.right_fill_color = Color{200, 80, 30, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_vertical_split_rect(p));
    EXPECT_EQ(pixel_at(renderer, 60, 20), p.left_fill_color);
    EXPECT_EQ(pixel_at(renderer, 140, 20), p.right_fill_color);
    // Outer corners are rounded -> bg
    EXPECT_EQ(pixel_at(renderer, 0, 0), p.bg_color);
    EXPECT_EQ(pixel_at(renderer, 159, 39), p.bg_color);
}

TEST(RendererTest, CapacityReuseAndShrinkHysteresis) {
    Renderer renderer;
    RoundedRectParams p;
    p.width = 800;
    p.height = 600;
    p.fill_color = Color{40, 120, 200, 255};
    p.bg_color = Color{0, 0, 0, 255};

    ASSERT_TRUE(renderer.render_rounded_rect(p));
    EXPECT_EQ(renderer.realloc_count(), 1u);
    const int initial_cap_w = renderer.cap_width();
    const int initial_cap_h = renderer.cap_height();
    EXPECT_GT(initial_cap_w, p.width);
    EXPECT_GT(initial_cap_h, p.height);

    // Micro-jitter +1px increments within capacity should not reallocate
    for (int i = 1; i <= 50; ++i) {
        p.width = 800 + i;
        p.height = 600 + i;
        ASSERT_TRUE(renderer.render_rounded_rect(p));
    }
    EXPECT_EQ(renderer.realloc_count(), 1u);
    EXPECT_EQ(renderer.width(), 850);
    EXPECT_EQ(renderer.height(), 650);
    EXPECT_EQ(renderer.byte_size(), static_cast<size_t>(renderer.stride()) * 650u);

    // Brief small frame should NOT shrink immediately (hysteresis)
    p.width = 200;
    p.height = 150;
    ASSERT_TRUE(renderer.render_rounded_rect(p));
    EXPECT_EQ(renderer.realloc_count(), 1u);
    EXPECT_EQ(renderer.cap_width(), initial_cap_w);

    // Sustained small frames should eventually shrink backing buffer
    for (int i = 0; i < 8; ++i) {
        ASSERT_TRUE(renderer.render_rounded_rect(p));
    }
    EXPECT_EQ(renderer.realloc_count(), 2u);
    EXPECT_LT(renderer.cap_width(), initial_cap_w);
    EXPECT_LT(renderer.cap_height(), initial_cap_h);
    EXPECT_EQ(pixel_at(renderer, 100, 75), p.fill_color);
}

} // namespace
